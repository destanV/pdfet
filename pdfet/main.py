"""Local extraction, resumable translation, and reconstruction entry points."""

import argparse
from configparser import ConfigParser, Error as ConfigError
from contextlib import contextmanager
import fcntl
import hashlib
import json
from pathlib import Path
import re
import sys

from .pdf_to_book import extract
from .providers import make_provider
from .book_to_pdf import render
from .translate import translate_rows
from .files import temporary_output, read_book, write_book


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def atomic_json(path, value):
    with temporary_output(path) as tmp:
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


DEFAULTS = dict(type="google", source="en", target="tr", timeout=120)


def load_config(path):
    if not path.exists():
        return dict(DEFAULTS)
    parser = ConfigParser(inline_comment_prefixes=("#", ";"))
    try:
        parser.read(path, encoding="utf-8")
        section = parser["pdfet"] if parser.has_section("pdfet") else {}
        config = dict(DEFAULTS)
        for key in ("type", "source", "target", "url", "model", "api_key", "api_key_env", "reasoning_effort"):
            value = section.get(key, "").strip()
            if value:
                config[key] = value
        timeout = section.get("timeout", "").strip()
        if timeout:
            config["timeout"] = int(timeout)
        if match := re.fullmatch(r"(.*?)\s*\(\s*(low|medium|high)\s*\)", config.get("model", ""), re.I):
            config["model"] = match.group(1).strip()
            config.setdefault("reasoning_effort", match.group(2).lower())
    except (ConfigError, ValueError) as exc:
        raise ValueError(f"Geçersiz config ({path}): {exc}") from exc
    return config


@contextmanager
def work_lock(work):
    work.mkdir(parents=True, exist_ok=True)
    with (work / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("Bu çalışma dizinini başka bir pdfet işlemi kullanıyor.") from exc
        yield


def prepare(src, work, src_hash):
    manifest_path = work / "manifest.json"
    book_path = work / "book.jsonl"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest["source_sha256"] != src_hash:
            raise ValueError("Bu çalışma dizini başka bir PDF için kullanılıyor. Ayrı bir --work dizini seçin.")
        if manifest.get("schema") == 2 and book_path.exists() and digest(book_path) == manifest["book_sha256"]:
            return manifest, read_book(book_path)

    route, rows = extract(src)
    write_book(book_path, rows)
    manifest = dict(schema=2, source_sha256=src_hash, book_sha256=digest(book_path), route=route)
    atomic_json(manifest_path, manifest)
    return manifest, rows


def execute(args):
    src = args.pdf.resolve(strict=True)
    work = (args.work or src.with_suffix(".pdfet")).resolve()
    if args.command == "translate":
        out = (args.output or work / "turkce.pdf").resolve()
        if out.suffix.lower() != ".pdf" or out == src or (out.exists() and src.samefile(out)):
            raise ValueError("Çıktı, kaynaktan ayrı bir .pdf dosyası olmalı.")
        if args.retries < 0:
            raise ValueError("Tekrar sayısı en az sıfır olmalı.")

    with work_lock(work):
        src_hash = digest(src)
        manifest, rows = prepare(src, work, src_hash)
        route = manifest["route"]
        ocr_errors = [{"id": r["id"], "reason": r["ocr_error"]} for r in rows if "ocr_error" in r]
        summary_path = work / "report.json"
        book_hash = manifest["book_sha256"]
        previous = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.exists() else {}
        if previous.get("book_sha256") != book_hash:
            atomic_json(summary_path, {**route, "stage": "prepared", "ocr_unresolved": ocr_errors,
                                       "book_sha256": book_hash})
        if args.command == "prepare":
            print(f"{work / 'book.jsonl'}  ({len(rows)} öğe)")
            print(f"Sayfa dağılımı ve OCR sonuçları: {summary_path}")
            return 0

        config_path = args.config or Path("pdfet.cfg")
        if args.config and not config_path.exists():
            raise ValueError(f"Config bulunamadı: {config_path}")
        run = translate_rows(rows, make_provider(load_config(config_path)), args.retries)
        out.parent.mkdir(parents=True, exist_ok=True)
        layout = render(src, rows, run["translations"], out)
        summary = {**route, "retries": run["retries"], "requests": run["requests"],
                   "translation_unresolved": run["unresolved"],
                   "render_unresolved": layout["unresolved"], "shrunk": layout["shrunk"],
                   "shrunk_count": len(layout["shrunk"])}
        partial = bool(run["unresolved"] or layout["unresolved"] or ocr_errors)
        summary.update(stage="partial" if partial else "complete", ocr_unresolved=ocr_errors,
                       output=str(out), book_sha256=book_hash, translated_count=len(run["translations"]))
        atomic_json(summary_path, summary)
        print(f"{out}\n{summary_path}")
        return 2 if partial else 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pdfet", description="Gömülü İngilizce PDF metnini Türkçeye çevirir.")
    commands = parser.add_subparsers(dest="command", required=True)
    for command, desc in (("prepare", "PDF’yi incele ve JSONL üret"), ("translate", "Hazırla, çevir ve PDF üret")):
        sub = commands.add_parser(command, help=desc)
        sub.add_argument("pdf", type=Path, help="kaynak PDF")
        sub.add_argument("--work", type=Path, help="çalışma dizini (varsayılan: kitap.pdfet)")
        if command == "translate":
            sub.add_argument("--config", type=Path, help="ayar dosyası (varsayılan: pdfet.cfg)")
            sub.add_argument("--output", type=Path, help="çıktı PDF yolu")
            sub.add_argument("--retries", type=int, default=2, help="ilk istekten sonra öğe başına tekrar sınırı")
    try:
        return execute(parser.parse_args(argv))
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"pdfet: {exc}", file=sys.stderr)
        return 1


def entrypoint():
    raise SystemExit(main())
