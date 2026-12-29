"""Fonts whose letters are mere pictures, as TeX made them for long. A PDF with such does not tell their size, nor what many of the letters are. But how wide
those are tells which of TeX's fonts it is, and with that both."""
import json
import os
import re
from functools import cache, lru_cache
from statistics import median

import pymupdf
from pymupdf import mupdf

NUMBER = re.compile(r"-?\d*\.?\d+")
# The letters of a font differ by so much at most from its real widths on average, in shares of the size. All others tried were twice as far off.
CLOSE = 0.012
# Letters more than this many times as wide as their size are given in the pixels of their pictures.
IN_PIXELS = 3


@cache
def encodings():
    """What the places of each of TeX's encodings stand for, and the widths of all letters in some of the fonts that have it, in thousandths of their size."""
    with open(os.path.join(os.path.dirname(__file__), "bitmaps.json"), encoding="utf-8") as file:
        return [(found["signs"], [*found["widths"].values()]) for found in json.load(file)]


def entry(doc, xref, key):
    """What a font says under a key, wherever that is stored."""
    kind, value = doc.xref_get_key(xref, key)
    return doc.xref_object(int(value.split()[0]), compressed=True) if kind == "xref" else value


def names_in(doc, xref):
    """What a font calls its letters, by their places."""
    names, place = {}, 0
    for number, name in re.findall(r"(?<![^\s\[/])(\d+)(?![^\s/\]])|/([^\s/\[\]<>()]+)", entry(doc, xref, "Encoding").partition("/Differences")[2]):
        if number:
            place = int(number)
        else:
            names[place] = name
            place += 1
    return names


def widths_in(doc, xref):
    """How wide each letter of a font is, by its place."""
    first, matrix, widths = ([*map(float, NUMBER.findall(entry(doc, xref, key)))] for key in ("FirstChar", "FontMatrix", "Widths"))
    return {int(first[0]) + n: abs(width * matrix[0]) for n, width in enumerate(widths) if width * matrix[0]} if first and matrix else {}


def alike(widths):
    """Those of TeX's encodings that have a font with letters just as wide, the best first, each after the size that they have then."""
    found = []
    for order, (signs, fonts) in enumerate(encodings()):
        for font in fonts:
            pairs = [(width, font[place]) for place, width in widths.items() if place < len(font) and font[place]]
            if pairs and len(pairs) == len(widths):
                size = median(width / usual for width, usual in pairs)
                off = sum(abs(width / size - usual) for width, usual in pairs) / len(pairs) / 1000
                if off < CLOSE and (size * 1000 > IN_PIXELS or abs(size * 1000 - 1) < 0.02):
                    found.append((round(off, 3), order, size * 1000, signs))
    return [(size, signs) for *_, size, signs in sorted(found, key=lambda one: one[:2])]


@lru_cache(20)
def fonts_of(doc):
    """How large the letters in each bitmap font of a file are, by its number. What they stand for is added to the file where that lacks it. A few letters
    fit many of TeX's fonts, but it has to be a size that the file has otherwise. Where nothing tells what a letter is, it gets a number instead, and with
    the sizes comes how wide those are drawn, or 0 for the ones that only stand for a step to the next letter."""
    fonts = {xref: kind for page in range(len(doc)) for xref, _, kind, *_ in doc.get_page_fonts(page)}
    widths = {xref: found for xref, kind in fonts.items() if kind == "Type3" and (found := widths_in(doc, xref))}
    names = {xref: names_in(doc, xref) for xref in widths}
    # Acrobat numbers the letters anew, and has steps among them.
    counted = [xref for xref, found in names.items() if len(found) > len(widths[xref]) and [*found.items()] == [(n, f"a{n}") for n in range(len(found))]]
    fitting = {xref: alike(found) if xref not in counted else [] for xref, found in widths.items()}
    sure = {xref: found[0] for xref, found in fitting.items() if found and len({round(width, 6) for width in widths[xref].values()}) > 2}
    usual, sizes, drawn = {size for size, _ in sure.values()}, {}, {}
    for xref, found in fitting.items():
        likely = [(size, signs) for size, signs in found if any(abs(size - other) < 0.015 * other for other in usual)]
        wide = median(widths[xref].values())
        size, signs = sure.get(xref) or next(iter(likely), (2 * wide if wide > IN_PIXELS else 1, None))
        if xref in counted:
            signs = [chr(0xF0000 + 256 * counted.index(xref) + place) for place in names[xref]]
            drawn |= dict(zip(signs, drawn_widths(doc, xref, len(signs))))
        elif [*names[xref].values()] == ["0", "1"] and wide == 1:
            # The two halves of a pattern for areas.
            signs = [" ", " "]
        # Words such as "zero" are right.
        elif any(re.fullmatch("[a-z]{3,}", name) and mupdf.fz_unicode_from_glyph_name(name) not in (0, 0xFFFD) for name in names[xref].values()):
            signs = None
        if signs:
            tell(doc, xref, signs)
        sizes[xref] = size
    # It keeps fonts that it has already seen as they were.
    pymupdf.TOOLS.store_shrink(100)
    return sizes, drawn


def drawn_widths(doc, xref, count):
    """How wide the pictures of a font's numbered letters are."""
    across = float(NUMBER.search(entry(doc, xref, "FontMatrix"))[0])
    stored = {name: int(number) for name, number in re.findall(r"/([^\s/]+) (\d+) 0 R", entry(doc, xref, "CharProcs"))}
    boxes = [NUMBER.findall((doc.xref_stream(stored[f"a{n}"]) or b"").partition(b"d1")[0].decode("latin-1")) if f"a{n}" in stored else [] for n in range(count)]
    return [abs(float(box[4]) * across) if len(box) == 6 else 0 for box in boxes]


