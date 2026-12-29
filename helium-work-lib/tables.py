"""Cells and columns of a PDF's tables. The file itself only says where each letter stands."""
import re
from bisect import bisect
from itertools import pairwise

from signs import RIAL

CURRENCY = "$\u00a3\u20ac\u00a5" + RIAL
# What the cells of a table have in them besides words: numbers, dashes, ticks and codes.
VALUE = re.compile(rf"(?=.*[\w\u2013\u2014\u2212\u2713\u2714\u2717\u2718-])(?:[\s\d{CURRENCY}%\u066a()+.,\u060c\u066b\u066c:/*'\u2019\u2013\u2014\u2212\u2713\u2714\u2717\u2718-]+|\W*\w{{1,3}}\W*|(?=\S*\d)\S{{1,14}})")

# A number with its thousands set apart or a point in it, or a year.
WHOLE = rf"[(\[{CURRENCY}+\u2212\u2013-]*(?:\d{{1,3}}(?:[,\u060c\u066c]\d{{3}})+(?:[.\u066b]\d+)?|\d+[.\u066b]\d+|(?<!\d)(?:19|20)\d\d)(?![\d.,])[%\u066a]?[)\]]?"
SEVERAL = re.compile(rf"{WHOLE}(?: {WHOLE})+")


def apart(before, after, space, gap):
    """Whether two texts stand in different cells: by the space left between them after any blanks, and for numbers, whose columns can stand
    close together, by the whole gap. Both in letter heights."""
    if (before.strip() and before.strip() in CURRENCY) or after.strip() == ".":
        return False
    return space > 1.1 or bool(gap > 0.7 and re.search(r"[\d%)]\s*$", before) and re.match(rf"[\d{CURRENCY}(-]", after))


def part_numbers(row):
    """Gives each number a cell of its own where several whole ones share one. The columns of a table can stand closer than words do."""
    cells, spots = [], []
    for cell, spot in zip(row["cells"], row["spots"]):
        numbers = re.findall(WHOLE, cell) if SEVERAL.fullmatch(cell) else []
        # Two of which only one has a dash can be a range: "-199,999.9 150,000".
        if len(numbers) == 2 and ("-" in numbers[0]) != ("-" in numbers[1]):
            numbers = []
        drawn = widest_apart(row, spot, len(numbers)) if numbers else []
        typed, found = ([[int(sign) for sign in number if sign.isdecimal()] for number in some] for some in (numbers, [text for _, text in drawn]))
        # Among Arabic they can be listed from the right already.
        if numbers and found in (typed, typed[::-1]):
            cells += numbers if found == typed else numbers[::-1]
            spots += [place for place, _ in drawn]
        else:
            cells.append(cell)
            spots.append(spot)
    row.update(cells=cells, spots=spots)


def widest_apart(row, spot, count):
    """What stands in this part of a line, parted into so many pieces where the gaps are widest: from where to where each goes, and its text."""
    chars = (char for piece in row["pieces"] for span in piece["spans"] for char in span["chars"] if char["c"].strip())
    letters = sorted((char["bbox"][0], char["bbox"][2], char["c"]) for char in chars if spot[0] - 0.1 < (char["bbox"][0] + char["bbox"][2]) / 2 < spot[1] + 0.1)
    gaps = sorted(range(1, len(letters)), key=lambda n: letters[n][0] - letters[n - 1][1])[1 - count:]
    pieces = [letters[a:b] for a, b in pairwise([0, *sorted(gaps), len(letters)])] if letters else []
    return [((piece[0][0], piece[-1][1]), "".join(text for *_, text in piece)) for piece in pieces]


def ruled(end, start, cuts):
    """Whether a line is drawn between two words, one ending and the next starting there."""
    return start - end > 1 and any(end - 0.5 < cut < start + 0.5 for cut in cuts)


def shared(a, b):
    """How much of a line two stretches have in common, or as a negative number how far they are apart."""
    return min(a[1], b[1]) - max(a[0], b[0])


def is_value(text):
    return bool(VALUE.fullmatch(text))


def chains_of(rows):
    """The lines of a page as pieces of columns, each going down in one place, in the order of the file."""
    chains, reach = [], (0, 0)
    for row in rows:
        last, size = chains[-1][-1] if chains else None, row["size"]
        below = last and row["level"] and last["level"] and row["base"] > last["base"] + 0.5 * size and shared(reach, (row["left"], row["right"])) > -size
        # A line across the whole table goes on below its last column, and something far below it is the rest of another one.
        if below and row["right"] - row["left"] < 2 * (reach[1] - reach[0]) + 8 * size and row["base"] - last["base"] < 5 * size:
            chains[-1].append(row)
            reach = min(reach[0], row["left"]), max(reach[1], row["right"])
        else:
            chains.append([row])
            reach = row["left"], row["right"]
    return chains


