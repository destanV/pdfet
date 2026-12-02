"""Translation markup and validation."""

from collections import Counter
from difflib import SequenceMatcher
from html import escape
from itertools import groupby
import re

RUNNING_ROLES = ("running_header", "running_footer")

_STYLE_TAG = re.compile(r"(</?[bi]>)", re.IGNORECASE)


def escape_text(text):
    return escape(text, quote=False)


def literal(text):
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def markup(characters):
    output, active = [], []
    for tags, group in groupby(characters, key=lambda entry: entry[1]):
        value = "".join(character for character, _ in group)
        while any(tag not in tags for tag in active):
            output.append(f"</{active.pop()}>")
        # Whitespace can continue emphasis but must not open an empty span.
        if value.strip():
            for tag in tags:
                if tag not in active:
                    output.append(f"<{tag}>")
                    active.append(tag)
        output.append(escape_text(value))
    output.extend(f"</{tag}>" for tag in reversed(active))
    return "".join(output)


def parse_markup(text):
    """Return visible runs and count emphasized spans at each nesting level."""
    runs, stack, spans = [], [], Counter()
    visible = 0
    for part in _STYLE_TAG.split(text):
        if _STYLE_TAG.fullmatch(part):
            tag = part[-2].lower()
            if part.startswith("</"):
                if not stack or stack[-1][0] != tag or stack.pop()[1] == visible:
                    raise ValueError("empty or mismatched emphasis")
            else:
                stack.append((tag, visible))
                spans[tuple(sorted(t for t, _ in stack))] += 1
        elif part:
            value = literal(part)
            visible += len(value.strip())
            runs.append((value, tuple(t for t, _ in stack)))
    if stack:
        raise ValueError("unclosed emphasis")
    return runs, spans


def usable_text(value):
    return isinstance(value, str) and bool(value.strip()) and not re.search(r"[\ud800-\udfff]", value)


def is_valid(source, translation):
    if not usable_text(translation):
        return False
    try:
        return parse_markup(source)[1] == parse_markup(translation)[1]
    except ValueError:
        return False


def _align_styles(source, printed, styles):
    """Transfer PDF run styles to text with logical spaces and line-break hyphens."""
    aligned = [None] * len(source)
    matcher = SequenceMatcher(None, printed, source, autojunk=False)
    for run_offset, source_offset, length in matcher.get_matching_blocks():
        aligned[source_offset:source_offset + length] = styles[run_offset:run_offset + length]
    for i, style in enumerate(aligned):
        if style is None:
            aligned[i] = aligned[i-1] if i and source[i].isspace() else ()
    return aligned


def decorated_source(row):
    """Escape logical source text and insert bold and italic markup from its runs."""
    source = row["text"]
    parts = row.get("parts", ())
    if row.get("role") in RUNNING_ROLES:
        parts = parts[:1]
    runs = [run for part in parts for run in part.get("runs", ())]
    if not any(run.get("bold") or run.get("italic") for run in runs):
        return escape_text(source)

    printed = "".join(run["text"] for run in runs)
    styles = []
    for run in runs:
        tags = tuple(tag for tag, key in (("b", "bold"), ("i", "italic")) if run.get(key))
        styles.extend([tags] * len(run["text"]))
    aligned = styles if printed == source else _align_styles(source, printed, styles)
    return markup(zip(source, aligned))
