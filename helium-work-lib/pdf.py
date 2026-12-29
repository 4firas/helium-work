"""The pages of a PDF, as text and as pictures."""
import json
import os
import re
import sys
import unicodedata
from bisect import bisect
from functools import cache
from heapq import heappop, heappush
from itertools import groupby, pairwise
from math import ceil, floor, inf
from statistics import median

import pymupdf

import arabic
import bitmaps
import cells
import drawings
import fonts
import looks
import sight
import signs
import tables

TURNS = {(1, 0): 0, (0, -1): 90, (-1, 0): 180, (0, 1): 270}
# Some files say what parts of their text read as, and whole paragraphs get lost with that. Letters joined into one, such as \ufb01, come apart unless
# a flag says otherwise.
AS_DRAWN = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_IGNORE_ACTUALTEXT
STROKE = "\u0338"


def open_pdf(body):
    try:
        doc = pymupdf.open(stream=body, filetype="pdf")
    except pymupdf.FileDataError:
        raise RuntimeError("the file is damaged or incomplete") from None
    if doc.needs_pass:
        raise RuntimeError("it is locked with a password")
    return doc


def page_numbers(wanted, count):
    """Turns "8" or "3-5,9" into page numbers, and nothing into all of them."""
    numbers = []
    for part in (wanted or f"1-{count}").split(","):
        first, _, last = part.partition("-")
        numbers += range(max(1, int(first)), min(int(last or first), count) + 1)
    if not numbers:
        raise RuntimeError(f"it has {count} page{'s' * (count != 1)}")
    return list(dict.fromkeys(numbers))


def turns_for(page, trace):
    """How to turn a page so that its text runs level, most of it first. Wide tables are often printed sideways."""
    letters = {}
    for span in trace:
        turn = TURNS.get(tuple(map(round, span["dir"])))
        if turn is not None:
            letters[turn] = letters.get(turn, 0) + len(span["chars"])
    return sorted(letters, key=letters.get, reverse=True) or [page.rotation]


def smooth(page):
    """Has the pictures on a page enlarged smoothly. Otherwise the pixels of coarse scans turn into blocks, which are much harder to read."""
    blocky = {xref for xref, *_ in page.get_images() if page.parent.xref_get_key(xref, "Interpolate")[1] != "true"}
    for xref in blocky:
        page.parent.xref_set_key(xref, "Interpolate", "true")
    if blocky:
        # It keeps pictures that it has already seen as they were.
        pymupdf.TOOLS.store_shrink(100)


def picture_of(page, longest, place=(0, 0, 1, 1), turn=0):
    """A page, or a part of it given as shares of its width and height, with the whole page `longest` pixels long. If its text is not what counts, it
    can take a further `turn` for that to stand upright."""
    page.set_rotation((turns_for(page, page.get_texttrace())[0] + turn) % 360)
    width, height = page.rect.width, page.rect.height
    scale = longest / max(width, height)
    left, top, right, bottom = place
    smooth(page)
    return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=(left * width, top * height, right * width, bottom * height))


def own_height(page, place):
    """How many pixels high the pictures in a part of a page are by themselves, or 0 if it has none worth mentioning."""
    left, top, right, bottom = place
    clip = pymupdf.Rect(left * page.rect.width, top * page.rect.height, right * page.rect.width, bottom * page.rect.height)
    finest = [
        (picture["width"] * picture["height"] / abs(box)) ** 0.5 for picture in page.get_image_info()
        if abs((box := pymupdf.Rect(picture["bbox"]) * page.rotation_matrix) & clip) > 0.1 * abs(clip)
    ]
    return round(min(finest, default=0) * clip.height)


def parts_of(page, place, turn=0):
    """How large a page is, the parts of it, or of a part of it, to look at, and whether it has much text of its own."""
    trace = page.get_texttrace()
    page.set_rotation((turns_for(page, trace)[0] + turn) % 360)
    left, top, right, bottom = place
    clip = pymupdf.Rect(left * page.rect.width, top * page.rect.height, right * page.rect.width, bottom * page.rect.height)
    count = looks.SLICES * max(clip.width, clip.height) / min(clip.width, clip.height)
    upright = clip.height >= clip.width
    across, down = (looks.SHADES, count) if upright else (count, looks.SHADES)
    picture = page.get_pixmap(matrix=pymupdf.Matrix(across / clip.width, down / clip.height), clip=clip, colorspace=pymupdf.csGRAY)
    flat, wide = bytes(picture.samples), picture.width
    slices = [flat[n * wide:(n + 1) * wide] for n in range(picture.height)] if upright else [flat[n::wide] for n in range(wide)]
    parts = looks.first_parts(place, slices, upright, ceil(max(clip.width, clip.height) / 600))
    return [page.rect.width, page.rect.height], parts, sum(len(span["chars"]) for span in trace) >= 300


def words_drawn(drawn):
    """Wide shapes with many curves in them, and rows of small ones with a few. Some design programs turn words into those, as in a logo or in the
    labels of a figure."""
    rows, wide, small = [], [], []
    for drawing in drawn:
        box, curves = drawing["rect"], sum(item[0] == "c" for item in drawing["items"]) if "f" in drawing["type"] else 0
        if curves > 60 and box[3] - box[1] > 5 and box[2] - box[0] > max(30, 1.2 * (box[3] - box[1])):
            wide.append(box)
        elif curves > 2 and 2 < box[3] - box[1] < 60 and box[2] - box[0] < 300:
            small.append(box)
    for left, top, right, bottom in sorted(small):
        for row in rows:
            low, high = sorted((row[3] - row[1], bottom - top))
            if left - row[2] < 1.2 * high and min(bottom, row[3]) - max(top, row[1]) > 0.5 * low and high < 3 * max(1, low):
                row[1:] = min(row[1], top), max(row[2], right), max(row[3], bottom), row[4] + 1
                break
        else:
            rows.append([left, top, right, bottom, 1])
    return wide + [row[:4] for row in rows if row[4] > 3 and row[2] - row[0] > 1.2 * (row[3] - row[1])]


