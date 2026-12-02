"""Atomic file replacement and checked book JSONL validation."""

from contextlib import contextmanager
import json
import math
from pathlib import Path
import re
import tempfile


@contextmanager
def temporary_output(path):
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=path.suffix, delete=False) as file:
        tmp = Path(file.name)
    try:
        yield tmp
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def require(condition, field):
    if not condition:
        raise ValueError(f"invalid {field}")


def number(value):
    return type(value) in (float, int) and math.isfinite(value)


def validate(row):
    require(isinstance(row, dict), "book item")
    ident, kind, link = row.get("id"), row.get("kind"), row.get("figure_id")
    require(isinstance(ident, str) and ident.strip(), "id")
    require(kind in ("paragraph", "heading", "figure", "caption", "label"), "kind")
    require(isinstance(row.get("text"), str), "text")
    require(row.get("section") is None or isinstance(row["section"], str), "section")
    require(isinstance(link, str) and link.strip() if kind in ("label", "caption") else link is None, "figure_id")
    require(isinstance(row.get("parts"), list) and row["parts"], "parts")
    for i, part in enumerate(row["parts"]):
        name = f"parts[{i}]"
        require(isinstance(part, dict), name)
        require(type(part.get("page")) is int and part["page"] > 0, name + ".page")
        box = part.get("bbox")
        require(isinstance(box, list) and len(box) == 4 and all(map(number, box))
                and box[0] <= box[2] and box[1] <= box[3], name + ".bbox")
        if kind == "figure":
            continue
        require(isinstance(part.get("font"), str) and part["font"].strip(), name + ".font")
        require(number(part.get("size")) and part["size"] > 0, name + ".size")
        require(re.fullmatch(r"#[\da-fA-F]{6}", str(part.get("color"))), name + ".color")
        require(part.get("align") in ("left", "right", "center", "justify"), name + ".align")
        require(isinstance(part.get("runs"), list), name + ".runs")
        for run in part["runs"]:
            require(isinstance(run, dict) and isinstance(run.get("text"), str)
                    and all(type(run.get(k)) is bool for k in ("bold", "italic")), name + ".runs")


def checked(path, rows):
    ids, links = {}, []
    for line, row in enumerate(rows, 1):
        try:
            validate(row)
            ident = row["id"]
            if ident in ids:
                raise ValueError(f"duplicate id {ident!r} (first used on line {ids[ident][1]})")
            ids[ident] = row["kind"], line
            if link := row.get("figure_id"):
                links.append((line, link))
        except ValueError as exc:
            raise ValueError(f"{path}:{line}: {exc}") from exc
        yield row
    for line, link in links:
        if link not in ids or ids[link][0] != "figure":
            raise ValueError(f"{path}:{line}: figure_id {link!r} must refer to a figure")


def write_book(path, rows):
    with temporary_output(Path(path)) as tmp, tmp.open("w", encoding="utf-8") as stream:
        for line, row in enumerate(checked(path, rows), 1):
            try:
                stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{path}:{line}: cannot encode item as UTF-8 JSON: {exc}") from exc


def read_book(path):
    def unique(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f"duplicate JSON key {k!r}")
            obj[k] = v
        return obj
    def records(stream):
        for line, raw in enumerate(stream, 1):
            try:
                yield json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
            except UnicodeDecodeError as exc:
                raise ValueError(f"{path}:{line}: invalid UTF-8") from exc
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line}: invalid JSON at column {exc.colno}") from exc
            except ValueError as exc:
                raise ValueError(f"{path}:{line}: {exc}") from exc
    with Path(path).open("rb") as stream:
        return list(checked(path, records(stream)))
