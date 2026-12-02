"""Translation providers: free Google Translate or an OpenAI-compatible HTTP LLM."""

from http.client import HTTPException
import json
import os
import re
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

_TAG = re.compile(r"(</?[bi]>)", re.IGNORECASE)

SYSTEM = ("Translate the user's text from {source} to {target}. "
          "Keep <b>, </b>, <i> and </i> tags exactly as they are. "
          "Return only the translation, without quotes or explanation.")


class ProviderError(RuntimeError):
    pass


def _translate_segments(translator, text):
    """Google Translate: translate text outside tags so the tags survive."""
    output = []
    for piece in _TAG.split(text):
        if not piece:
            continue
        if _TAG.fullmatch(piece) or not piece.strip():
            output.append(piece)
            continue
        leading = piece[:len(piece) - len(piece.lstrip())]
        trailing = piece[len(piece.rstrip()):]
        try:
            value = translator.translate(piece.strip())
        except Exception as exc:
            raise ProviderError(str(exc)) from exc
        output.append(leading + (value if isinstance(value, str) and value.strip() else piece.strip()) + trailing)
    return "".join(output)


def _google(config):
    try:
        from deep_translator import GoogleTranslator
    except ImportError as exc:
        raise ValueError("deep-translator kurulu değil: pip install deep-translator") from exc
    translator = GoogleTranslator(source=config.get("source", "en"), target=config.get("target", "tr"))
    return lambda batch: {"translations": {
        target["id"]: _translate_segments(translator, target["text"]) for target in batch["targets"]
    }}


def _auth_token(config):
    if key := config.get("api_key"):
        return key.strip()
    env = config.get("api_key_env", "").strip()
    if not env:
        return ""
    token = os.getenv(env, "").strip()
    if token:
        return token
    # A key was written into api_key_env instead of an environment variable name.
    if not env.isidentifier() or len(env) > 40:
        return env
    raise ProviderError(f"{env} ortam değişkeninde API anahtarı yok.")


def _http_text(config, text):
    source, target = config.get("source", "en"), config.get("target", "tr")
    payload = {
        "model": config["model"],
        "messages": [
            {"role": "system", "content": SYSTEM.format(source=source, target=target)},
            {"role": "user", "content": text},
        ],
    }
    if effort := config.get("reasoning_effort"):
        payload["reasoning_effort"] = effort
    payload = json.dumps(payload, ensure_ascii=False).encode()
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token := _auth_token(config):
        headers["Authorization"] = f"Bearer {token}"
    request = Request(config["url"], payload, headers)
    try:
        with urlopen(request, timeout=config.get("timeout", 120)) as response:
            body = response.read()
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:200]
        raise ProviderError(f"Sağlayıcı HTTP {exc.code}: {detail}") from exc
    except (OSError, HTTPException) as exc:
        raise ProviderError(f"HTTP isteği tamamlanamadı: {exc}") from exc
    try:
        value = json.loads(body)["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ProviderError("Sağlayıcı yanıtı okunamadı.") from exc
    return value.strip() if isinstance(value, str) else ""


def _http(config):
    return lambda batch: {"translations": {
        target["id"]: _http_text(config, target["text"]) for target in batch["targets"]
    }}


def make_provider(config):
    if not isinstance(config, dict):
        raise ValueError("Sağlayıcı ayarları bir JSON nesnesi olmalı.")
    kind = config.get("type", "google")
    if kind in ("google", "deep_translator"):
        return _google(config)
    if kind != "http":
        raise ValueError("Sağlayıcı türü google, deep_translator veya http olmalı.")
    url = config.get("url")
    parts = urlsplit(url if isinstance(url, str) else "")
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Geçersiz HTTP uç noktası.")
    if not isinstance(config.get("model"), str) or not config["model"].strip():
        raise ValueError("HTTP sağlayıcısının model ayarı gerekli.")
    env = config.get("api_key_env")
    if env is not None and (not isinstance(env, str) or not env):
        raise ValueError("Geçersiz api_key_env.")
    key = config.get("api_key")
    if key is not None and (not isinstance(key, str) or not key.strip()):
        raise ValueError("Geçersiz api_key.")
    effort = config.get("reasoning_effort")
    if effort is not None and (not isinstance(effort, str) or not effort.strip()):
        raise ValueError("Geçersiz reasoning_effort.")
    timeout = config.get("timeout", 120)
    if type(timeout) not in (int, float) or not 0 < timeout <= 2**31:
        raise ValueError("Geçersiz zaman aşımı.")
    return _http(config)
