"""Cells of a table that go over several lines."""
import re
from bisect import bisect, bisect_left
from itertools import pairwise, takewhile
from math import inf

from tables import gutter_of, shared

# Areas thinner than this are lines.
THIN = 2.5
NUMBERS = re.compile(r"[\d\s.,\u060c\u066b\u066c()%\u066a+*/:\u2013\u2014\u2212-]+")
WORD = re.compile(r"[^\W\d_]{3}")
ARABIC, LATIN = re.compile("[\u0621-\u06d3]{2}"), re.compile("[A-Za-z\u00c0-\u024f]{2}")
# Chinese and Japanese put no blanks between words.
NO_BLANKS = re.compile("[\u3000-\u30ff\u3400-\u9fff\uff00-\uff60]")
LISTED = re.compile(r"[\u2022\u00b7\u25aa\u25cf\u25e6*\u2013\u2014-] |\d{1,2}[.)-] |\(")


def joined(lines):
    """Pieces of lines at one place as whole ones: many programs draw a line anew for each cell, or as dots."""
    whole = []
    for place, start, end in sorted(lines):
        # Those at nearly the same place are one.
        near = (other for other in reversed(whole[-60:]) if place - other[0] < 0.8 and start - other[2] < 4 and other[1] - end < 4)
        if other := next(near, None):
            other[1:] = min(start, other[1]), max(end, other[2])
        else:
            whole.append([place, start, end])
    return [line for line in whole if line[2] - line[1] > 6]


def is_box(drawing):
    """Whether an area drawn in lines and curves is a box, which can have round corners."""
    left, top, right, bottom = drawing["rect"]
    straight = [abs(a[0] - b[0]) + abs(a[1] - b[1]) for kind, a, b, *_ in drawing["items"] if kind == "l" and min(abs(a[0] - b[0]), abs(a[1] - b[1])) < 0.5]
    return sum(straight) > 0.6 * 2 * (right - left + bottom - top)


def rules_on(page, drawn):
    """The level and the upright lines drawn on a page, each with its place and where it starts and ends, and among them the edges of areas in
    another colour."""
    a, b, c, d, e, f = page.rotation_matrix
    width, height = page.rect.width, page.rect.height
    level, upright, areas = [], [], []

    def add(first, second):
        (x0, y0), (x1, y1) = ((a * x + c * y + e, b * x + d * y + f) for x, y in (first, second))
        if abs(y0 - y1) < 0.5 < abs(x0 - x1):
            level.append(((y0 + y1) / 2, min(x0, x1), max(x0, x1)))
        elif abs(x0 - x1) < 0.5 < abs(y0 - y1):
            upright.append(((x0 + x1) / 2, min(y0, y1), max(y0, y1)))

    for drawing in drawn:
        filled = "f" in drawing["type"]
        for kind, *points in drawing["items"] if not filled or len(drawing["items"]) < 50 else ():
            if kind == "l" and not filled:
                add(*points)
            elif kind == "re":
                left, top, right, bottom = points[0]
                if filled:
                    areas.append((left, top, right, bottom, drawing["fill"]))
                else:
                    for first, second in pairwise(((left, top), (right, top), (right, bottom), (left, bottom), (left, top))):
                        add(first, second)
        if filled and is_box(drawing):
            areas.append((*drawing["rect"], drawing["fill"]))
    places = []
    for left, top, right, bottom, colour in areas:
        x0, x1 = sorted((a * left + c * top + e, a * right + c * bottom + e))
        y0, y1 = sorted((b * left + d * top + f, b * right + d * bottom + f))
        if x1 - x0 < THIN or y1 - y0 < THIN:
            if y1 - y0 < x1 - x0:
                level.append(((y0 + y1) / 2, x0, x1))
            else:
                upright.append(((x0 + x1) / 2, y0, y1))
        elif y1 - y0 > 6 and x1 - x0 > 6 and (x1 - x0) * (y1 - y0) < 0.8 * width * height:
            places.append((x0, y0, x1, y1, colour))
    # The edge between two areas in the same colour does not show.
    for x0, y0, x1, y1, colour in places if len(places) < 2000 else ():
        alike = [other for other in places if other[4] == colour]
        x, y = (x0 + x1) / 2, (y0 + y1) / 2

        def shows(x, y):
            return not any(other[0] < x < other[2] and other[1] < y < other[3] for other in alike)

        level += [(place, x0, x1) for place, beyond in ((y0, y0 - 1), (y1, y1 + 1)) if shows(x, beyond)]
        upright += [(place, y0, y1) for place, beyond in ((x0, x0 - 1), (x1, x1 + 1)) if shows(beyond, y)]
    return joined(level), joined(upright)