def joined(pictures):
    """Pictures put together that touch each other, as some files cut one into strips. Each has its place, how many pixels it has, and what tells it
    from others."""
    done, found = [], []
    for box, pixels, kind in sorted(pictures, key=lambda picture: picture[0].y0):
        apart = []
        for picture in found:
            other, more, first = picture
            if other.y1 < box.y0 - 1:
                done.append(picture)
            elif other.x0 <= box.x1 + 1 and other.x1 >= box.x0 - 1:
                box, pixels, kind = box | other, pixels + more, first
            else:
                apart.append(picture)
        found = [*apart, (box, pixels, kind)]
    return [(box, pixels, f"{kind} {pixels}") for box, pixels, kind in done + found]


def pictures_on(page, drawn):
    """The places on a page that can have words in them which are not in its text, each after what tells it from others: many files have the same
    picture on every page."""
    def visible(box):
        return pymupdf.Rect(box) * page.rotation_matrix & page.rect

    def can_have_words(picture):
        box, pixels, _ = picture
        return pixels >= 1500 and min(box.width, box.height) > 0.01 * min(width, height) and abs(box) > 0.0004 * abs(page.rect)

    width, height = page.rect.width, page.rect.height
    whole, parts = [], []
    for picture in page.get_image_info():
        box, pixels = visible(picture["bbox"]), picture["width"] * picture["height"]
        if pixels >= 50 and not box.is_empty:
            part = box, pixels, f"{picture['width']} {picture['height']} {picture['size']}"
            (whole if can_have_words(part) else parts).append(part)
    whole += filter(can_have_words, joined(parts))
    found = [(f"words {tuple(map(round, box))}", box) for box in map(visible, words_drawn(drawn))]
    # A logo is the same wherever it stands, but of a large picture another part can show.
    found += [(f"{kind} {tuple(map(round, box))}" if abs(box) > 0.01 * abs(page.rect) else kind, box) for box, _, kind in whole]
    return [[key, box.x0 / width, box.y0 / height, box.x1 / width, box.y1 / height] for key, box in found if not box.is_empty]


def beside_text(page, trace, seen):
    """The lines seen where a page has no text, whichever way that runs."""
    width, height = page.rect.width, page.rect.height
    # Letters without a name are missing from the words that the file is said to have.
    boxes = (pymupdf.Rect(char[3]) * page.rotation_matrix for span in trace for char in span["chars"] if chr(char[0]).strip())
    letters = sorted((box.y0, box.y1, box.x0, box.x1) for box in boxes)
    tallest = max((letter[1] - letter[0] for letter in letters), default=0)
    found = []
    for line in seen:
        left, top, right, bottom = line[1] * width, line[2] * height, line[3] * width, line[4] * height
        near = letters[bisect(letters, (top - tallest,)):bisect(letters, (bottom,))]
        level = (letter for letter in near if min(bottom, letter[1]) - max(top, letter[0]) > 0.3 * min(bottom - top, letter[1] - letter[0]))
        if sum(max(0, min(right, letter[3]) - max(left, letter[2])) for letter in level) < 0.3 * (right - left):
            found.append(line)
    return found


def with_pictures(page, text, places, seen, turn=0):
    """A page's text and after it the words that were seen in its pictures."""
    inside = [line for line in seen if any(a < (line[1] + line[3]) / 2 < c and b < (line[2] + line[4]) / 2 < d for a, b, c, d in places)]
    trace = bitmaps.trace_of(page)
    page.set_rotation((turns_for(page, trace)[0] + turn) % 360)
    lines = sight.in_rows(sight.trusted(beside_text(page, trace, inside), text))
    return f"{text}\n\n[in pictures]\n{arabic.as_written('\n'.join(lines), text)}" if lines else text


def shows_more(page, drawn, text):
    """Whether a page shows words that its text lacks: as a scan with a stamp on it, as a picture, or drawn in lines and curves."""
    if len(text) >= 300:
        return False
    pictures = [abs(pymupdf.Rect(picture["bbox"]) & page.rect) for picture in page.get_image_info()]
    strokes = sum(len(drawing.get("items", [])) for drawing in drawn)
    return max(pictures, default=0) > 0.1 * abs(page.rect) or strokes > (200 if len(text) >= 20 else 0)


def woven(pieces, others):
    """Pieces of a line, cut wherever some of the others has a letter between two of theirs, and without the blanks in those places."""
    return cut_at(pieces, sorted(char["bbox"][0] for piece in others for char in ink_of(piece)))


def cut_at(pieces, starts):
    """Pieces of a line, cut at these places and without the blanks there."""
    cut = []
    for piece in pieces:
        parts, at = [[]], None
        for n, char in ((n, char) for n, span in enumerate(piece["spans"]) for char in span["chars"]):
            left, _, right, _ = char["bbox"]
            if char["c"].strip():
                here = bisect(starts, left + 0.5)
                if at not in (None, here):
                    parts.append([])
                at = here
            elif bisect(starts, left - 0.5) < bisect(starts, right - 0.5):
                continue
            parts[-1].append((n, char))
        for part in parts:
            spans = []
            for n, found in groupby(part, key=lambda found: found[0]):
                spans.append(part_of(piece["spans"][n], [char for _, char in found]))
            if spans:
                cut.append(piece | {"spans": spans, "left": spans[0]["bbox"][0], "right": spans[-1]["bbox"][2]} if len(parts) > 1 else piece | {"spans": spans})
    return cut


def part_of(span, chars):
    """Some of a span's letters as a span of their own."""
    if len(chars) == len(span["chars"]):
        return span
    box = min(char["bbox"][0] for char in chars), span["bbox"][1], max(char["bbox"][2] for char in chars), span["bbox"][3]
    return span | {"chars": chars, "text": "".join(map(letters_of, chars)), "bbox": box, "origin": chars[0]["origin"]}


def by_height(line):
    """A line as it is, or as several if it has words in it that stand higher or lower than those far beside them. A number stands so beside the two
    lines of its label."""
    parts, last = [[]], None
    for n, span in enumerate(line["spans"]):
        for char in span["chars"]:
            if char["c"].strip():
                if last:
                    beside = max(char["bbox"][0] - last["bbox"][2], last["bbox"][0] - char["bbox"][2])
                    if abs(char["origin"][1] - last["origin"][1]) > 0.4 * span["size"] and beside > 0.8 * span["size"]:
                        parts.append([])
                last = char
            parts[-1].append((n, char))
    if len(parts) == 1:
        return [line]
    lines = []
    for part in parts:
        spans = [part_of(line["spans"][n], [char for _, char in found]) for n, found in groupby(part, key=lambda found: found[0])]
        box = min(span["bbox"][0] for span in spans), line["bbox"][1], max(span["bbox"][2] for span in spans), line["bbox"][3]
        lines.append(line | {"spans": spans, "bbox": box})
    return lines


