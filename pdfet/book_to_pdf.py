"""Replace matched source regions in a new copy of the original document."""

from collections import defaultdict
from functools import lru_cache
from itertools import accumulate
from pathlib import Path
import re
import shutil
import subprocess
import unicodedata

import pymupdf as pdf
from PIL import ImageChops

from .markup import RUNNING_ROLES, markup, parse_markup
from .files import temporary_output


def fragments(row, translation):
    """Split at word boundaries in proportion to each page's share of the source."""
    styled = [(c, tags) for text, tags in parse_markup(translation)[0] for c in unicodedata.normalize("NFC", text)]
    parts = row["parts"]
    if row.get("role") in RUNNING_ROLES:
        return [markup(styled)] * len(parts)
    weights = [sum(len(r["text"]) for r in p["runs"]) for p in parts]
    breaks = [i for i in range(1, len(styled)) if styled[i-1][0].isspace() and not styled[i][0].isspace()]
    result, start = [], 0
    total = max(1, sum(weights))
    for index, weight in enumerate(accumulate(weights[:-1])):
        count = max(1, len(breaks) - (len(parts)-index-2))
        candidates = breaks[:count]
        ideal = len(styled) * weight / total
        stop = min(candidates, key=lambda i: abs(i-ideal)) if candidates else len(styled)
        result.append(markup(styled[start:stop]))
        breaks = [i for i in breaks if i > stop]
        start = stop
    return result + [markup(styled[start:])]


def background(page, rect):
    pad = rect + (-3, -3, 3, 3)
    if pad not in page.rect or abs(pad)*9 > 250000:
        raise ValueError("raster label has no safe sampling margin")
    image = page.get_pixmap(clip=pad, matrix=pdf.Matrix(3, 3)).pil_image()
    color = image.getpixel((0, 0))
    flat = image.copy()
    flat.paste(color, (0, 0, *image.size))
    channels = ImageChops.difference(image, flat).split()
    mask = ImageChops.lighter(ImageChops.lighter(*channels[:2]), channels[2]).point(lambda v: 255 if v > 16 else 0)
    ink = mask.getbbox()
    w, h = mask.size
    if not ink or min(ink[0], ink[1], w-ink[2], h-ink[3]) < 2 or mask.histogram()[255] > w*h*.4:
        raise ValueError("raster label touches artwork or a variable background")
    # A continuous rule crossing otherwise separate letters is part of the figure.
    for y in range(ink[1], ink[3]):
        if b'\xff' * max(8, int(h*1.5)) in mask.crop((0, y, w, y+1)).tobytes():
            raise ValueError("raster label crosses a graphic")
    return pad, tuple(v / 255 for v in color)


def compact(text):
    return "".join(unicodedata.normalize("NFKC", text).split()).replace("­", "").replace("​", "")


def page_glyphs(page):
    blocks = page.get_text("rawdict", flags=pdf.TEXTFLAGS_TEXT)["blocks"]
    return [(c["c"], pdf.Rect(c["bbox"]), s["alpha"] and s["char_flags"] & 24)
            for b in blocks for l in b["lines"] for s in l["spans"] for c in s["chars"]]


def erasures(page, rect, glyphs, part, ocr):
    if rect.is_empty or rect not in page.rect + (-.01, -.01, .01, .01):
        raise ValueError("source text region falls outside the visible page")
    if any(page.annots(types=[pdf.PDF_ANNOT_REDACT])):
        raise ValueError("page has pending source redactions")
    selected, adjacent = [], []
    for char, box, visible in glyphs:
        if rect.intersects(box) and char.strip():
            if (box.tl + box.br) * .5 in rect:
                if not visible:
                    raise ValueError("source glyphs belong to an invisible text layer")
                selected.append((char, box))
            else:
                adjacent.append(box)
    if ocr:
        pad, fill = background(page, rect)
        if any(pad.intersects(b) for c, b, _ in glyphs if c.strip()):
            raise ValueError("raster label overlaps embedded text")
        return [pad], fill
    source = "".join(run["text"] for run in part["runs"])
    if not selected or compact("".join(c for c, _ in selected)) != compact(source):
        raise ValueError("source text could not be isolated in the original region")
    # Narrow horizontal bands remove these glyphs without touching adjacent lines.
    probes = []
    for _, box in selected:
        center = (box.tl + box.br) * .5
        probe = pdf.Rect(center.x-.05, center.y-.05, center.x+.05, center.y+.05)
        if probes and abs(probes[-1].y0-probe.y0) < .1 and 0 <= probe.x0-probes[-1].x1 < part["size"]*2:
            probes[-1] |= probe
        else:
            probes.append(probe)
    if any(p.intersects(b) for p in probes for b in adjacent):
        raise ValueError("source text overlaps neighbouring characters")
    return probes, False


