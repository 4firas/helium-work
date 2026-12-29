"""Looks after numbers that stand alone in a picture, such as those along the edges of a chart. Sight overlooks many with a single digit: their ink is
left over once all that was read is taken away, and several copies side by side are read well. It also takes minuses and the marks of a scale for one
another, but only a minus stands by itself."""
import re
from collections import Counter
from heapq import nsmallest
from statistics import median

NUMBER = re.compile(r"[^\w%()]*\d+(?:[.,\u066b\u066c]\d+)*[^\w()]*")
# What a digit is often taken for, and what an Arabic one is.
LIKE_DIGITS = str.maketrans("OoIl|", "00111")
LIKE_ARABIC = str.maketrans(
    "\u0627Il|10Oo.\u2022\u06477VvYyA\u0410\u041b\u0414\u043b9", "\u0661" * 5 + "\u0665" * 6 + "\u0666" + "\u0667" * 4 + "\u0668" * 5 + "\u0669"
)
VAGUE = re.compile(r"[^\w%()]*[^\w%()]|[OoIlS\u0627]")
VAGUE_ARABIC = re.compile(r"[^\w%()]*[^\w%()]|(?=.*[OoIlVv|\u0627])[OoIlVv|\u0627\u0661-\u0669]{1,4}")
ROMAN = re.compile("(?!I$|V$|X$)[IVX]+")
WITH_POINT = re.compile("([\u0660-\u0669]{1,3})[.,]([\u0660-\u0669]{1,2})")
# A number that is all of a line, with what may be marks beside it, and with letters or other signs in it where digits and a point belong.
MARKS = r"[\s.,:|~_\u00b7\u2022\u2010-\u2015\u2212-]*"
LABEL = re.compile(rf"({MARKS})([0-9][0-9Oo]*(?:[.,:\u00b7-][0-9Oo]+)*|[Oo](?:[.,][0-9]+)+)( ?%)?{MARKS}")
SIZE = 40
# How wide the signs in a number are at least and at most, in heights of a digit.
WIDTHS = {"1": (0.12, 0.65), "\u0661": (0.12, 0.65), "0": (0.35, 0.78), ".": (0.08, 0.35), ",": (0.08, 0.35), "%": (0.6, 1.2)}


def blots(ink, longest):
    """The connected pieces of ink in a picture of zeros and ones, each as its left, top, right and bottom edge. What runs on for longer than so many
    pixels is a line of a drawing."""
    (width, height), pixels = ink.size, ink.tobytes()
    parents, boxes, above = [], [], []

    def root(n):
        while parents[n] != n:
            parents[n] = n = parents[parents[n]]
        return n

    for y in range(height):
        here, first = [], 0
        for run in re.finditer(b"\x01+", pixels[y * width:(y + 1) * width]):
            start, end = run.span()
            if end - start > longest:
                continue
            while first < len(above) and above[first][1] < start:
                first += 1
            own, at = None, first
            while at < len(above) and above[at][0] <= end:
                other = root(above[at][2])
                if own is None:
                    own = other
                elif other != own:
                    parents[other] = own
                    boxes[own] = outline([boxes[own], boxes[other]])
                at += 1
            if own is None:
                own = len(parents)
                parents.append(own)
                boxes.append([start, y, end, y + 1])
            boxes[own] = outline([boxes[own], [start, y, end, y + 1]])
            here.append((start, end, own))
        above = here
    return [boxes[n] for n in range(len(parents)) if parents[n] == n]


def outline(boxes):
    lefts, tops, rights, bottoms = zip(*boxes)
    return [min(lefts), min(tops), max(rights), max(bottoms)]


def is_minus(piece, top, bottom):
    """Whether a piece of ink looks like a minus before digits that reach from `top` to `bottom`."""
    high, middle = bottom - top, (piece[1] + piece[3]) / 2
    return piece[3] - piece[1] < 0.35 * high and 0.2 * high < piece[2] - piece[0] < 0.9 * high and 0.3 < (middle - top) / high < 0.8


def whole(pieces, high):
    """Pieces of ink with the two halves of a letter put together again if a line that ran through it was left out."""
    done = []
    for piece in sorted(pieces, key=lambda piece: piece[1]):
        for other in done:
            shared = min(piece[2], other[2]) - max(piece[0], other[0])
            if 0 <= piece[1] - other[3] < 0.25 * high and shared > 0.6 * min(piece[2] - piece[0], other[2] - other[0]) and piece[3] - other[1] < 1.2 * high:
                other[:] = outline([other, piece])
                break
        else:
            done.append(piece[:])
    return done