def ink_of(line):
    """The letters of a line that can be seen."""
    return [char for span in line["spans"] for char in span["chars"] if char["c"].strip()]


def into_gaps(rows):
    """Puts words back into their lines that the file holds apart from them, such as links, which some programs draw after the rest. They stand in
    its gaps, or right before or after the line."""
    lines, moved = {}, set()
    for row in rows:
        lines.setdefault(round(row["base"]), []).append(row)
    for row in sorted(rows, key=lambda row: row["right"] - row["left"]):
        for other in (other for base in range(round(row["base"]) - 1, round(row["base"]) + 2) for other in lines.get(base, [])):
            level = row["level"] and other["level"] and abs(row["base"] - other["base"]) < 0.2 * row["size"]
            space = max(other["left"] - row["right"], row["left"] - other["right"])
            if not level or other is row or id(other) in moved or space > 0.6 * row["size"]:
                continue
            drawn = sorted((*char["bbox"][::2], n) for n, found in enumerate((row, other)) for piece in found["pieces"] for char in ink_of(piece))
            if all(first[1] - second[0] < 1 for first, second in pairwise(drawn) if first[2] != second[2]):
                other["pieces"] = woven(other["pieces"], row["pieces"]) + woven(row["pieces"], other["pieces"])
                other.update(left=min(row["left"], other["left"]), right=max(row["right"], other["right"]), text=other["text"] + row["text"])
                moved.add(id(row))
                break
    return [row for row in rows if id(row) not in moved]


def covered(page, trace):
    """Which letters of which spans do not show, because something was drawn over them and other text on top of that. Some programs change what a page
    says in this way. What was drawn can be see-through or cut to a part of its size, so the page itself is asked: where letters stick out from under
    later ones, there must be no ink. Those of one line that were drawn between the same covers stand or go together."""
    def is_even(shades):
        # An Arabic zero is a mere dot.
        most = max(range(256), key=shades.__getitem__)
        return sum(shades[max(0, most - 12):most + 13]) > 0.995 * sum(shades)

    a, b, c, d, e, f = page.rotation_matrix * pymupdf.Matrix(2, 2)

    def place(letter, edge=0):
        _, left, top, right, bottom, *_ = letter
        x, y = (sorted(p * across + q * down + r for across, down in ((left, top + edge), (right, bottom - edge))) for p, q, r in ((a, c, e), (b, d, f)))
        return floor(x[0] + 0.001), floor(y[0] + 0.001), ceil(x[1] - 0.001), ceil(y[1] - 0.001)

    first = min((span["seqno"] for span in trace), default=inf)
    boxes = [(order, *box) for order, (kind, box) in enumerate(page.get_bboxlog()) if order > first and kind in ("fill-path", "fill-image", "fill-shade")]
    letters = sorted(
        (char[3][1] + char[3][3], *char[3], span["seqno"], n, m)
        for n, span in enumerate(trace) if boxes and span["type"] != 3 for m, char in enumerate(span["chars"]) if chr(char[0]).strip()
    )
    under, covers = set(), []
    for order, left, top, right, bottom in boxes:
        level = letters[bisect(letters, (2 * top,)):bisect(letters, (2 * bottom,))]
        inside = [letter for letter in level if left - 0.5 < letter[1] and letter[3] < right + 0.5]
        below = [letter for letter in inside if letter[5] < order]
        if 0 < len(below) < len(inside):
            under.update(below)
            covers.append(order)
    if not under:
        return set()
    from PIL import Image, ImageDraw

    drawing = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), colorspace=pymupdf.csRGB, alpha=False)
    picture = Image.frombytes("RGB", (drawing.width, drawing.height), drawing.samples)
    free, found, layers, tally = Image.new("L", picture.size, 255), [], {}, {}
    letters.sort(key=lambda letter: letter[5])
    for letter in sorted(under, key=lambda letter: -letter[5]):
        *_, order, n, m = letter
        while letters[-1][5] > order:
            ImageDraw.Draw(free).rectangle(place(letters.pop()), fill=0)
        (along, across), (_, _, (x, y), _) = trace[n]["dir"], trace[n]["chars"][m]
        layer = bisect(covers, order)
        found.append(((layer, round(along, 1), round(across, 1)), y * along - x * across, [], n, m))
        line = tally.setdefault((*found[-1][0], round(found[-1][1])), [0, 0])
        # A line of which so many letters show is seen as a whole.
        if line[0] >= 12 and not line[1]:
            continue
        # The later parts of letters joined into one have no width, and rules of tables may run along the edges of letters.
        for edge in ((letter[4] - letter[2]) / 5 if chr(trace[n]["chars"][m][0]).isalnum() else 0, 0) if letter[3] - letter[1] > 0.1 else ():
            shades = picture.crop(place(letter, edge)).histogram(free.crop(place(letter, edge)))
            if sum(shades) > 36:
                found[-1][2].append(all(is_even(shades[start:start + 256]) for start in (0, 256, 512)))
                layers.setdefault(layer, []).extend(found[-1][2])
                line[0], line[1] = line[0] + 1, line[1] + found[-1][2][0]
                break
    found.sort()
    starts = [n for n, (last, one) in enumerate(pairwise(found), 1) if one[0] != last[0] or one[1] - last[1] > 2]
    gone = set()
    for start, end in pairwise([0, *starts, len(found)]):
        empty = [is_empty for _, _, judged, _, _ in found[start:end] for is_empty in judged]
        empty, least = (empty, 0.2) if empty else (layers.get(found[start][0][0], [False]), 0.6)
        gone.update((n, m) for *_, n, m in found[start:end] if sum(empty) > least * len(empty))
    # With all letters of a span its blanks go as well.
    for n in {n for n, _ in gone}:
        blanks = {(n, m) for m, (code, *_) in enumerate(trace[n]["chars"]) if not chr(code).strip()}
        gone |= blanks if len({m for k, m in gone if k == n} | {m for _, m in blanks}) == len(trace[n]["chars"]) else set()
    return gone