@lru_cache(maxsize=64)
def typeface(name):
    family = re.sub(r"(?:^[A-Z]{6}\+|[-,].*$|(?:Bold|Italic|Oblique)?MT$)", "", name)
    fallback = "serif" if re.search("times|georgia|serif|garamond", family, re.I) else "sans-serif"
    if re.search("courier|mono", family, re.I):
        fallback = "monospace"
    archive, rules = pdf.Archive(), []
    for weight, slope in (("normal", "normal"), ("bold", "normal"), ("normal", "italic"), ("bold", "italic")):
        pattern = f"{family}:weight={'bold' if weight == 'bold' else 'regular'}:slant={slope if slope == 'italic' else 'roman'}:lang=tr"
        try:
            info = subprocess.check_output(["fc-match", "-f", "%{family}\n%{file}", "--", pattern],
                                           text=True, stderr=subprocess.DEVNULL).splitlines()
            if len(info) != 2 or family.replace(" ", "").casefold() not in info[0].replace(" ", "").casefold():
                break
            path = Path(info[1])
            alias = f"{weight}-{slope}{path.suffix}"
            archive.add((path.read_bytes(), alias))
            rules.append(f"@font-face {{font-family:original; src:url({alias}); font-weight:{weight}; font-style:{slope}}}")
        except (OSError, subprocess.SubprocessError):
            break
    return ("original", "".join(rules), archive) if rules else (fallback, "", None)


def _plan(doc, items, translations):
    plans, occupied = defaultdict(list), defaultdict(list)
    unresolved = []

    @lru_cache(maxsize=3)
    def glyphs(index):
        return page_glyphs(doc[index])

    for row in items:
        ident = row["id"]
        if ident not in translations:
            continue
        proposals = []
        try:
            for part, html in zip(row["parts"], fragments(row, translations[ident]), strict=True):
                index = part["page"] - 1
                page = doc[index]
                rect = pdf.Rect(part["bbox"])
                rotate = part.get("rotate", 0)
                if rotate % 90:
                    raise ValueError("source baseline is not axis-aligned")
                page.set_rotation(0)
                probes, fill = erasures(page, rect, glyphs(index), part, row.get("origin") == "ocr")
                area = probes[0] if fill else rect
                if any(abs(area & other) > .5 for other in occupied[index]):
                    raise ValueError("translation overlaps another region")
                family, fonts, archive = typeface(part["font"])
                css = (fonts + f'body {{ margin:0; font:{part["size"]}pt {family}; color:{part["color"]};'
                       f' line-height:1; text-align:{part["align"]}; }}')
                proposals.append((index, area, (ident, rect, probes, fill, html, css, rotate, archive)))
        except (ValueError, IndexError) as exc:
            unresolved.append(dict(id=ident, reason=str(exc)))
            continue
        for index, area, plan in proposals:
            plans[index].append(plan)
            occupied[index].append(area)
    return plans, unresolved


def _paint(doc, plans, rotations, tmp, shrunk):
    for index, placements in plans.items():
        page = doc[index]
        # Redaction also removes intersecting links. Keep the original annotation
        # references, including link destinations that get_links cannot represent.
        kind, annots = doc.xref_get_key(page.xref, "Annots")
        if kind == "xref":
            annots = doc.xref_object(int(annots.split()[0]))
        for raster in (False, True):
            redactions = [(p, fill) for _, _, probes, fill, *_ in placements if bool(fill) == raster for p in probes]
            if redactions:
                for probe, fill in redactions:
                    page.add_redact_annot(probe, fill=fill, cross_out=False)
                page.apply_redactions(images=2 if raster else 0, graphics=0, text=1 if raster else 0)
        doc.xref_set_key(page.xref, "Annots", annots)
        for ident, rect, _, _, html, css, rotate, archive in placements:
            if html:
                spare, scale = page.insert_htmlbox(rect, html, css=css, rotate=rotate, archive=archive)
                if spare < 0:
                    raise ValueError(f"{ident}: translation could not fit")
                if scale < .999:
                    shrunk.add(ident)
    for index, rotation in enumerate(rotations):
        if rotation:
            doc[index].set_rotation(rotation)
    doc.save(tmp, garbage=4, deflate=True)


def render(src, items, translations, out):
    src, out = Path(src), Path(out)
    if src.resolve() == out.resolve() or (out.exists() and src.samefile(out)):
        raise ValueError("output must differ from source")
    with pdf.open(src) as doc, temporary_output(out) as tmp:
        rotations = [page.rotation for page in doc]
        plans, unresolved = _plan(doc, items, translations)
        shrunk = set()
        if plans:
            _paint(doc, plans, rotations, tmp, shrunk)
        else:
            shutil.copyfile(src, tmp)
    return dict(shrunk=sorted(shrunk), unresolved=unresolved)