def gutter_of(rows, from_right):
    """The middle of a sheet with two pages or columns of text side by side, and nothing for others."""
    cells = [(*spot, cell, row["base"]) for row in rows if row["level"] for spot, cell in zip(row["spots"] or [(row["left"], row["right"])], row["cells"])]
    left, right = min((cell[0] for cell in cells), default=0), max((cell[1] for cell in cells), default=0)
    middle, width, side = (left + right) / 2, right - left, 1 if from_right else 0
    halves = [cell for cell in cells if cell[1] <= middle], [cell for cell in cells if cell[0] >= middle]
    if sum(map(len, halves)) < 0.98 * len(cells) or not all(halves):
        return None
    # Two pages have two numbers, often with the title of the book beside them.
    ends = min(cell[3] for cell in cells), max(cell[3] for cell in cells)
    first, second = ([(int(number), cell[3]) for cell in half if min(abs(cell[3] - end) for end in ends) < 4 for number in re.findall(r"^\d{1,4}(?!\S)|(?<!\S)\d{1,4}$", cell[2])] for half in halves)
    if any(abs(a - b) == 1 and abs(height - other) < 4 for a, height in first for b, other in second):
        return middle
    # Text starts at the edge of each half, and that of the second one right beyond the middle.
    starts = [(max if from_right else min)(cell[side] for cell in half) for half in halves]
    text = all(sum(abs(cell[side] - start) < 0.003 * width and not is_value(cell[2]) for cell in half) > max(2, 0.1 * len(half)) for half, start in zip(halves, starts))
    return middle if text and abs(starts[0 if from_right else 1] - middle) < 0.1 * width else None


def is_level(row, other, _):
    """Whether two lines stand at the same height."""
    return abs(other["base"] - row["base"]) < 0.15 * row["size"]


def is_within(row, other, chain):
    """Whether two lines stand at the same height, or the first as the only one of its `chain` beside cells of several lines in the other."""
    reach = 0.15 * row["size"]
    top, bottom = other.get("top", other["base"]) - reach, other.get("bottom", other["base"]) + reach
    return is_level(row, other, chain) or top < row["base"] < bottom and sum(top < one["base"] < bottom for one in chain) == 1


def heights_in(row):
    """The heights, in whole points, of a line, which can have cells of several lines in it."""
    return range(round(row.get("top", row["base"])), round(row.get("bottom", row["base"])) + 1)