class Places:
    """What stands where on a page, to be taken one by one. Two readings of a page can put the same letter a little apart."""

    def __init__(self, found):
        self.spots = {}
        for (x, y), what in found:
            self.spots.setdefault((round(x), round(y)), []).append((x, y, what))

    def take(self, x, y, *whats):
        for spot in ((round(x) + a, round(y) + b) for a in (0, -1, 1) for b in (0, -1, 1)):
            for place in self.spots.get(spot, ()):
                if abs(place[0] - x) < 0.2 and abs(place[1] - y) < 0.2 and place[2] in whats:
                    self.spots[spot].remove(place)
                    return place
        return None


def without_covered(blocks, whole, under, turn):
    """The lines without the letters that are covered, and those letters alone. `whole` has everything in the order in which it was drawn, before the
    page takes a `turn`, and `under` which letters of which spans are covered."""
    a, b, c, d, e, f = turn
    letters = ((*char[2], (n, m) in under) for n, span in enumerate(whole) for m, char in enumerate(span["chars"]))
    places, parts = Places(((a * x + c * y + e, b * x + d * y + f), is_covered) for x, y, is_covered in letters), {}
    for span in (span for lines in blocks for line in lines for span in line["spans"]):
        parts[id(span)], gone = ([], []), False
        for char in span["chars"]:
            place = places.take(*char["origin"], False, True)
            # The second letter of two that are drawn as one has no place of its own.
            gone = place[2] if place else gone
            parts[id(span)][gone].append(char)
    halves = [
        [line | {"spans": [span | {"chars": parts[id(span)][gone]} for span in line["spans"] if parts[id(span)][gone]]} for line in lines]
        for gone in (False, True) for lines in blocks
    ]
    halves = [[line for line in lines if line["spans"]] for lines in halves]
    return halves[:len(blocks)], halves[len(blocks):]


def still_shown(lines, shown):
    """The lines that are not cut away from the page, as what a chart or a table said before can still be in a file. `shown` has the letters of which
    something is left. What goes on from them counts as well: the end of a line that runs out of its cell, and the lines of it right above or below."""
    places, found = Places((char["origin"], char["c"]) for line in shown for char in ink_of(line)), []
    # Of two copies in the same place it is the later one that shows.
    for line in reversed(lines):
        ink, span = ink_of(line), max(line["spans"], key=lambda span: len(span["chars"]))
        left = [char for char in ink if places.take(*char["origin"], char["c"])]
        start, end = min((char["bbox"][0] for char in ink), default=0), max((char["bbox"][2] for char in ink), default=0)
        found.append([not ink or bool(left), line, (span["font"], round(span["size"]), line["dir"]), start, end, span["origin"][1]])
    seen = [place for place in found if place[0]]

    def goes_on(place, other):
        (_, _, kind, start, end, base), (_, _, other_kind, other_start, other_end, other_base) = place, other
        beside = min(abs(start - other_start), abs(end - other_end), abs(start + end - other_start - other_end) / 2) < 0.3 * kind[1]
        free = not any(kind == one and abs(base - y) < 0.2 * kind[1] and start < right and left < end for _, _, one, left, right, y in seen)
        return kind == other_kind and kind[2][0] > 0.99 and beside and 0.8 * kind[1] < abs(base - other_base) < 1.7 * kind[1] and free

    for order in (found, found[::-1]):
        for last, place in pairwise(order):
            place[0] = place[0] or (last[0] and goes_on(place, last))
    return [line for stays, line, *_ in reversed(found) if stays]


def letters_of(char):
    # TeX draws the stroke through a sign, as in \u2260, before it and without any width, and its fonts call that a 6.
    return STROKE if char["c"] == "6" and char["bbox"][2] - char["bbox"][0] < 0.01 else char["c"]


def drop_reprints(lines):
    """Takes out letters that are printed again in the same place. Bold is sometimes made that way, and then the pieces of a sentence overlap."""
    printed = {}
    for line in lines:
        left, _, right, _ = line["bbox"]
        height = round(line["spans"][0]["chars"][0]["origin"][1])
        over = [other for y in range(height - 1, height + 2) for other in printed.get(y, ()) if min(right, other["bbox"][2]) - max(left, other["bbox"][0]) > 1]
        printed.setdefault(height, []).append(line)
        for other in over:
            shorter, longer = sorted((line, other), key=lambda line: len(ink_of(line)))
            spots, reach = [(char["c"], *char["origin"]) for char in ink_of(longer)], 0.1 * max((span["size"] for span in line["spans"]), default=0)
            start, end = min((x for _, x, _ in spots), default=0) - reach, max((x for _, x, _ in spots), default=0) + reach
            here = [char for char in ink_of(shorter) if start < char["origin"][0] < end]
            same = {id(char) for char in here if any(char["c"] == c and max(abs(char["origin"][0] - x), abs(char["origin"][1] - y)) < reach for c, x, y in spots)}
            # Something else can also lie under a line, and then only single letters are the same.
            if len(same) > 0.9 * len(here):
                for span in shorter["spans"]:
                    span["chars"] = [char for char in span["chars"] if id(char) not in same]
                shorter["spans"] = [span for span in shorter["spans"] if span["chars"]] if ink_of(shorter) else []


def add_rials(lines, places):
    """Puts the rial's sign where it is drawn as a shape: into the line that has the nearest letters beside it."""
    for left, top, right, bottom in places:
        found, nearest = None, 3
        for line in lines:
            for n, span in enumerate(line["spans"]):
                size, base = span["size"], span["origin"][1]
                if line["dir"][0] > 0.99 and base - size < (top + bottom) / 2 < base + 0.3 * size:
                    away = min((max(char["bbox"][0] - right, left - char["bbox"][2]) / size for char in span["chars"] if char["c"].strip()), default=nearest)
                    if away < nearest:
                        found, nearest = (line, n, span), away
        if found:
            line, n, span = found
            sign = {"c": signs.RIAL, "origin": (left, span["origin"][1]), "bbox": (left, top, right, bottom), "drawn": True}
            before = [char for char in span["chars"] if char["bbox"][0] + char["bbox"][2] < left + right]
            after = [char for char in span["chars"] if char["bbox"][0] + char["bbox"][2] >= left + right]
            own = span | {"chars": [sign], "text": signs.RIAL, "origin": sign["origin"], "bbox": sign["bbox"]}
            line["spans"][n:n + 1] = [*(part_of(span, chars) for chars in [before] if chars), own, *(part_of(span, chars) for chars in [after] if chars)]


