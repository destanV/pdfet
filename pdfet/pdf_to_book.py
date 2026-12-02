"""Turn PDF pages into ordered book items, deciding how each page is handled."""

import csv
import io
import re
import subprocess
import unicodedata
from collections import Counter, defaultdict
from functools import reduce
from math import atan2, degrees
from operator import or_

import pymupdf as pdf
from PIL import Image, ImageDraw

FOLIO = re.compile(r"[-–—\s]*(?:page\s+)?(?:\d+|[ivxlcdm]{1,8})[-–—\s]*", re.I)
_BULLET = re.compile(r"^(?:[•●]|\d+[.)]\s)")
_SENTENCE_END = re.compile(r'[.!?][”"]?$')


def joined(left, right):
    if left.endswith(("-", "‐", "­")) and right[:1].islower():
        return left[:-1] + right
    return left + " " + right


def spread(boxes, index):
    values = [box[index] for box in boxes]
    return max(values) - min(values)


# --- page routing ---

def page_route(page, lines, images):
    """Route a page to path_a (text), path_b (raster/drawing), or blank."""
    height = page.rect.height
    readable, body = [], []
    for text, box in lines:
        text = re.sub(r"\(cid:\d+\)", "�", unicodedata.normalize("NFKC", text))
        letters = sum(c.isalnum() for c in text)
        visible = len("".join(text.split()))
        broken = sum(c in "�□▯" or unicodedata.category(c) == "Co" for c in text)
        if not letters or letters * 2 < visible or broken * 5 > visible:
            continue
        center = (box[1] + box[3]) / 2
        if .12 * height <= center <= .88 * height:
            body.append((center, letters))
        elif FOLIO.fullmatch(text):
            continue
        readable.append(text)
    if readable:
        coverage = Image.new("1", (100, 100))
        matrix = page.rect.torect(pdf.Rect(0, 0, 100, 100))
        for image in images:
            ImageDraw.Draw(coverage).rectangle(tuple(image * matrix), fill=1)
        if coverage.histogram()[0] > 4500:
            return "path_a"
        if len(body) >= 2 and sum(n for _, n in body) >= 24:
            centers = [y for y, _ in body]
            if max(centers) - min(centers) >= .025 * height:
                return "path_a"
    scale = min(1, 650 / max(page.rect.width, height))
    pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), colorspace=pdf.csGRAY)
    return "blank" if min(pix.samples) == 255 else "path_b"


# --- figure detection and OCR ---

def tesseract(image):
    data = io.BytesIO()
    image.save(data, "PNG")
    process = subprocess.run(["tesseract", "stdin", "stdout", "--psm", "11", "tsv"],
                             input=data.getvalue(), capture_output=True, timeout=60, check=True)
    lines = defaultdict(list)
    for word in csv.DictReader(io.StringIO(process.stdout.decode()), delimiter="\t"):
        if word["level"] == "5" and word["text"].strip() and float(word["conf"]) >= 35:
            x, y, w, h = (int(word[k]) for k in ("left", "top", "width", "height"))
            key = tuple(word[k] for k in ("block_num", "par_num", "line_num"))
            lines[key].append((word["text"], pdf.Rect(x, y, x + w, y + h)))
    return [dict(text=" ".join(t for t, _ in words), bbox=reduce(or_, (b for _, b in words)))
            for words in lines.values()]


def _figure_boxes(page, images):
    boxes = []
    for box in [*images, *page.cluster_drawings(x_tolerance=18, y_tolerance=18)]:
        box = box & page.rect
        if box.width < 20 or box.height < 16 or abs(box) >= .94 * abs(page.rect):
            continue
        for other in boxes.copy():
            if (box + (-2, -2, 2, 2)).intersects(other):
                box |= other
                boxes.remove(other)
        boxes.append(box)
    return sorted(boxes, key=lambda r: (r.y0, r.x0))