def tell(doc, xref, signs):
    """Has a file say what the letters of a font stand for."""
    pairs = [f"<{place:02x}> <{sign.encode('utf-16-be').hex()}>" for place, sign in enumerate(signs) if sign]
    number = doc.get_new_xref()
    doc.update_object(number, "<<>>")
    table = f"begincmap 1 begincodespacerange <00> <ff> endcodespacerange {len(pairs)} beginbfchar {' '.join(pairs)} endbfchar endcmap"
    doc.update_stream(number, table.encode(), new=True)
    doc.xref_set_key(xref, "ToUnicode", f"{number} 0 R")


def on_page(page):
    """The bitmap fonts on a page: how many times larger than the file says the letters of each are, by its name, and the rest from `fonts_of`."""
    fonts = {xref: name for xref, _, kind, name, *_ in page.get_fonts() if kind == "Type3"}
    known, drawn = fonts_of(page.parent) if fonts else ({}, {})
    return {name[:31].split("+")[-1] or f"Type3 ({xref} 0 R)": known[xref] for xref, name in fonts.items() if known.get(xref, 1) != 1}, drawn


def box_of(origin, box, width, across, down):
    """The place of a letter that is so wide, with the height that it had."""
    x, y = origin
    left, right = sorted((x, x + width * across)) if across else box[::2]
    top, bottom = sorted((y, y + width * down)) if down else box[1::2]
    return left, top, right, bottom


def trace_of(page):
    """A page's text in the order in which it was drawn, with its letters as large as they are."""
    sizes, drawn = on_page(page)
    trace = page.get_texttrace()
    for span in trace if sizes else ():
        size, (across, down), chars = span["size"], span["dir"], []
        for code, place, origin, box in span["chars"]:
            width = drawn.get(chr(code))
            if width is None:
                chars.append((code, place, origin, box))
            elif width:
                chars.append((0xFFFD, place, origin, box_of(origin, box, width * size, across, down)))
        span.update(size=size * sizes.get(span["font"], 1), chars=chars)
    return [span for span in trace if span["chars"]] if sizes else trace


def with_narrow(blocks, words):
    """All lines of a page, given its `words` as MuPDF has them. Its list of those, `blocks`, lacks the ones without any width."""
    def made_of(font, size, origin, code):
        place = origin.x, origin.y
        return {"font": mupdf.ll_fz_font_name(font), "size": size, "flags": 0, "origin": place, "chars": [{"c": chr(code), "origin": place, "bbox": (*place, *place)}]}

    known = {(char["c"], char["origin"]): line for lines in blocks for line in lines for char in line["spans"][0]["chars"][:1]}
    for block in words.this:
        for line in block if block.m_internal.type == mupdf.FZ_STEXT_BLOCK_TEXT else ():
            chars = [char.m_internal for char in line]
            if chars:
                across = line.m_internal.dir
                yield known.get((chr(chars[0].c), (chars[0].origin.x, chars[0].origin.y))) or {
                    "dir": (across.x, across.y), "spans": [made_of(char.font, char.size, char.origin, char.c) for char in chars]
                }


def lines_of(blocks, words, page):
    """The lines of a page as MuPDF would give them if it knew how large the letters are. Without that each word and each index is a line of its own,
    and each line a block."""
    sizes, drawn = on_page(page)
    if not sizes:
        return blocks
    found, last, x, y = [], None, 0, 0
    for line in with_narrow(blocks, words) if drawn else (line for lines in blocks for line in lines):
        across, down = line["dir"]
        for span in line["spans"]:
            size, own = span["size"] * sizes.get(span["font"], 1) or 1, None
            for char in span["chars"]:
                box, width = char["bbox"], drawn.get(char["c"])
                if width == 0:
                    continue
                if width:
                    char.update(c="\ufffd", bbox=box_of(char["origin"], box, width * span["size"], across, down))
                width = width * span["size"] if width else abs(across) * (box[2] - box[0]) + abs(down) * (box[3] - box[1])
                a, b = char["origin"][0] - x, char["origin"][1] - y
                space, off = (a * across + b * down) / size, abs(a * down - b * across) / size
                turned = not last or abs(last["dir"][0] - across) + abs(last["dir"][1] - down) > 0.01
                if turned or off >= 0.8 or abs(space) >= 0.8:
                    last, own = line | {"spans": []}, None
                    if turned or off >= 1.4 or not found:
                        found.append([])
                    found[-1].append(last)
                elif space > 0.15 and char["c"].strip() and last["spans"][-1]["chars"][-1]["c"].strip():
                    char["after"] = {"c": " ", "origin": (x, y), "bbox": (x, y, *char["origin"])}
                if own is None:
                    own = span | {"size": size, "origin": char["origin"], "chars": []}
                    last["spans"].append(own)
                own["chars"] += [char.pop("after")] if "after" in char else []
                own["chars"].append(char)
                x, y = char["origin"][0] + width * across, char["origin"][1] + width * down
    for line in (line for lines in found for line in lines):
        for span in line["spans"]:
            span["bbox"] = around([char["bbox"] for char in span["chars"]])
        line["bbox"] = around([span["bbox"] for span in line["spans"]])
    return found


def around(boxes):
    left, top, right, bottom = zip(*boxes)
    return min(left), min(top), max(right), max(bottom)