def called_on(page, trace, learned={}):
    """What the file calls otherwise than it is drawn, by its place and the name it has there: signs that only their fonts have names for or that were
    `learned`, and brackets that look the other way, as among Arabic most files name them after their role."""
    doc, known, found, near = page.parent, None, {}, {}
    has_arabic = any(arabic.RIGHT_TO_LEFT.match(chr(code)) for span in trace for code, *_ in span["chars"])

    @cache
    def sign_of(font, drawing, letter, width):
        xrefs = known.get(font, ())
        if letter in signs.ODD or signs.numbered(font) is not None:
            sign = signs.called(fonts.name_of(doc, xrefs, drawing), font)
            # Some letters go by marks that are meant for programs, and those say nothing.
            shows = letter < " " and any((fonts.outline(doc, xref, drawing) or ((),))[0] for xref in xrefs)
            sign = sign or ("" if has_arabic else learned.get(arabic.key_of(font, drawing, ord(letter)), ""))
            return sign or "\ufffd" * shows
        looks = {fonts.opens(doc, xref, drawing) for xref in fonts.as_wide(doc, xrefs, drawing, width)} - {None}
        return letter.translate(arabic.MIRRORED) if looks == {not arabic.OPENS[letter]} else ""

    for span in trace:
        numbered = signs.numbered(span["font"]) is not None
        for code, drawing, origin, box in span["chars"]:
            letter = chr(code)
            if drawing >= 0 and (numbered or letter in signs.ODD or letter in arabic.OPENS):
                known = fonts.fonts_on(doc, [page.number]) if known is None else known
                sign = sign_of(span["font"], drawing, letter, round((box[2] - box[0]) / span["size"], 3) if span["size"] else 0)
                x, y = pymupdf.Point(origin) * page.rotation_matrix
                found[round(x), round(y), letter] = sign
                # Another reading of the page can put it a little apart.
                near |= {(round(x + a), round(y + b), letter): sign for a in (-0.2, 0.2) for b in (-0.2, 0.2)}
    return near | found


def lines_on(page, whole, under):
    """The page's lines, by the blocks that they are stored in, and in the same way what of them does not show."""
    words = page.get_textpage(clip=page.rect, flags=AS_DRAWN, matrix=page.rotation_matrix)
    shown = page.get_textpage(clip=page.rect, flags=AS_DRAWN | pymupdf.TEXT_CLIP, matrix=page.rotation_matrix)
    blocks = bitmaps.lines_of([found["lines"] for found in words.extractRAWDICT()["blocks"]], words, page)
    blocks, hidden = without_covered(blocks, whole, under, page.rotation_matrix) if under else (blocks, [[] for _ in blocks])
    if words.extractText() != shown.extractText():
        lines = [line for found in shown.extractRAWDICT()["blocks"] for line in found["lines"]]
        kept = {id(line) for line in still_shown([line for lines in blocks for line in lines], lines)}
        hidden = [covered + [line for line in lines if id(line) not in kept] for covered, lines in zip(hidden, blocks)]
        blocks = [[line for line in lines if id(line) in kept] for lines in blocks]
    return blocks, hidden


def rows_on(page, blocks, slanted, drawn, called):
    """The level lines of the `blocks`, and the slanted ones if asked for. The cells of a table's line are stored apart but belong together. Signs
    `called` something by their fonts alone get in as well."""
    rows, width, height = [], page.rect.width, page.rect.height
    for span in (span for lines in blocks for line in lines for span in line["spans"]):
        meant = signs.meant_by(span["font"])
        for char in span["chars"]:
            char["c"] = called.get((*map(round, char["origin"]), char["c"])) or char["c"].translate(meant)
    drop_reprints([line for lines in blocks for line in lines])
    add_rials([line for lines in blocks for line in lines], [pymupdf.Rect(place) * page.rotation_matrix for place in signs.rials_in(drawn)])
    blocks = [[part for line in lines for part in (by_height(line) if line["dir"][0] > 0.99 else [line])] for lines in blocks]
    for block, lines in enumerate(blocks):
        for line in lines:
            if not line["spans"]:
                continue
            # Blanks at the ends of a line can reach into the next cell.
            drawn = [char["bbox"] for span in line["spans"] for char in span["chars"] if char["c"].strip()] or [line["bbox"]]
            left, right, (across, down) = min(box[0] for box in drawn), max(box[2] for box in drawn), line["dir"]
            level, weight, letters = across > 0.99, {}, set()
            for span in line["spans"]:
                span["text"] = "".join(map(letters_of, span["chars"]))
                key = (round(span["size"], 1), round(span["origin"][1], 1))
                weight[key] = weight.get(key, 0) + len(span["text"].strip())
                letters |= {key} if re.search(r"\w", span["text"]) else set()
            size, base = max(weight, key=weight.get)
            if weight[size, base] <= 10:
                # A letter can have an index longer than itself, as in the d with "model" below it.
                larger = [key for key in letters if size < key[0] < size / 0.55 and 0 < abs(base - key[1]) < 0.5 * key[0]]
                size, base = max(larger, default=(size, base))
            # Pages also hold leftovers beyond their edges.
            visible = weight[size, base] and 0 <= (left + right) / 2 <= width and 0 <= base <= height
            if not visible or not (level or (slanted and max(abs(across), abs(down)) < 0.99)):
                continue
            piece = {"spans": line["spans"], "left": left, "right": right, "base": base}
            text = "".join(span["text"] for span in line["spans"])
            last = rows[-1] if rows and level and rows[-1]["level"] else None
            beside = last and abs(base - last["pieces"][-1]["base"]) < 0.2 * size
            if beside and max(left - last["pieces"][-1]["right"], last["pieces"][-1]["left"] - right) > -1:
                last.update(left=min(left, last["left"]), right=max(right, last["right"]), text=last["text"] + text)
                last["pieces"].append(piece)
            else:
                rows.append({"block": block, "pieces": [piece], "text": text, "left": left, "right": right, "base": base, "size": size or 1, "level": level})
    return into_gaps(rows)