def figure_rows(page, images, rows):
    """Return figure boxes plus embedded and OCR-recognized labels."""
    number = page.number + 1
    figures = []
    for index, box in enumerate(_figure_boxes(page, images), 1):
        ident = f"p{number}-figure-{index}"
        figure = dict(id=ident, kind="figure", text="", parts=[dict(page=number, bbox=list(box))])
        figures.append(figure)
        labels = []
        for row in rows:
            part = row["parts"][0]
            region = pdf.Rect(part["bbox"])
            overlap = abs((region & (box + (-6, -6, 6, 6))))
            gap = region.y0 - box.y1
            centered = abs(region.x0 + region.x1 - box.x0 - box.x1) < part["size"] * 1.4
            numbered = re.match(r"(?:fig(?:ure)?\.?|şekil|diagram|illustration)\s+[\divxlc]", row["text"], re.I)
            horizontal = region.x0 < box.x1 and box.x0 < region.x1
            if numbered and horizontal and (-part["size"] * .4 <= gap <= 42 or 0 <= box.y0 - region.y1 <= 34):
                kind = "caption"
            elif 0 <= gap < min(32, part["size"] * 3) and centered and region.width < box.width and len(row["text"]) >= 3:
                kind = "caption"
            elif overlap >= .78 * abs(region):
                kind = "label"
            else:
                continue
            if not row.get("figure_id"):
                row.update(kind=kind, figure_id=ident, origin="embedded")
                labels.append(region)
        if any(box.intersects(image) for image in images):
            try:
                pix = page.get_pixmap(clip=box, matrix=pdf.Matrix(3, 3))
                for idx, match in enumerate(tesseract(pix.pil_image())):
                    region = (pdf.Rect(match["bbox"]) + (pix.x, pix.y, pix.x, pix.y)) / pdf.Matrix(3, 3)
                    region &= box
                    value = match["text"].strip()
                    if not value or region.is_empty or any(abs(region & b) >= .7 * abs(region) for b in labels):
                        continue
                    part = dict(page=number, bbox=list(region), font="Helvetica", size=region.height / .74,
                                color="#000000", align="left", runs=[dict(text=value, bold=False, italic=False)])
                    figures.append(dict(id=f"{ident}-ocr-{idx}", kind="label", figure_id=ident,
                                        origin="ocr", text=value, parts=[part]))
                    labels.append(region)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                figure["ocr_error"] = str(exc)
    return figures


# --- reading order extraction ---

def block_rows(page, blocks):
    """Retain native paragraph boundaries, splitting independently positioned lines."""
    rows = []
    for block in blocks:
        previous = part = row = None
        for line in block["lines"]:
            spans = line["spans"]
            value = "".join(s["text"] for s in spans).strip()
            box = pdf.Rect(line["bbox"]) & page.rect
            if not value or box.is_empty:
                continue
            main = max(spans, key=lambda s: len(s["text"].strip()))
            size = main["size"]
            runs = [dict(text=s["text"], bold=bool(s["flags"] & 16), italic=bool(s["flags"] & 2)) for s in spans]
            angle = round(degrees(atan2(-line["dir"][1], line["dir"][0]))) % 360
            if (previous and part.get("rotate", 0) == angle and size * .55 < box.y0 - previous.y0 < size * 1.8
                    and abs(part["size"] - size) < 1.2 and box.x0 < previous.x1 and previous.x0 < box.x1
                    and (not all(r["bold"] for r in part["runs"]) or main["flags"] & 16)
                    and not _BULLET.match(value)
                    and not (box.x0 > previous.x0 + size * .6 and _SENTENCE_END.search(row["text"]))):
                row["text"] = joined(row["text"], value)
                part["bbox"] = list(pdf.Rect(part["bbox"]) | box)
                part["runs"].append(dict(text=" ", bold=runs[0]["bold"], italic=runs[0]["italic"]))
                part["runs"].extend(runs)
                part["lines"].append(list(box))
            else:
                part = dict(page=page.number + 1, bbox=list(box), lines=[list(box)], font=main["font"],
                            size=size, color=f'#{main["color"]:06x}', align="left", runs=runs)
                if angle:
                    part["rotate"] = angle
                row = dict(id=f"p{page.number+1}-text-{len(rows)+1}", kind="paragraph", text=value, parts=[part])
                rows.append(row)
            previous = box
    for row in rows:
        part = row["parts"][0]
        edges = part["lines"]
        if len(edges) >= 3 and spread(edges[:-1], 2) <= 2 and spread(edges[1:], 0) <= 2:
            part["align"] = "justify"
        elif all(abs(b[0] + b[2] - page.rect.width) < 10 for b in edges):
            part["align"] = "center"
        elif spread(edges, 2) <= 3 < spread(edges, 0):
            part["align"] = "right"
    return rows