def cuts_in(row, rules):
    """Where upright lines are drawn across the height of a line of text."""
    top, bottom = row["base"] - 0.6 * row["size"], row["base"]
    return [x for x, start, end in rules[1] if row["left"] < x < row["right"] and start < top and end > bottom] if row["level"] else []


def box(piece):
    """From where to where a piece of a column goes, and the heights of its first and last line."""
    return min(row["left"] for row in piece), max(row["right"] for row in piece), piece[0]["base"], piece[-1]["base"]


def spots_of(group):
    """From where to where each cell of a line of a table goes."""
    return [spot for piece in group for spot in (piece[0]["spots"] if len(piece) == 1 and len(piece[0]["spots"]) > 1 else [box(piece)[:2]])]


def same_columns(a, b):
    """Whether two lines of a table have their cells in the same places. `a` and `b` say from where to where each cell goes."""
    over = [[n for n, other in enumerate(b) if shared(spot, other) > 0] for spot in a]
    single = [found[0] for found in over if found]
    return len(single) > 1 and all(len(found) < 2 for found in over) and len(set(single)) == len(single)


def tables_among(groups):
    """Lines of tables, with their cells in the same places one below the other. Up to two lines with a single cell can stand in between."""
    run, between = [], 0
    for group in groups:
        if len(spots_of(group)) < 2:
            between += 1
            if between > 2 and run:
                yield run
                run = []
            continue
        top, size = min(piece[0]["base"] for piece in group), group[0][0]["size"]
        above = max(piece[-1]["base"] for piece in run[-1]) if run else 0
        if run and not (same_columns(spots_of(run[-1]), spots_of(group)) and 0.5 * size < top - above < 8 * size):
            yield run
            run = []
        run.append(group)
        between = 0
    if run:
        yield run


def kind_of(group):
    """How the lines in the cells of a table's line stand to each other, or nothing if they are no words that go on from line to line."""
    longer, size = [piece for piece in group if len(piece) > 1], group[0][0]["size"]
    if len(group) < 2 or not longer or max(map(len, group)) > 12:
        return ""
    for piece in longer:
        texts = [row["cells"][0] for row in piece]
        if sum(bool(NUMBERS.fullmatch(text)) for text in texts) > 0.5 * len(texts) or sum("=" in text for text in texts) > 1 or not any(map(WORD.search, texts)):
            return ""
    first, last = ([piece[n]["base"] for piece in group] for n in (0, -1))
    if len(set(map(len, group))) == 1 and max(first) - min(first) < 0.2 * size:
        return "same"
    middles = [(a + b) / 2 for a, b in zip(first, last)]
    return "middle" if max(middles) - min(middles) < 0.35 * size else "other"


def width_of(piece, upright, spots):
    """How wide a cell is inside, if there are rules beside it and no other of the line's `spots` is there too."""
    left, right, top, bottom = box(piece)
    beside = [rule for rule in upright if rule[1] < top + 1 and rule[2] > bottom - 1]
    before, after = max((x for x, *_ in beside if x < left + 1), default=None), min((x for x, *_ in beside if x > right - 1), default=None)
    if before is not None and after is not None and sum(shared(spot, (before, after)) > 1 for spot in spots) < 2:
        return after - before - 2 * max(2, min(left - before, after - right))
    return None