def top_to_bottom(rows):
    """Lines in the order of the file, unless it has some long after others that stand below them, such as a table's heading after its
    numbers. Columns side by side stay as they are."""
    def above(a, b, lines):
        shared = min(a["right"], b["right"]) - max(a["left"], b["left"])
        return b["base"] - a["base"] > lines * max(a["size"], b["size"]) and shared > 0.2 * min(a["right"] - a["left"], b["right"] - b["left"])

    if not any(above(row, earlier, 3) for n, row in enumerate(rows) for earlier in rows[:n]):
        return rows
    below = [[n for n, other in enumerate(rows) if above(row, other, 1)] for row in rows]
    waits = [sum(n in lower for lower in below) for n in range(len(rows))]
    ready, order = [n for n, count in enumerate(waits) if count == 0], []
    while ready:
        order.append(heappop(ready))
        for n in below[order[-1]]:
            waits[n] -= 1
            if waits[n] == 0:
                heappush(ready, n)
    return [rows[n] for n in order]


def plain_cells(row):
    """The cells of a line without Arabic, and from where to where each goes. Raised and lowered characters are marked, or 10\u00b3 would
    read as 103."""
    cells, spots, last, ink, size = [], [], None, None, row["size"]
    pieces = cut_at(row["pieces"], row["cuts"]) if row["cuts"] else row["pieces"]
    spans, of = [(span, piece) for piece in sorted(pieces, key=lambda piece: piece["left"]) for span in piece["spans"]], None
    for span, piece in sorted(spans, key=lambda found: found[0]["bbox"][0]) if row["level"] else spans:
        left, _, right, _ = span["bbox"]
        drawn = [char["bbox"] for char in span["chars"] if char["c"].strip()]
        gap = (drawn[0][0] - ink) / size if drawn and ink is not None else 0
        before = "".join(text for _, text in cells[-1]) if cells else ""
        ruled = drawn and ink is not None and tables.ruled(ink, drawn[0][0], row["cuts"])
        if last is None or ruled or (row["level"] and tables.apart(before, span["text"].strip(), (left - last) / size, gap)):
            cells.append([])
            spots.append((drawn[0][0] if drawn else left, right))
        elif piece is not of and left - last > 0.1 * size:
            cells[-1].append(["", " "])
        small = row["level"] and span["text"].strip() and span["size"] < 0.85 * size
        rise = (piece["base"] - span["origin"][1]) / size if small else 0
        mark = "^" if rise > 0.1 else "_" if rise < -0.05 else ""
        if cells[-1] and cells[-1][-1][0] == mark:
            cells[-1][-1][1] += span["text"]
        else:
            cells[-1].append([mark, span["text"]])
        last, of = right, piece
        if drawn:
            ink, spots[-1] = drawn[-1][2], (spots[-1][0], drawn[-1][2])
    texts = []
    for cell in cells:
        parts = [(mark, *re.fullmatch(r"(?s)(\s*)(.*?)(\s*)", text).groups()) for mark, text in cell]
        text = "".join(before + (f"{mark}{{{text}}}" if mark and len(text) > 1 else mark + text) + after for mark, before, text, after in parts).strip()
        texts.append(re.sub(f"{STROKE}(.)", lambda sign: unicodedata.normalize("NFC", sign[1] + STROKE), text))
    return [text for text in texts if text], [spot for text, spot in zip(texts, spots) if text]


def typewritten(row):
    """The width that the letters of a line share, if it is computer code or the like, and otherwise 0."""
    letters = [
        (char["bbox"][2] - char["bbox"][0], span["flags"] & pymupdf.TEXT_FONT_MONOSPACED)
        for piece in row["pieces"] for span in piece["spans"] for char in span["chars"] if char["c"].strip()
    ]
    widths = [width for width, fixed in letters if fixed]
    even = widths and max(widths) - min(widths) < 0.1 * max(widths)
    return max(widths) if row["level"] and even and letters[0][1] and len(widths) > 0.5 * len(letters) else 0


def keep_code(rows):
    """Computer code keeps its indents and spaces, as they were typed. A line alone among others is only a word or an address."""
    for code, run in groupby(rows, key=lambda row: "cells" not in row and typewritten(row) > 0):
        run = list(run)
        if not code or len(run) < 2:
            continue
        steps = [0, *(row["base"] - above["base"] for above, row in pairwise(run))]
        step = min((step for step in steps if step > 0), default=0)
        for row, down in zip(run, steps):
            text, last, width = "", min(row["left"] for row in run), typewritten(row)
            for char in sorted((char for piece in row["pieces"] for span in piece["spans"] for char in span["chars"]), key=lambda char: char["bbox"][0]):
                text += " " * round((char["bbox"][0] - last) / width) + char["c"]
                last = char["bbox"][2]
            row.update(cells=["\n" * (down > 1.5 * step) + text.rstrip()], spots=[], code=True)


def level_text(page, trace, drawn, slanted, looks, known, whole, under):
    """The text that runs level, and what the looks at it brought. With that comes what of it is `hidden`. The `trace` lacks those letters of the
    `whole` that lie `under` something."""
    called, rules = called_on(page, whole, known["letters"]), cells.rules_on(page, drawn)
    blocks, hidden = lines_on(page, whole, under)
    text, found = text_of(page, trace, drawn, rules, rows_on(page, blocks, slanted, drawn, called), looks, known, called)
    found["hidden"] = ""
    if any(hidden):
        places, gone, own = Places((char["origin"], None) for lines in hidden for line in lines for span in line["spans"] for char in span["chars"]), False, []
        a, b, c, d, e, f = page.rotation_matrix
        for span in whole:
            own.append(span | {"chars": []})
            for char in span["chars"]:
                x, y = char[2]
                # The second letter of two that are drawn as one goes with the first.
                gone = bool(places.take(a * x + c * y + e, b * x + d * y + f, None)) if char[1] >= 0 else gone
                own[-1]["chars"] += [char] if gone else []
        found["hidden"] = text_of(page, own, drawn, rules, rows_on(page, hidden, slanted, drawn, called), (), known, called)[0]
    return text, found