def reading_order(rows, left, right):
    """A spanning block closes the current band of columns."""
    def box(row):
        return pdf.Rect(row["parts"][0]["bbox"])
    ordered = sorted(rows, key=lambda r: (box(r).y0, box(r).x0))
    boxes = [box(r) for r in ordered if r["kind"] == "paragraph"]
    cuts = Counter(round(b.x0 - 3) for a in boxes for b in boxes
                   if a.x1 + 5 <= b.x0 and b.x0 - a.x0 >= (right - left) * .16
                   and a.y0 < b.y1 and b.y0 < a.y1)
    if not cuts:
        return ordered
    gutter = cuts.most_common(1)[0][0]
    output, columns = [], [[], []]
    def flush():
        for group, x0, x1 in zip(columns, (left, gutter), (gutter, right)):
            output.extend(reading_order(group, x0, x1))
            group.clear()
    for row in ordered:
        rect = box(row)
        if rect.x0 < gutter < rect.x1:
            flush()
            output.append(row)
        else:
            columns[int(rect.x0 >= gutter)].append(row)
    flush()
    return output


def continues(previous, row, heights):
    if not previous or previous["kind"] != "paragraph" or row["kind"] != "paragraph":
        return False
    last, first = previous["parts"][-1], row["parts"][0]
    if (last["page"] + 1 != first["page"] or last["bbox"][3] < heights[last["page"]] * .72
            or first["bbox"][1] > heights[first["page"]] * .22 or last["font"] != first["font"]
            or abs(last["size"] - first["size"]) > 1 or _BULLET.match(row["text"])):
        return False
    if not _SENTENCE_END.search(previous["text"]):
        return True
    tail = last["lines"][-1]
    return (len(last["lines"]) >= 2 and len(first["lines"]) >= 2
            and tail[2] - tail[0] >= .96 * (last["bbox"][2] - last["bbox"][0])
            and abs(first["lines"][0][0] - first["lines"][1][0]) <= 2)


def _mark_running(margins):
    """Merge repeated headers/footers into one row and drop page folios."""
    skipped = set()
    for (side, _, _), group in margins.items():
        by_text = {}
        repeated = len({r["parts"][0]["page"] for r in group}) > 1
        for row in group:
            if FOLIO.fullmatch(row["text"]):
                skipped.add(row["id"])
            elif repeated:
                if row["text"] in by_text:
                    by_text[row["text"]]["parts"].extend(row["parts"])
                    skipped.add(row["id"])
                else:
                    row.update(role=side, kind="heading")
                    by_text[row["text"]] = row
    return skipped


def extract(src):
    route = dict(path_a=[], path_b=[], blank=[])
    entries, heights, widths = {}, {}, {}
    sizes, margins = Counter(), defaultdict(list)
    with pdf.open(src) as doc:
        for number, page in enumerate(doc, 1):
            page.set_rotation(0)
            images = [pdf.Rect(i["bbox"]) for i in page.get_image_info()]
            blocks = page.get_text("dict", flags=pdf.TEXTFLAGS_TEXT)["blocks"]
            lines = [("".join(s["text"] for s in line["spans"]), line["bbox"])
                     for block in blocks for line in block["lines"]]
            path = page_route(page, lines, images)
            route[path].append(number)
            if path != "path_a":
                continue
            rows = block_rows(page, blocks)
            rows.extend(figure_rows(page, images, rows))
            entries[number] = rows
            widths[number], heights[number] = page.rect.width, page.rect.height
            for row in rows:
                if row["kind"] != "paragraph":
                    continue
                part = row["parts"][0]
                sizes[round(part["size"], 1)] += len(row["text"])
                box = part["bbox"]
                side = "running_header" if box[1] < heights[number]*.065 else "running_footer" if box[3] > heights[number]*.935 else None
                if side:
                    key = (side, re.sub(r"\d+", "#", row["text"]), round(box[0]/15))
                    margins[key].append(row)
    skipped = _mark_running(margins)
    result, section, previous = [], None, None
    body_size = sizes.most_common(1)[0][0] if sizes else 12
    for number, rows in entries.items():
        children = defaultdict(list)
        for row in rows:
            part = row["parts"][0]
            if row.get("figure_id"):
                children[row["figure_id"]].append(row)
            elif row["kind"] == "paragraph" and len(row["text"]) <= 160:
                if part["size"] > body_size * 1.14 or (all(r["bold"] for r in part["runs"]) and not re.search(r"[.!?]$", row["text"])):
                    row["kind"] = "heading"
        parents = [r for r in rows if not r.get("figure_id") and r["id"] not in skipped]
        for row in reading_order(parents, 0, widths[number]):
            part = row["parts"][0]
            if row.get("role"):
                row["section"] = row["id"]
                result.append(row)
                continue
            if continues(previous, row, heights):
                previous["text"] = joined(previous["text"], row["text"])
                previous["parts"].append(part)
                continue
            if row["kind"] == "heading":
                section = row["id"]
            for item in [row, *children[row["id"]]]:
                item["section"] = section
                result.append(item)
            previous = row
    return route, result
