"""Translate items with per-item retries, progress, and markup validation."""

from collections import defaultdict
from collections.abc import Mapping
import sys

from .markup import decorated_source, is_valid
from .providers import ProviderError


def translate_rows(rows, translate_batch, max_retries):
    targets = [r for r in rows if r["kind"] != "figure" and r["text"].strip()]
    page_items = defaultdict(set)
    for row in targets:
        for part in row["parts"]:
            page_items[part["page"]].add(row["id"])
    remaining = {page: len(ids) for page, ids in page_items.items()}
    total_pages = len(remaining)
    total = len(targets)
    translations, unresolved = {}, []
    retries = requests = done = pages_done = 0
    tty = sys.stderr.isatty()

    def show(final=False):
        line = (f"[sayfa {pages_done}/{total_pages}] {done}/{total} öğe · "
                f"{requests} istek · {len(unresolved)} unresolved")
        if tty and not final:
            sys.stderr.write("\r" + line)
        else:
            sys.stderr.write(line + "\n")
        sys.stderr.flush()

    if total:
        show()
        for row in targets:
            ident, source = row["id"], decorated_source(row)
            batch = {"targets": [{"id": ident, "text": source}]}
            reason = None
            for attempt in range(max_retries + 1):
                requests += 1
                try:
                    reply = translate_batch(batch)
                    values = reply.get("translations") if isinstance(reply, Mapping) else None
                    value = values.get(ident) if isinstance(values, Mapping) else None
                except ProviderError as exc:
                    value, reason = None, str(exc)
                else:
                    if is_valid(source, value):
                        translations[ident] = value
                        break
                    reason = "Eksik çeviri." if value is None else "Vurgu yapısı korunmadı."
                if attempt < max_retries:
                    retries += 1
            else:
                unresolved.append(dict(id=ident, reason=reason))

            done += 1
            page_finished = False
            for page in {part["page"] for part in row["parts"]}:
                remaining[page] -= 1
                if remaining[page] == 0:
                    pages_done += 1
                    page_finished = True
            if tty or done % 10 == 0 or page_finished or done == total:
                show(final=done == total)
    return dict(translations=translations, retries=retries, requests=requests, unresolved=unresolved)