def rooms_in(piece, width):
    """For each line of a cell but the last how much room it has left beyond the next word."""
    return [
        width - (above["right"] - above["left"]) - (row["right"] - row["left"]) * len(words.split()[0]) / len(words) - 0.3 * row["size"]
        for above, row in pairwise(piece) for words in row["cells"][:1]
    ]


def text_of(piece, width):
    """The text of a cell. Its lines go on from one to the next, unless they are numbers, change the script, or one after the other ends although
    the next word had room in it."""
    texts, size = [row["cells"][0] for row in piece], piece[0]["size"]
    left, right, *_ = box(piece)
    width = width or right - left
    short = [room > max(size, 0.12 * width) and not words[0].islower() and not LISTED.match(words) for room, words in zip(rooms_in(piece, width), texts[1:])]
    entries = len(short) > 1 and sum(short) >= max(2, len(short) - 1) and width > 10 * size
    text = texts[0]
    for (first, words), ends in zip(pairwise(texts), short):
        numbers = NUMBERS.fullmatch(first) and NUMBERS.fullmatch(words)
        unbroken = re.search(r"[^\W\d_]-$", first) or NO_BLANKS.match(first[-1]) and NO_BLANKS.match(words)
        text += ("" if unbroken else " / " if numbers or entries and ends or changes_script(first, words) else " ") + words
    return text


def changes_script(first, second):
    """Whether one text has only Arabic letters and the other only Latin ones."""
    kinds = [(bool(ARABIC.search(text)), bool(LATIN.search(text))) for text in (first, second)]
    return sorted(kinds) == [(False, True), (True, False)]


def heights_of(column):
    """The heights of the lines in a cell."""
    found = sorted(item["base"] for item in column)
    return [y for n, y in enumerate(found) if not n or y - found[n - 1] > 0.3 * column[0]["size"]]


def is_number(column):
    return sum(bool(NUMBERS.fullmatch(item["text"])) for item in column) > 0.5 * len(column)