class Joiner:
    """Puts those lines of a page together that are one line of a table. Some programs store a table column by column, and then its numbers come long
    after what they are about."""

    def __init__(self, rows, from_right=False):
        self.sides, self.chains, self.done, self.heights, self.parts, self.tables = (1, 0) if from_right else (0, 1), chains_of(rows), [], {}, {}, set()
        self.levels = sorted((row for row in rows if row["level"]), key=lambda row: row["base"])
        self.chain_of = {id(row): n for n, chain in enumerate(self.chains) for row in chain}
        self.bases, self.of_file = [row["base"] for row in self.levels], {}
        self.gutter = gutter_of(rows, from_right)
        for row in rows:
            spots = zip(row["spots"], row["cells"]) if len(row["spots"]) == len(row["cells"]) else [((row["left"], row["right"]), "" if all(map(is_value, row["cells"])) else "words")]
            self.parts[id(row)] = [(*spot, self.chain_of[id(row)], not text or is_value(text)) for spot, text in spots]
            self.of_file[id(row)] = [*self.parts[id(row)]]
        rest = [chain for chain in self.chains if not self.join(chain)]
        # What came before the numbers beside it gets another chance.
        for chain in rest:
            alone = [row for row in chain if {part[2] for part in self.parts[id(row)]} == {self.chain_of[id(row)]}]
            if alone:
                self.join(alone, again=True)

    def join(self, chain, again=False):
        """Adds a piece of a column to the lines it belongs to, or takes its lines in as they are."""
        def in_table(other):
            return other not in chain and any(part[2] in self.tables for part in self.parts[id(other)])

        for sides in (self.sides, self.sides[1:]):
            found = self.beside(chain, sides, in_table if again else None, is_within)
            # Only a piece that stands beside cells of several lines from its first line to its last can belong to them.
            if not all(found):
                found = self.beside(chain, sides, in_table if again else None, is_level)
            if self.belong(chain, found):
                break
        else:
            found = None
        if found and again:
            for row in chain:
                self.remove(row)
        self.tables |= {self.chain_of[id(chain[0])], *(part[2] for other, _ in filter(None, found) for part in self.parts[id(other)])} if found else set()
        last, first = None, next((partner[0] for partner in found or () if partner), None)
        for row, partner in zip(chain, found or [None] * len(chain)) if found or not again else ():
            if partner:
                self.put(row, partner[0])
                last = partner[0]
            else:
                self.add(row, last, first)
                last = row if last else None
        return bool(found)

    def add(self, row, above=None, below=None):
        """Takes in a line. It comes after the one given as `above` and those further up on the page that follow it, or before the one given as
        `below` and those further down that it follows."""
        at = len(self.done)
        if above:
            at = self.place_of(above) + 1
            while at < len(self.done) and above["base"] < self.done[at]["base"] < row["base"]:
                at += 1
        elif below:
            at = self.place_of(below)
            while at and row["base"] < self.done[at - 1]["base"] < below["base"]:
                at -= 1
        self.done.insert(at, row)
        for height in heights_in(row):
            self.heights.setdefault(height, []).append(row)

    def remove(self, row):
        del self.done[self.place_of(row)]
        for height in heights_in(row):
            self.heights[height] = [other for other in self.heights[height] if other is not row]

    def place_of(self, row):
        return next(n for n, other in enumerate(self.done) if other is row)

    def put(self, row, other):
        """Adds the cells of a line to another one at the same height."""
        if len(row["spots"]) == len(row["cells"]) and len(other["spots"]) == len(other["cells"]):
            cells = sorted([*zip(other["spots"], other["cells"]), *zip(row["spots"], row["cells"])], key=lambda cell: cell[0])
            other.update(spots=[spot for spot, _ in cells], cells=[cell for _, cell in cells])
        else:
            other.update(cells=row["cells"] + other["cells"] if row["left"] < other["left"] else other["cells"] + row["cells"], spots=[])
        other.update(left=min(row["left"], other["left"]), right=max(row["right"], other["right"]))
        self.parts[id(other)] += self.parts[id(row)]

    def beside(self, chain, sides, wanted, fits):
        """For each line of a piece of a column the one it `fits` at that height that is nearest on the first of these `sides` where there is any."""
        found = []
        for row in chain:
            near = {id(other): other for base in range(round(row["base"]) - 1, round(row["base"]) + 2) for other in self.heights.get(base, [])} if row["level"] else {}
            gaps = []
            for other in near.values():
                if other["level"] and fits(row, other, chain) and (not wanted or wanted(other)):
                    if self.gutter and (row["left"] < self.gutter) != (other["left"] < self.gutter):
                        continue
                    if all(shared((row["left"], row["right"]), part) <= 1 for part in self.parts[id(other)]):
                        gaps += [(sides.index(side), abs(gap), n, other, part) for n, part in enumerate(self.parts[id(other)])
                                 for side, gap in [(0, row["left"] - part[1]) if part[0] < row["left"] else (1, part[0] - row["right"])] if side in sides]
            found.append(min(gaps, key=lambda gap: gap[:3])[3:] if gaps else None)
        return found

    def belong(self, chain, found):
        """Whether a piece of a column belongs to the lines found beside it."""
        pairs = [(row, partner[1]) for row, partner in zip(chain, found) if partner]
        if not pairs or self.in_the_way(chain, found):
            return False
        chains = {part[2] for _, part in pairs}
        others = [row for n in chains for row in self.chains[n]]
        top, bottom = max(chain[0]["base"], min(row["base"] for row in others)) - 1, min(chain[-1]["base"], max(row["base"] for row in others)) + 1
        few, many = sorted(len({round(row["base"]) for row in rows if top < row["base"] < bottom}) for rows in (chain, others))
        # One or two lines alone could stand beside anything, but not beside a table.
        if len(pairs) >= 0.9 * few and len(pairs) >= min(3, len(chain)) and (chains <= self.tables or all(self.is_backed(row, part) for row, part in pairs)):
            return True
        kinds = [all(map(is_value, row["cells"])) or part[3] for row, part in pairs]
        if len(pairs) < 3 - (len(chain) == 2 and all(kinds)) or len(pairs) < 0.7 * few or len(pairs) < 0.25 * many:
            return False
        # The first lines can be headings.
        kinds = kinds[kinds.index(True):] if any(kinds) else []
        return len(kinds) > 1 and sum(kinds) >= 0.7 * len(kinds)

    def is_backed(self, row, part):
        """Whether a line close by has something in both places too: of the same kinds, or numbers below two headings."""
        size, mine = row["size"], self.of_file[id(row)]
        for other in self.levels[bisect(self.bases, row["base"] - 8 * size):bisect(self.bases, row["base"] + 8 * size)]:
            cells = self.of_file[id(other)]
            if len(cells) < 2 or abs(other["base"] - row["base"]) < 0.5 * size:
                continue
            places = [[n for n, cell in enumerate(cells) if shared(spot, cell) > 0] for spot in (*mine, part)]
            if all(places) and len({place[0] for place in places}) == len(places):
                alike = all(any(cells[n][3] == spot[3] for n in place) for spot, place in zip((*mine, part), places))
                if alike or len(places) > 2 or other["base"] > row["base"] and all(len(place) == 1 and cells[place[0]][3] for place in places):
                    return True
        return False

    def in_the_way(self, chain, found):
        """Whether other lines stand between a piece of a column and what was found beside it, at heights of their own."""
        heights, beside = [row["base"] for row in chain], {partner[1][2] for partner in found if partner}
        top, bottom, size = heights[0] - 1, heights[-1] + 1, chain[0]["size"]
        left, right = min(row["left"] for row in chain), max(row["right"] for row in chain)
        part_of = {part[2] for partner in found if partner for part in self.parts[id(partner[0])]}
        own = [row for n in beside for row in self.chains[n] if top < row["base"] < bottom]
        strips = []
        before, after = [row for row in own if row["right"] <= left + 1], [row for row in own if row["left"] >= right - 1]
        if before:
            strips.append((max(row["right"] for row in before), left))
        if after:
            strips.append((right, min(row["left"] for row in after)))
        between = 0
        for row in self.levels:
            if top < row["base"] < bottom and self.chain_of[id(row)] not in part_of and row not in chain:
                if any(shared((row["left"], row["right"]), strip) > 1 for strip in strips) and all(abs(row["base"] - height) > 0.15 * size for height in heights):
                    between += 1
        return between >= max(2, 0.3 * sum(map(bool, found)))