def words_of(pieces, high):
    """What pieces of ink fill that stand beside each other as in one word, if they are as high as digits are here, without the marks beside them."""
    words = []
    for piece in sorted(whole((piece for piece in pieces if piece[3] - piece[1] <= 1.4 * high), high)):
        for word in reversed(words):
            if piece[0] - max(other[2] for other in word) < 0.5 * high and any(min(piece[3], other[3]) > max(piece[1], other[1]) for other in word[-2:]):
                word.append(piece)
                break
        else:
            words.append([piece])
    found = []
    for word in words:
        # A percent sign ends with a smaller piece.
        tall = [n for n, piece in enumerate(word) if piece[3] - piece[1] > 0.35 * high]
        if any(piece[3] - piece[1] > 0.6 * high for piece in word):
            box = outline(word[tall[0]:tall[-1] + 1])
            if 0.75 * high <= box[3] - box[1] <= 1.4 * high and 0.15 * high <= box[2] - box[0] <= 4 * high:
                found.append(box)
    return found


def is_arabic(line):
    """Whether a line has Arabic digits rather than others."""
    digits = re.findall(r"\d", line[0])
    return sum(digit >= "\u0660" for digit in digits) > 0.5 * len(digits)


class Ink:
    """A picture as ink on one ground, with the height of the digits in it that were read. Marks can be so thin that they are only a shade in it."""

    def __init__(self, picture, lines):
        grey, (self.width, self.height) = picture.convert("L"), picture.size
        shades = grey.histogram()
        ground = max(range(256), key=lambda shade: sum(shades[max(0, shade - 2):shade + 3]))
        self.ink, self.shade = (grey.point([abs(shade - ground) > least * max(ground, 255 - ground) for shade in range(256)]) for least in (0.3, 0.15))
        numbers = [(left, line[2], right, line[4]) for line in lines if not line[8] for word, left, right in line[5] if NUMBER.fullmatch(word)]
        self.heights, self.places = [], numbers
        for place in numbers[:50]:
            part = self.ink.crop(self.pixels(*place))
            self.heights += [piece[3] - piece[1] for piece in blots(part, 2 * part.height) if piece[3] - piece[1] > 0.4 * part.height]
        self.high = median(self.heights) if len(self.heights) > 3 else 0
        # A number of several digits that was surely read right, for others to stand beside.
        self.examples = [None, None]
        for line in lines:
            for word, *edges in line[5] if line[6] == 1 and not line[8] else ():
                kind = is_arabic([word])
                if re.fullmatch(r"\d{2,4}", word) and not (self.examples[kind] and len(self.examples[kind][0]) >= len(word)):
                    self.examples[kind] = word, self.box_of(edges[0], line[2], edges[1], line[4])
        self.examples = [example and example[1] for example in self.examples]

    def box_of(self, *place):
        """What the ink in a part of the picture fills, in pixels, if there is any."""
        left, top, right, bottom = self.pixels(*place)
        box = self.ink.crop((left, top, right, bottom)).getbbox()
        return box and [box[0] + left, box[1] + top, box[2] + left, box[3] + top]

    def pixels(self, left, top, right, bottom):
        return int(left * self.width), int(top * self.height), int(right * self.width) + 1, int(bottom * self.height) + 1

    def left_over(self, lines):
        """Words that none of the lines cover."""
        rest = self.ink.copy()
        for line in lines:
            left, top, right, bottom = self.pixels(*line[1:5])
            rest.paste(0, (max(0, left - 1), max(0, top - 1), right + 1, bottom + 1))
        return words_of(blots(rest, 3 * self.high), self.high)

    def with_edges(self, spot):
        """A spot with the parts of its letters that are only a shade."""
        left, top, right, bottom = spot
        more = round(0.5 * self.high)
        start, high = max(0, left - more), max(0, top - more)
        pieces = blots(self.shade.crop((start, high, right + more, bottom + more)), 3 * self.high)
        placed = [[a + start, b + high, c + start, d + high] for a, b, c, d in pieces]
        whole = outline([spot] + [piece for piece in placed if min(piece[2], right) > max(piece[0], left) and min(piece[3], bottom) > max(piece[1], top)])
        return whole if whole[3] - whole[1] <= bottom - top + 0.3 * self.high and whole[2] - whole[0] <= right - left + 0.6 * self.high else spot

    def stands_free(self, spot):
        """Whether nothing but straight lines and bars is close beside a spot. A curve that runs through a number hides some of its digits."""
        left, top, right, bottom = spot
        for start in (left - 0.45 * self.high, right + 0.05 * self.high):
            part = self.ink.crop((round(start), top, round(start + 0.4 * self.high), bottom)).point([0] + [255] * 255)
            if any(0.2 * 255 < share < 0.9 * 255 for share in part.resize((part.width, 1), 4).tobytes()):
                return False
        return True

    def seven_or_eight(self, spot):
        """Which of the two Arabic digits it is that are one another turned round: the seven is wide at the top."""
        left, top, right, bottom = spot
        ends = (self.ink.crop((left, start, right, start + max(1, (bottom - top) // 4))).getbbox() for start in (top, bottom - max(1, (bottom - top) // 4)))
        above, below = (box[2] - box[0] if box else 0 for box in ends)
        return "\u0667" if above > below else "\u0668"

    def wider(self, spot):
        """A spot with what is close beside it."""
        left, top, right, bottom = spot
        return [max(0, round(left - 0.45 * self.high)), top, min(self.width, round(right + 0.45 * self.high)), bottom]

    def is_like_others(self, line):
        """Whether a line that was found later can be a number: it is as high as others and as wide as such a number is. A minus can hang on to one that
        is in line with others."""
        text, left, top, right, bottom, _, sure, *_ = line
        high, wide = (bottom - top) * self.height, (right - left) * self.width
        least, most = map(sum, zip(*(WIDTHS.get(sign, (0.35, 0.85)) for sign in text.lstrip("-"))))
        if sum(abs(high - other) <= max(1, 0.07 * high) for other in self.heights) < 2 or wide < least * high:
            return False
        beside = 0.4 * high / self.width
        above = sum(min(abs(a - left), abs(c - right), abs(a + c - left - right) / 2) < beside for a, _, c, _ in self.places)
        level = sum(abs(b + d - top - bottom) < 0.6 * (bottom - top) for _, b, _, d in self.places)
        in_line = max(above, level) > 2
        return (in_line or sure > 0.5) and wide < (most + 0.25 * (len(text) - 1) + 0.6 * in_line) * high

    def beside(self, spot, lines, near=0.4):
        """The line that a spot is a part of, if there is one: it stands closer to it than another word would, in heights of a digit."""
        left, right = spot[0] / self.width - near * self.high / self.width, spot[2] / self.width + near * self.high / self.width
        top, bottom = spot[1] / self.height, spot[3] / self.height
        return next((line for line in lines if min(bottom, line[4]) - max(top, line[2]) > 0.6 * (bottom - top) and line[1] < right and left < line[3]), None)

    def distance(self, spot, line):
        """How far a line is away from a spot, counting less what stands beside it or above it."""
        across, down = (abs(sum(ends)) / 2 for ends in ((spot[0], spot[2], (line[1] + line[3]) * -self.width), (spot[1], spot[3], (line[2] + line[4]) * -self.height)))
        return min(across, down) * 3 + max(across, down)

    def numbers_at(self, spots, arabic, picture, look):
        """The number at each spot, if there is one, with how sure one can be of it."""
        whole = [*map(self.with_edges, spots)]
        crowded = [n for n, spot in enumerate(whole) if not self.stands_free(spot)]
        numbers = read_spots(picture, self.high, whole + [self.wider(whole[n]) for n in crowded], arabic, self.examples[arabic], look)
        found = dict(enumerate(numbers[:len(spots)]))
        # Only with what is beside it one sees whether that is all of a number. The sides of a box around it look like ones.
        for n, (more, _) in zip(crowded, numbers[len(spots):]):
            if re.sub(r"\D", "", more).strip("1") != re.sub(r"\D", "", found[n][0]).strip("1"):
                found[n] = "", 0
        return [(self.seven_or_eight(spot) if number in ("\u0667", "\u0668") else number, sure) for spot, (number, sure) in zip(spots, found.values())]

    def line_at(self, spot, number, sure):
        left, top, right, bottom = spot[0] / self.width, spot[1] / self.height, spot[2] / self.width, spot[3] / self.height
        return [number, left, top, right, bottom, [[number, left, right]], sure, 0, 0]

    def completed(self, lines, spots, picture, look):
        """Lines with a number, reread with the digits beside it that seem to be a part of it."""
        whole = {}
        for spot in spots:
            line = self.beside(spot, lines, 0.25)
            if line and spot[2] - spot[0] > 0.3 * self.high and re.fullmatch(r"[\d.,-]{1,8}", line[0]) and not line[8]:
                number = lines.index(line)
                box = whole.get(number) or self.box_of(*line[1:5])
                whole[number] = outline([box, spot]) if box else spot
        kinds, lines = {n: is_arabic(lines[n]) for n in whole}, [*lines]
        for kind in set(kinds.values()):
            some = [n for n in whole if kinds[n] == kind]
            for n, (number, sure) in zip(some, self.numbers_at([whole[n] for n in some], kind, picture, look)):
                if sure == 1 and len(re.findall(r"\d", number)) >= len(re.findall(r"\d", lines[n][0])):
                    lines[n] = self.line_at(whole[n], number, sure)
        return lines

    def without_point(self, line):
        """A line with an Arabic number, without the point in it if there is none, as the foot of an eight can look like one."""
        text, *place, _, sure, tilt, turn = line
        sizes = [piece[3] - piece[1] for piece in blots(self.ink.crop(self.pixels(*place)), 3 * self.high) if piece[3] - piece[1] > 0.1 * self.high]
        zeros, digits = text.count("\u0660"), "".join(WITH_POINT.fullmatch(text).groups())
        if sum(size > 0.55 * self.high for size in sizes) != len(digits) - zeros or len(sizes) > len(digits):
            return line
        return [digits, *place, [[digits, place[0], place[2]]], sure, tilt, turn]

    def mended(self, line):
        """A line that is only a number with the marks beside it and the signs in it as the ink shows them."""
        text, left, top, right, bottom, words, *rest = line
        if not rest[2] and WITH_POINT.fullmatch(text):
            return self.without_point(line)
        label = LABEL.fullmatch(text)
        if not label or rest[2]:
            return line
        before, number, percent = label.groups(default="")
        place = self.pixels(left - 1.5 * self.high / self.width, top, right, bottom)
        for ink in (self.ink, self.shade):
            pieces = sorted(blots(ink.crop(place), 3 * self.high))
            digits = [piece for piece in pieces if 0.75 * self.high <= piece[3] - piece[1] <= 1.4 * self.high]
            if not digits:
                continue
            points = [piece for piece in pieces if digits[0][2] <= piece[0] and piece[2] <= digits[-1][0] and piece[1] > digits[0][3] - 0.35 * self.high]
            if len(points) == 1:
                number = re.sub("[:\u00b7-]", ".", number)
            if re.fullmatch(r"[\s,:|~_]*", before) or (re.fullmatch(r"[\s.,]*", before) and re.search("[.,]", number)):
                before = ""
            # What reaches the edge there is a longer line.
            marks = [piece for piece in pieces if piece[2] <= digits[0][0] and piece[0] > 0 and is_minus(piece, digits[0][1], digits[0][3])]
            if len(marks) == 1 and digits[0][0] - marks[0][2] < 0.35 * self.high:
                before, left = "-", min(left, (place[0] + marks[0][0]) / self.width)
                break
        number = before + re.sub("[Oo]", "0", number) + percent
        return [number, left, top, right, bottom, [[number, left, right]], *rest] if number != text else line


def sheet_of(picture, high, spots, copies, example, paper):
    """A picture with a row for each spot, on which there are several copies of it, how far down the middle of each row is, and where the copies begin.
    Lone signs side by side can look like a pattern, or as if they stood on their heads, but not beside an `example` of a number."""
    from PIL import Image

    def part_of(spot):
        left, top, right, bottom = spot
        part = picture.crop((left - 2, top - 2, right + 2, bottom + 2))
        return part.resize((max(1, round(part.width * SIZE / high)), max(1, round(part.height * SIZE / high))), 1)

    parts, first = [*map(part_of, spots)], part_of(example) if example else None
    start = SIZE + (first.width + round(0.8 * SIZE) if example else 0)
    steps = [part.width + round((0.15 if part.width < 1.3 * SIZE else 0.7) * SIZE) for part in parts]
    size = max(SIZE * 10, start + SIZE + copies * max(steps)), round(SIZE * (2.2 * len(parts) + 1))
    sheet, rows = Image.new("RGB", size, paper), []
    for n, (part, step) in enumerate(zip(parts, steps)):
        top = round(SIZE * (2.2 * n + 0.6))
        if example:
            sheet.paste(first, (SIZE, top))
        for copy in range(copies):
            sheet.paste(part, (start + copy * step, top))
        rows.append((top + part.height / 2) / size[1])
    return sheet, rows, (start - 0.4 * SIZE) / size[0]


def is_vague(line, arabic):
    """Whether sight may have taken a lone number for something else, or a few that stand far apart for a line of signs."""
    words = [word for word, *_ in line[5]]
    numbers = sum(word.isdigit() for word in words)
    return bool((VAGUE_ARABIC if arabic else VAGUE).fullmatch(line[0])) or (len(words) > 2 and max(map(len, words)) < 3 and 0 < numbers < len(words))


def number_in(text, copies, arabic):
    """The number that a row with several copies of it shows, if it is one."""
    text = text.translate(LIKE_ARABIC if arabic else LIKE_DIGITS)
    words, joined = text.split(), re.sub(r"\s", "", text)
    minus = "-" * (joined.count("-") >= copies - 1)
    digits = joined.replace("-", "")
    if len({*digits}) == 1:
        found = digits[0] * max(1, round(len(digits) / copies))
    elif len(digits) % copies == 0 and digits == digits[:len(digits) // copies] * copies:
        found = digits[:len(digits) // copies]
    else:
        # One of the copies can be read wrong.
        parts = words if len(words) >= copies - 1 else [*digits]
        found, times = Counter(part.lstrip("-") for part in parts).most_common(1)[0] if parts else ("", 0)
        if times < copies - 1 or times <= 0.5 * len(parts):
            return ""
    is_number = NUMBER.fullmatch(found) and found[0].isdigit() and (found[0] >= "\u0660") == arabic
    return minus + found if is_number else ""


def has_many(lines):
    """Whether a picture shows a chart or a table, by how many of the words in it are numbers."""
    words = [word for line in lines for word, *_ in line[5]]
    numbers = sum(bool(NUMBER.fullmatch(word)) for word in words)
    return numbers > 2 and numbers > 0.2 * len(words)


def read_spots(picture, high, spots, arabic, example, look):
    """The number at each spot, if there is one, with how sure one can be of it."""
    few = picture.convert("RGB").resize((max(1, picture.width // 8), max(1, picture.height // 8)), 0)
    paper, found = max(few.getcolors(1 << 24))[1], {}
    # What is overlooked in one arrangement is often seen in another.
    for languages, copies in (("ar-SA", 3), ("ar-SA", 5), ("en-US", 4)) if arabic else (("en-US", 3), ("en-US", 5)):
        left = [n for n in range(len(spots)) if n not in found]
        for some in (left[at:at + 20] for at in range(0, len(left), 20)):
            sheet, rows, start = sheet_of(picture, high, [spots[n] for n in some], copies, example, paper)
            seen = look(sheet, languages)
            for n, middle in zip(some, rows):
                words = sorted(
                    (left, word, line[6]) for line in seen if line[2] < middle < line[4] and not line[8]
                    for word, left, right in line[5] if (left + right) / 2 > start
                )
                number = number_in(" ".join(word for _, word, _ in words), copies, arabic)
                if number:
                    found[n] = number, min(sure for *_, sure in words)
    return [found.get(n, ("", 0)) for n in range(len(spots))]


def with_lone(picture, lines, look):
    """The lines read in a picture with the lone numbers that were missing among them, and with all lone numbers put right. `look` reads a picture in some
    languages."""
    ink = Ink(picture, lines)
    if not ink.high:
        return lines
    numbers = [line for line in lines if re.search(r"\d", line[0])]
    arabic = sum(map(is_arabic, numbers)) > 0.5 * len(numbers)
    # Beside other Roman numerals one of a single letter is no digit.
    vague = [line for line in lines if is_vague(line, arabic) and not any(ROMAN.fullmatch(other[0]) for other in lines)]
    clear, found = [line for line in lines if line not in vague], []
    # What is cut by the edge of the picture is no whole number.
    spots = [spot for spot in ink.left_over(clear) if spot[0] > 1 and spot[2] < ink.width - 1]
    alone = [spot for spot in spots if not ink.beside(spot, clear)]
    kinds = [is_arabic(["".join(line[0] for line in nsmallest(3, numbers, key=lambda line: ink.distance(spot, line)))]) for spot in alone]
    for kind in set(kinds):
        some = [spot for spot, its_kind in zip(alone, kinds) if its_kind == kind]
        found += [ink.line_at(spot, *number) for spot, number in zip(some, ink.numbers_at(some, kind, picture, look)) if number[0]]
    found = [*filter(ink.is_like_others, found)]
    within = [[other for other in found if line[1] < (other[1] + other[3]) / 2 < line[3] and line[2] < (other[2] + other[4]) / 2 < line[4]] for line in vague]
    found = [other for other in found if not any(other in others and len(others) < len(line[5]) for line, others in zip(vague, within))]
    vague = [line for line, others in zip(vague, within) if len(others) < len(line[5])]
    clear = ink.completed(clear, [spot for spot in spots if spot not in alone], picture, look)
    return [*map(ink.mended, clear + vague + found)]