class Grid:
    """Puts the lines of a cell and the cells of a line together where rules are drawn between the lines of a table: `rows` are the lines of a page
    in the order of the file, and `rules` the lines drawn on it. A band is what stands between two level rules, on one side of the `gutter`."""

    def __init__(self, rows, rules, gutter):
        self.level, self.upright = rules
        self.gutter = gutter
        self.heights = [rule[0] for rule in self.level]
        parts, self.places, taken = {}, {}, {}
        for n, row in enumerate(rows):
            if row["level"] and "code" not in row and len(row["spots"]) == len(row["cells"]):
                for (left, right), text in zip(row["spots"], row["cells"]):
                    band = self.band_of(row, left, right)
                    parts.setdefault(band, []).append({"text": text, "left": left, "right": right, "base": row["base"], "size": row["size"], "row": n})
        self.bands = {band: self.columns_in(band, items) for band, items in parts.items() if band}
        # What has other bands within it is no cell.
        self.frames = {band for band in self.bands if any(self.holds(band, other) for other in self.bands)}
        # A cell can go over several lines of a table. It is read with the first of them.
        self.taller, beside = {}, {band: found for band in self.bands if (found := self.beside(band))}
        self.lower = {other for found in beside.values() for other in found}
        for band, found in beside.items():
            self.taller.setdefault(min(found), []).extend(self.bands.pop(band))
        for band, items in parts.items():
            for item in items:
                self.places.setdefault(item["row"], set()).add(min(beside[band]) if band in beside else band)
        made = {band: row for table in self.tables() for band in table if (row := self.row_of(rows, band, table))}
        while broken := [band for band in made if any(not self.places[item["row"]] <= made.keys() for item in self.items_of(band))]:
            for band in broken:
                del made[band]
        for band in sorted(made):
            # The line with the most cells is in its place, but a cell beside it can come before or after all of them.
            place = max({item["row"] for item in self.items_of(band)}, key=lambda n: (len(rows[n]["cells"]), -n))
            taken.setdefault(place, []).append(made[band])
        gone = {item["row"] for band in made for item in self.items_of(band)}
        self.rows = [row for n, old in enumerate(rows) for row in (taken.get(n, []) if n in gone else [old])]

    def band_of(self, row, left, right):
        """The heights of the rules above and below a part of a line. One that is only as long as the words above it underlines them."""
        most, far = 0.7 * (right - left), 15 * row["size"]
        at = bisect(self.heights, row["base"] - 0.3 * row["size"])
        near = takewhile(lambda rule: row["base"] - rule[0] < far, reversed(self.level[:at]))
        above = next((rule for rule in near if shared(rule[1:], (left, right)) > most), None)
        near = takewhile(lambda rule: rule[0] - row["base"] < far, self.level[at:])
        below = next((rule for rule in near if shared(rule[1:], (left, right)) > most and max(left - rule[1], rule[2] - right) > 2), None)
        if not above or not below:
            return None
        # A wide table can go over both pages of a sheet.
        whole = not self.gutter or any(rule[1] < self.gutter < rule[2] for rule in (above, below))
        return above[0], below[0], not whole and left > self.gutter

    def columns_in(self, band, items):
        """The parts of lines between two rules by the columns they stand in, each from top to bottom."""
        cuts = [x for x, top, bottom in self.upright if top < band[0] + 2 and bottom > band[1] - 2]
        columns = []
        for item in sorted(items, key=lambda item: item["left"]):
            place = bisect(cuts, (item["left"] + item["right"]) / 2)
            if columns and columns[-1]["place"] == place and item["left"] < columns[-1]["right"] - 0.2 * item["size"]:
                columns[-1]["items"].append(item)
                columns[-1]["right"] = max(columns[-1]["right"], item["right"])
            else:
                columns.append({"place": place, "right": item["right"], "items": [item]})
        return [sorted(column["items"], key=lambda item: (round(item["base"]), item["left"])) for column in columns]

    def within(self, band, other):
        return other != band and band[0] <= other[0] and other[1] <= band[1] and band[2] == other[2]

    def holds(self, band, other):
        return self.within(band, other) and any(shared(a, b) > 0 for a in spots_in(self.bands[band]) for b in spots_in(self.bands[other]))

    def beside(self, band):
        """The lines of a table that stand beside a taller cell."""
        columns, found = self.bands[band], []
        spots, lines = spots_in(columns), max(len(heights_of(column)) for column in columns)
        walled = any(top < band[0] + 2 and bottom > band[1] - 2 for _, top, bottom in self.upright)
        if lines > (12 if walled else 4) or band in self.frames:
            return []
        for other in (other for other in self.bands if self.within(band, other)):
            lower = spots_in(self.bands[other])
            left, right = min(spots + lower)[0], max(right for _, right in spots + lower)
            # Plain text can stand side by side in boxes as well.
            plain = lines > 4 and max(len(heights_of(column)) for column in self.bands[other]) > 4
            # A rule above or below goes over both of them.
            if not plain and other not in self.frames and any(a == b and self.goes_over(a, left, right) for a, b in zip(band[:2], other)):
                found.append(other)
        # It reaches over several of them, or at least has its words beside the only one.
        return found if len(found) > 1 or any(found[0][0] < item["base"] < found[0][1] for column in columns for item in column if found) else []

    def goes_over(self, height, left, right):
        return any(start < left + 1 and end > right - 1 for _, start, end in self.level[bisect_left(self.heights, height):bisect(self.heights, height)])

    def items_of(self, band):
        return [item for column in (*self.bands[band], *self.taller.get(band, ())) for item in column]

    def tables(self):
        """Bands that follow each other, from one rule to the next."""
        below = {}
        for band in self.bands:
            below.setdefault(band[0], []).append(band)
        done = set()
        for band in sorted(self.bands):
            if band not in done:
                table = [band]
                done.add(band)
                while following := next((other for other in below.get(table[-1][1], []) if other not in done and self.over(table[-1], other)), None):
                    table.append(following)
                    done.add(following)
                yield table

    def over(self, a, b):
        first, second = ((min(spot[0] for spot in spots), max(spot[1] for spot in spots)) for spots in (spots_in(self.bands[a]), spots_in(self.bands[b])))
        return shared(first, second) > 0

    def row_of(self, rows, band, table):
        """What stands between two rules as one line, unless it is several or none of a table."""
        own, taller = self.bands[band], self.taller.get(band, [])
        columns, items = sorted(own + taller, key=lambda column: min(item["left"] for item in column)), self.items_of(band)
        size, lines = max(item["size"] for item in items), {item["row"] for item in items}
        if band in self.frames or len(columns) < 2 and band not in self.lower or len(lines) == 1 and self.places[min(lines)] == {band}:
            return None
        # Small words beside large ones can be a tab at the edge of a page beside a heading.
        words = [max(item["size"] for item in column) for column in columns if not is_number(column)]
        if words and min(words) < 0.7 * max(words) and not any(same_columns(spots_in(columns), spots_in(self.bands[other])) for other in table if other != band):
            return None
        for column in columns:
            heights, own_size = heights_of(column), max(item["size"] for item in column)
            steps = [b - a for a, b in pairwise(heights)]
            if len(heights) > 12 or max(steps, default=0) > 1.8 * size or min(steps, default=size) < 0.65 * own_size:
                return None
            # Something else is laid out in a cell whose lines have gaps in them.
            if len(heights) > 1 and any(abs(a["base"] - b["base"]) < 0.3 * size and b["left"] - a["right"] > 1.1 * size for a, b in pairwise(column)):
                return None
        if any(len(heights_of(column)) > 1 for column in own):
            if not self.is_line(own, band, table, size):
                return None
        elif max(item["base"] for column in own for item in column) - min(item["base"] for column in own for item in column) > 0.6 * size:
            return None
        if any(is_number(column) and len(column) > 1 for column in taller):
            return None
        spots = spots_in(columns)
        cells = [self.text_of(column, spots) for column in columns]
        heights = [heights_of(column) for column in own]
        single = [found[0] for found in heights if len(found) == 1]
        return rows[min(lines)] | {
            "cells": cells, "spots": spots, "left": spots[0][0], "right": max(right for _, right in spots), "base": single[0] if single else (band[0] + band[1]) / 2,
            "top": min(found[0] for found in heights), "bottom": max(found[-1] for found in heights)
        }

    def is_line(self, columns, band, table, size):
        """Whether what stands between two rules in several lines is one line of a table all the same."""
        lines = [heights_of(column) for column in columns]
        several = [(column, found) for column, found in zip(columns, lines) if len(found) > 1]
        single = [found[0] for found in lines if len(found) == 1]
        if len(several) > 1 and any(is_number(column) for column, _ in several):
            return False
        for column, _ in several:
            if sum("=" in item["text"] for item in column) > 1 or not is_number(column) and not any(WORD.search(item["text"]) for item in column):
                return False
        if band in self.lower and len(columns) == 1:
            return True
        others = [other for other in table if other != band]
        if band not in self.lower and not any(same_columns(spots_in(columns), spots_in(self.bands[other])) for other in others):
            return False
        first = several[0][1]
        alike = all(len(found) == len(first) and all(abs(a - b) < 0.2 * size for a, b in zip(found, first)) for _, found in several)
        if not alike or any(all(abs(y - other) > 0.2 * size for other in first) for y in single):
            return True
        # The only cell with several lines has the others in its middle.
        if len(several) == 1 and len(first) > 2 and single and all(abs(y - (first[0] + first[-1]) / 2) < 0.35 * size for y in single):
            return True
        return self.goes_on([column for column, _ in several], spots_in(columns)) or sum(map(self.is_single, others)) >= (2 if len(first) == 2 else 3)

    def goes_on(self, columns, spots):
        """Whether the lines of cells end where the next word has no room."""
        ends = []
        for piece in map(piece_of, columns):
            width = width_of(piece, self.upright, spots)
            for room, row in zip(rooms_in(piece, width) if width else [inf] * (len(piece) - 1), piece[1:]):
                ends.append(room < 0)
                if room > 0 and not row["cells"][0][0].islower() and row["cells"][0][0] != "(":
                    return False
        return any(ends)

    def is_single(self, band):
        """Whether what stands between two rules is a single line of a table."""
        columns = self.bands[band]
        bases = [item["base"] for column in columns for item in column]
        return len(columns) > 1 and max(bases) - min(bases) < 0.3 * columns[0][0]["size"]

    def text_of(self, column, spots):
        piece = piece_of(column)
        return text_of(piece, width_of(piece, self.upright, spots))