def columns_of(rows):
    """Where the columns of a table stand: those of its fullest lines, and others that more than one line has something in."""
    most, columns = max(len(row["spots"]) for row in rows), []
    for row in sorted(rows, key=lambda row: -len(row["spots"])):
        for spot in row["spots"] if len(row["spots"]) > 1 else []:
            over = [column for column in columns if shared(spot, column) > 0]
            if len(over) == 1:
                over[0][:] = min(spot[0], over[0][0]), max(spot[1], over[0][1]), over[0][2] + 1
            elif not over:
                columns.append([*spot, 2 if len(row["spots"]) == most else 1])
    columns = sorted(column for column in columns if column[2] > 1)
    # With many more columns than any line has cells it is a form or loose text.
    return columns if len(columns) <= most + 1 else []


def places_in(row, columns):
    """The column of each cell, or nothing if two would share one."""
    places = []
    for spot in row["spots"]:
        common = [shared(spot, column) for column in columns]
        best = max(range(len(columns)), key=common.__getitem__)
        # A heading over several columns goes with the first of them.
        over = [n for n in range(places[-1] + 1 if places else 0, len(columns)) if common[n] > 0]
        places.append(over[0] if over and common[best] < 0.5 * (spot[1] - spot[0]) else best)
    return places if places == sorted(set(places)) else []


def fits(rows, columns):
    """Whether all lines keep to the columns, and none in between runs across the page like a line of plain text."""
    wide = 0.7 * (columns[-1][1] - columns[0][0]) if columns else 0
    return wide and all(places_in(row, columns) if len(row["spots"]) > 1 else row["right"] - row["left"] < wide for row in rows)


def goes_on(above, below, columns):
    """Another table starts at some distance, and mostly with a line that has nothing in the first column."""
    return below["base"] - above["base"] < 2.2 * below["size"] or places_in(below, columns)[0] == 0


def keep_blanks(rows):
    """Adds a table's empty cells to its lines, or a number would seem to belong to the column beside its own. The `spots` of a line say from
    where to where each of its cells goes, in the order in which they are read."""
    tables, between = [], []
    for row in rows:
        if len(row["spots"]) < 2:
            between.append(row)
            continue
        # The headings of a table do not all stand at the same height.
        below = tables and row["base"] > tables[-1]["rows"][-1]["base"] - row["size"]
        if below and not between:
            tables[-1]["rows"].append(row)
        else:
            tables.append({"rows": [row], "between": between if below and len(between) <= 3 else None})
        between = []
    joined = []
    for table in tables:
        # Lines with a single cell, such as a heading for the next few, do not end a table whose columns go on below them.
        whole = joined[-1] + table["between"] + table["rows"] if joined and table["between"] else None
        columns = columns_of(whole) if whole else []
        if fits(whole, columns) and goes_on(joined[-1][-1], table["rows"][0], columns):
            joined[-1] = whole
        else:
            joined.append(table["rows"])
    for table in joined:
        columns = columns_of(table) if len(table) > 1 else []
        for row in table if columns else []:
            places = places_in(row, columns)
            if places and (len(places) > 1 or shared(row["spots"][0], columns[places[0]]) > 0):
                cells = dict(zip(places, row["cells"]))
                row["cells"] = [cells.get(n, "") for n in range(places[-1] + 1)]