def text_of(page, trace, drawn, rules, rows, looks, known, called):
    """The text of these rows, and what the looks at them brought."""
    for row in rows:
        row["cuts"] = cells.cuts_in(row, rules)
    from_right = arabic.add_cells(page, trace, drawn, rows, known, called)
    keep_code(rows)
    for row in rows:
        if "cells" not in row:
            row["cells"], row["spots"] = plain_cells(row)
        if row["level"] and "code" not in row:
            tables.part_numbers(row)
    found = sight.mend(page, trace, rows, looks, from_right, known) if looks else {}
    rows = cells.put_together([row for row in rows if row["cells"]], rules, from_right)
    rows = top_to_bottom(tables.Joiner(rows, from_right).done)
    for row in rows:
        # What was mended can have other cells than before.
        row["spots"] = row["spots"] if row["level"] and len(row["spots"]) == len(row["cells"]) else []
        # In the same order on every line, so that a table's columns stay in step.
        if from_right:
            row.update(cells=row["cells"][::-1], spots=[(-right, -left) for left, right in reversed(row["spots"])])
    tables.keep_blanks(rows)
    lines, block, code = [], None, False
    for row in rows:
        text = " | ".join(row["cells"])
        text = signs.spell(text, "\u0631.\u0639." if from_right or arabic.ARABIC.search(text) else "OMR") if signs.RIAL in text else text
        if "code" not in row:
            # Dots that lead across the page to a number are as good as three.
            text = re.sub(r"(?:[\s|]*\.){5,}", " ...", " ".join(text.replace("\u200b", "").split()))
            if not text.strip(signs.MERE_PIECES):
                continue
            # A sign without a name before a text is mostly a bullet or a box to tick.
            text = re.sub("^\ufffd (?=\\S)", "\u2022 ", text)
        if code and "code" not in row:
            lines.append("```")
        # A blank line between paragraphs, but not between the lines of a table.
        if lines and block != row["block"] and not ("|" in lines[-1] and "|" in text) and not (code and "code" in row):
            lines.append("")
        if "code" in row and not code:
            lines.append("```")
        lines.append(text)
        block, code = row["block"], "code" in row
    return "\n".join(lines + ["```"] * code), found


def read_page(page, looks=(), known=arabic.UNLEARNED, turn=0):
    """A page's `text` in reading order, and after it whatever runs in another direction, such as notes in the margin. With it come the `places`
    to look at because the text may lack words there or have them wrong: at first the whole page, after a look at it single lines. If its text is
    fine, its `pictures` can still have words in them. `known` has what the file has taught, from `learn`. Without that the page is surveyed too. If
    the page is a scan that lies on its side, it takes a `turn` for that to stand upright."""
    whole, drawn = bitmaps.trace_of(page), page.get_cdrawings()
    trace, under = whole, covered(page, whole)
    if under:
        trace = [span | {"chars": [char for m, char in enumerate(span["chars"]) if (n, m) not in under]} for n, span in enumerate(whole)]
        trace = [span for span in trace if span["chars"]]
    turns = turns_for(page, trace)
    first = (turns[0] + turn) % 360
    others = [other for other in turns if other != first]
    page.set_rotation(first)
    text, found = level_text(page, trace, drawn, True, looks, known, whole, under)
    texts, hidden = [text], [found.pop("hidden")]
    for turn in others:
        page.set_rotation(turn)
        text, more = level_text(page, trace, drawn, False, (), known, whole, under)
        texts.append(text)
        hidden.append(more["hidden"])
    page.set_rotation(first)
    text = "\n\n".join(text for text in texts if text)
    if looks:
        text = "\n".join([text, *sight.in_rows(sight.trusted(beside_text(page, trace, looks[0]), text))]).strip()
    else:
        misnamed = sight.UNKNOWN.search(text) or any(map(sight.lacks_names, text.split("\n"))) or mixes_digits_up(page, trace, known["letters"])
        found["places"] = [(0, 0, 1, 1)] if misnamed or shows_more(page, drawn, text) else []
        found |= {"pictures": pictures_on(page, drawn), "links": [*links_on(page)]}
        if known is arabic.UNLEARNED:
            found["survey"] = survey(page, trace)
    text, hidden = arabic.as_written(text), unsaid(arabic.as_written("\n".join(text for text in hidden if text)), text)
    return found | {"text": f"{text}\n\n[hidden on the page]\n{hidden}".strip() if hidden else text}


def unsaid(hidden, text):
    """The lines of what is `hidden` on a page that say more than its `text`. Many are only older or second copies of what shows, and some of those lack
    the ends of their words."""
    said = {cell for line in text.split("\n") for cell in line.split(" | ")}

    def is_said(cell):
        return cell in said or not re.search(r"\w", cell) or any(cell in other and len(other) < 1.3 * len(cell) + 1 for other in said)

    return "\n".join(line for line in hidden.split("\n") if not all(map(is_said, line.split(" | "))))


def mixes_digits_up(page, trace, known=()):
    """Whether one font on a page calls neighbouring drawings the same digit."""
    if not sight.mixes_digits_up(trace, known):
        return False
    # It can also be several by one name: some that have only a part of the letters each, with a sign of their own before the name, and some that are
    # not in the file at all.
    pymupdf.TOOLS.set_subset_fontnames(True)
    trace = page.get_texttrace()
    pymupdf.TOOLS.set_subset_fontnames(False)
    missing = {name for _, kind, _, name, *_ in page.get_fonts() if kind == "n/a"}
    return sight.mixes_digits_up([span for span in trace if span["font"] not in missing], known)


def links_on(page):
    link, words = page.first_link, None
    while link:
        if link.is_external and link.uri.startswith("http"):
            words = words or page.get_textpage(flags=AS_DRAWN)
            yield link.uri, " ".join(page.get_textbox(link.rect, textpage=words).split())[:120]
        link = link.next


def shapes_level(page, trace):
    """The drawings on a page, turned so that most of its text runs level."""
    page.set_rotation(turns_for(page, trace)[0])
    return arabic.shapes_on(page, trace, arabic.is_persian(page.get_text()))