def piece_of(column):
    """The lines of a cell, each as one line even if it is stored in parts."""
    piece = []
    for item in column:
        if piece and abs(item["base"] - piece[-1]["base"]) < 0.3 * item["size"]:
            last = piece[-1]
            piece[-1] = last | {"cells": [last["cells"][0] + " " + item["text"]], "left": min(last["left"], item["left"]), "right": max(last["right"], item["right"])}
        else:
            piece.append(item | {"cells": [item["text"]]})
    return piece


def spots_in(columns):
    """From where to where the cells between two rules go."""
    return [(min(item["left"] for item in column), max(item["right"] for item in column)) for column in columns]


class Cells:
    """Puts the lines of a cell together, as far as the file holds a table cell by cell: `rows` are the lines of a page in the order of the file, and
    `rules` the lines drawn on it."""

    def __init__(self, rows, rules, gutter):
        self.level, self.upright = rules
        self.gutter = gutter
        self.heights = [rule[0] for rule in self.level]
        self.bases = sorted((row["base"], row["left"], row["right"]) for row in rows if row["level"])
        self.merged, groups = {}, self.groups_of(self.pieces_of(rows))
        for run in tables_among(groups):
            alone = [self.is_alone(group) for group in run]
            for group, ruled in zip(run, alone):
                if self.is_line(group, kind_of(group), len(run) - 1, ruled, sum(alone) - ruled):
                    self.merge(group)
        self.rows = [self.merged.get(id(row), row) for row in rows if self.merged.get(id(row), row) is not None]

    def between(self, top, bottom, left, right):
        """The level rules between two heights that go from one place to the other."""
        found = self.level[bisect(self.heights, top):bisect(self.heights, bottom)]
        return [rule for rule in found if rule[1] < left + 1 and rule[2] > right - 1]

    def parted(self, above, below):
        """Whether a rule runs between two lines. One that is only as long as the words above it underlines them."""
        left, right = min(above["left"], below["left"]), max(above["right"], below["right"])
        return any(above["left"] - start + end - above["right"] > 2 for _, start, end in self.between(above["base"], below["base"] - 0.5 * below["size"], left, right))

    def pieces_of(self, rows):
        """Lines that can be one cell: each right below the one before, as close as the lines of a paragraph."""
        pieces = []
        for row in rows:
            last, size = pieces[-1][-1] if pieces else None, row["size"]
            step = row["base"] - last["base"] if last else 0
            close = 0.8 * size < step < 1.7 * size and row["level"] and last["level"] and len(row["cells"]) == len(last["cells"]) == 1 and abs(size - last["size"]) < 0.1 * size
            if close and len(pieces[-1]) > 1:
                close = abs(step - (last["base"] - pieces[-1][-2]["base"])) < 0.15 * step
            if close and "code" not in row and not self.parted(last, row):
                left, right, *_ = box(pieces[-1])
                if shared((row["left"], row["right"]), (left, right)) > 0.5 * min(row["right"] - row["left"], last["right"] - last["left"]):
                    pieces[-1].append(row)
                    continue
            pieces.append([row])
        return pieces

    def groups_of(self, pieces):
        """Pieces that follow each other in the file and stand side by side."""
        groups = []
        for piece in pieces:
            left, right, top, bottom = box(piece)
            if groups and piece[0]["level"] and groups[-1][0][0]["level"]:
                boxes = [box(other) for other in groups[-1]]
                same_side = not self.gutter or (left < self.gutter) == (boxes[0][0] < self.gutter)
                low, high = min(other[2] for other in boxes), max(other[3] for other in boxes)
                # They go in one direction only.
                on = len(boxes) < 2 or (boxes[1][0] > boxes[0][0]) == (left > boxes[-1][0])
                if on and same_side and all(shared((left, right), other[:2]) < 0 for other in boxes) and min(bottom, high) - max(top, low) > -0.1 * piece[0]["size"]:
                    groups[-1].append(piece)
                    continue
            groups.append([piece])
        return groups

    def is_alone(self, group):
        """Whether a line of a table has the place between two rules for itself."""
        boxes = [box(piece) for piece in group]
        left, right, top, bottom = min(b[0] for b in boxes), max(b[1] for b in boxes), min(b[2] for b in boxes), max(b[3] for b in boxes)
        size = group[0][0]["size"]
        above, below = self.between(top - 8 * size, top - 0.5 * size, left, right), self.between(bottom, bottom + 8 * size, left, right)
        if not above or not below:
            return False
        inside = self.bases[bisect(self.bases, (above[-1][0],)):bisect(self.bases, (below[0][0],))]
        return sum(shared((left, right), row[1:]) > 0 for row in inside) == sum(map(len, group))

    def is_line(self, group, kind, others, ruled, ruled_others):
        """Whether pieces side by side are the cells of one line of a table, with `others` in the same columns. Columns of plain text can stand
        side by side as well, and some programs store a whole table column by column."""
        if kind == "same":
            return (others > 1 or ruled) and len(group[0]) == 2 or ruled and ruled_others > 1
        if kind == "middle":
            return others > 0 or ruled or len(spots_of(group)) > 2
        return bool(kind) and (others > 1 or ruled)

    def merge(self, group):
        """Makes the cells of a line of a table one line."""
        cells = [cell for piece in group for cell in (
            zip(piece[0]["spots"], piece[0]["cells"]) if len(piece) == 1 and len(piece[0]["spots"]) == len(piece[0]["cells"]) > 1
            else [(box(piece)[:2], text_of(piece, width_of(piece, self.upright, spots_of(group))) if len(piece) > 1 else " ".join(piece[0]["cells"]))]
        )]
        cells.sort(key=lambda cell: cell[0])
        boxes, lines = [box(piece) for piece in group], [row for piece in group for row in piece]
        top, bottom = min(b[2] for b in boxes), max(b[3] for b in boxes)
        # Those with a single line are what others stand beside.
        single = [piece[0]["base"] for piece in group if len(piece) == 1]
        self.merged |= {id(row): None for row in lines} | {id(lines[0]): lines[0] | {
            "cells": [cell for _, cell in cells], "spots": [spot for spot, _ in cells], "left": cells[0][0][0], "right": max(spot[1] for spot, _ in cells),
            "base": single[0] if single else (top + bottom) / 2, "top": top, "bottom": bottom
        }}


def put_together(rows, rules, from_right):
    """The lines of a page with the cells of its tables whole, as far as rules and the order of the file tell them."""
    gutter = gutter_of(rows, from_right)
    return Cells(Grid(rows, rules, gutter).rows, rules, gutter).rows