def survey(page, trace):
    """What can be told of a page at a glance: how many `letters` and other signs it has, how many of those are `arabic`, the `share` of these among
    letters alone, and whether some look `misnamed`. If it has either, also its `drawings`: how often each is used, the longest name it has there, its
    width in letter heights, and its usual gap to the next."""
    text = " ".join("".join(chr(code) for code, *_ in span["chars"]) for span in trace)
    found, unnamed = {"letters": len(text), "arabic": len(arabic.RIGHT_TO_LEFT.findall(text)), "share": arabic.share_of(text), "drawings": {}}, text.count("\ufffd")
    found["misnamed"] = unnamed > 0.1 * len(text) or bool(sight.UNKNOWN.search(text)) or mixes_digits_up(page, trace)
    shapes = shapes_level(page, trace) if found["arabic"] or found["misnamed"] or unnamed else {}
    usual = arabic.usual_gaps(shapes)
    for shape in (shape for line in shapes.values() for shape in line):
        width = (shape["right"] - shape["left"]) / shape["size"]
        if width > 0.001:
            times, name, widest, _ = found["drawings"].get(shape["key"], (0, "", 0, 0))
            # A vowel mark is no letter, but it is not without a name either.
            name = max(drawings.bare(shape["letters"]) or shape["letters"].strip(), name, key=len)
            found["drawings"][shape["key"]] = times + 1, name, max(width, widest), usual.get(shape["key"], 0)
    found["misnamed"] |= any(map(drawings.has_odd_part, found["drawings"]))
    return found


def blanks_among(doc, names, widths):
    """The drawings without any lines in them. Some files call letters blanks, and others have no name for either."""
    unnamed, blanks = {}, set()
    for key in (key for key, name in names.items() if drawings.is_unnamed(name)):
        font, _, place = drawings.drawing_of(key).rpartition(" ")
        unnamed.setdefault(font, {})[key] = int(place)
    known = fonts.fonts_on(doc, range(len(doc))) if unnamed else {}
    for font, places in unnamed.items():
        # Of several fonts by one name it is the one where the drawing is nearly as wide as on the page. Among those one can lack it.
        best = {}
        for xref in known.get(font, ()):
            for key in (key for key in places if best.get(key) != (0, False)):
                if found := fonts.outline(doc, xref, places[key]):
                    reach, width = found
                    best[key] = min(best.get(key, (inf, True)), (round(abs(width - widths[key]) / 0.005), not reach))
        blanks |= {key for key in places if best.get(key, (False, not names[key]))[1]}
    return blanks


def learn(doc, looks, drawn):
    """What the file's drawings stand for where it names them wrongly or not at all, from the lines seen on some of its pages. `drawn` has the
    name and the width of each drawing in the file, and its gaps to the next on each page."""
    pages = {number: shapes_level(page := doc[number - 1], bitmaps.trace_of(page)) for number in looks}
    names, widths = ({key: found[n] for key, found in drawn.items() if found[0] != drawings.PIECE} for n in (0, 1))
    # A drawing that has several letters in it somewhere has them everywhere.
    several, single = {}, {key: (drawings.drawing_of(key), names[key][:1], round(widths[key], 2)) for key in names if " + " not in key}
    for key in (key for key in single if len(names[key]) > 1):
        several.setdefault(single[key], names[key])
    names |= {key: several[place] for key, place in single.items() if place in several}
    blanks = blanks_among(doc, names, widths)
    pairs = [pair for number, seen in looks.items() for pair in drawings.matches(doc[number - 1], pages[number], blanks, seen)]
    known = drawings.learn(pairs, {key: name for key, name in names.items() if key not in blanks})
    spaces = [space for number, seen in looks.items() for space in drawings.spaces_seen(doc[number - 1], pages[number], blanks, known["letters"], seen)]
    # One that only stretches others is no vowel mark elsewhere.
    joined = {key: name for key, name in names.items() if len(name) > 1 and " + " not in key}
    lines = {drawings.drawing_of(key) for key, (name, *_) in drawn.items() if name == drawings.PIECE}
    marks = {key: drawings.PIECE for key, name in names.items() if name and not drawings.bare(name) and drawings.drawing_of(key) in lines}
    letters = joined | known["letters"] | marks | {key: " " for key in blanks if names[key]}
    usual = {key: gap for key, (*_, gaps) in drawn.items() if (gap := round(median(gaps), 3)) < 0}
    digits = arabic.arabic_digits(doc, range(len(doc)), drawn, widths) | {key for key, name in letters.items() if re.fullmatch("[\u0660-\u0669]", name)}
    letters |= digits_of_one_kind({key: letters.get(key, names.get(key, "")) for key in digits}, {key: len(drawn[key][2]) for key in digits})
    return known | drawings.learn_gaps(spaces) | {"letters": letters, "usual": usual, "digits": sorted(digits)}


def digits_of_one_kind(called, times):
    """Many files call some of their Arabic digits by the Latin ones and some not. Then all are given as they are drawn, but if hardly any go by their
    own names, all are given as Latin ones. `times` tells how often each is used."""
    called = {key: name for key, name in called.items() if re.fullmatch(r"\d", name)}
    own = sum(times[key] for key, name in called.items() if name > "9") > 0.1 * sum(times[key] for key in called)
    return {key: chr((0x660 if own else 0x30) + int(name)) for key, name in called.items()}


def has_arabic(doc, numbers):
    """Whether a few of the pages show any, from all over the file."""
    return any(arabic.RIGHT_TO_LEFT.search(doc[number - 1].get_text()) for number in numbers[:: max(1, len(numbers) // 6)])


@cache
def lessons(file):
    """What reading a PDF has taught so far, from the file where that was left."""
    if not file:
        return arabic.UNLEARNED
    with open(file) as f:
        known = json.load(f)
    return known | {name: {*known[name]} for name in ("sure", "digits")}


def do(doc, work, number, known="", **job):
    """One job on one page: to `survey` it, to `read` it, to `cut` it into parts to look at, to `draw` one, or to `add` what was seen in its pictures
    to its text."""
    page = doc[number - 1]
    stood = page.rotation
    try:
        if work == "survey":
            return survey(page, bitmaps.trace_of(page))
        if work == "read":
            return read_page(page, known=lessons(known), **job)
        if work == "add":
            return with_pictures(page, **job)
        if work == "cut":
            return parts_of(page, **job)
        file = job.pop("file")
        picture_of(page, **job).save(file)
        return {"own": own_height(page, job["place"])}
    finally:
        # The file would keep how the page was turned.
        page.set_rotation(stood)


if __name__ == "__main__":
    # A long PDF is shared among several of these. What is wrong with it gets printed as well, so the answers have a channel of their own.
    answers = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    with pymupdf.open(sys.argv[1]) as doc:
        for line in sys.stdin:
            print(json.dumps(do(doc, **json.loads(line))), file=answers, flush=True)
