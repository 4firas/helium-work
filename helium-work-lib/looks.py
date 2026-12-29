"""Looks at large pictures in parts. Sight takes in every picture at about the same size, so letters that are small beside the whole stay unseen."""
import re
import subprocess
import tempfile
from collections import Counter
from difflib import SequenceMatcher
from heapq import heapify, heappop, heappush
from io import BytesIO
from itertools import groupby, islice, pairwise, takewhile
from math import ceil
from operator import sub
from pathlib import Path
from statistics import median

from arabic import RIGHT_TO_LEFT, share_of

# Letters lower than this share of a picture's longer side are seen badly, and others beside them not at all. From the second on it makes no difference.
SMALL, CLEAR = 0.012, 0.015
# How finely a picture is looked through for places where nothing stands: the slices in a square one, and the shades in each.
SLICES, SHADES = 700, 48
NUMBER, LATIN = re.compile(r"\W*\d+(?:[.,\u066b\u066c]\d+)*\W*"), re.compile("[A-Za-z]")


def opened(body):
    """A picture in any format, and of a damaged one as much as there is. The Mac itself knows some that are missing here, such as HEIC."""
    from PIL import Image, ImageFile

    ImageFile.LOAD_TRUNCATED_IMAGES = True
    if body[:5] == b"%PDF-":
        import pymupdf

        with pymupdf.open(stream=body, filetype="pdf") as doc:
            scale = 1600 / max(1, *doc[0].rect.br)
            body = doc[0].get_pixmap(matrix=pymupdf.Matrix(scale, scale)).tobytes("png")
    try:
        return Image.open(BytesIO(body))
    except Exception:
        with tempfile.TemporaryDirectory() as folder:
            file, changed = Path(folder, "picture"), Path(folder, "picture.png")
            file.write_bytes(body)
            subprocess.run(["sips", "-s", "format", "png", file, "--out", changed], capture_output=True, timeout=30)
            if not changed.exists():
                raise RuntimeError("the picture is damaged or in an unknown format") from None
            return Image.open(BytesIO(changed.read_bytes()))


def frames(body, most=8):
    """A picture's pages, or a few from a moving one, each the right way up and as often as it takes to see all of it: what is see-through has white
    behind it, and also black if there is something light in it."""
    from PIL import Image, ImageOps

    with opened(body) as image:
        count = getattr(image, "n_frames", 1) if image.format in ("TIFF", "GIF", "PNG", "WEBP", "AVIF") else 1
        numbers = range(min(count, 50)) if image.format == "TIFF" else sorted({round(n * (count - 1) / (most - 1)) for n in range(most)})
        for number in numbers:
            if count > 1:
                image.seek(number)
            frame = ImageOps.exif_transpose(image)
            if not frame.has_transparency_data:
                yield [frame.convert("RGB")]
                continue
            frame = frame.convert("RGBA")
            shades = frame.convert("L").histogram(frame.getchannel("A").point(lambda alpha: 255 if alpha > 100 else 0))
            behind = ["white", "black"] if sum(shades[150:]) > 0.02 * sum(shades) else ["white"]
            yield [Image.alpha_composite(Image.new("RGBA", frame.size, color), frame).convert("RGB") for color in behind]


def usual_turn(lines):
    """By how many degrees to turn a picture clockwise for nearly all of its text to stand upright. Lines are read in any direction, but only upright
    ones can be put in order."""
    letters, count = Counter(), Counter()
    for line in lines:
        letters[line[8]] += len(line[0])
        count[line[8]] += 1
    turn = max(letters, key=letters.get, default=0)
    return turn if letters[turn] > 0.7 * letters.total() and count[turn] > 2 else 0


def turned(place, turn):
    """Where a part of a picture is once that has been turned clockwise."""
    a, b, c, d = place
    return {0: (a, b, c, d), 90: (1 - d, a, 1 - b, c), 180: (1 - c, 1 - d, 1 - a, 1 - b), 270: (b, 1 - c, d, 1 - a)}[turn]


def part_of(frame, place):
    """A part of a picture in the size that sight needs. Small ones it does not enlarge by itself, and large ones only take it longer."""
    width, height = frame.size
    part = frame.crop((round(place[0] * width), round(place[1] * height), round(place[2] * width), round(place[3] * height)))
    longest = max(part.size)
    scale = min(4, max(1600 / longest, 1)) * min(1, 2400 / longest)
    return part.resize((max(1, round(part.width * scale)), max(1, round(part.height * scale))), 1) if scale != 1 else part


def in_whole(line, place):
    """A line seen in a part of a picture, with its edges as shares of the whole."""
    text, a, b, c, d, words, sure, tilt, turn = line
    left, top, right, bottom = place
    width, height = right - left, bottom - top
    words = [[word, left + x * width, left + y * width] for word, x, y in words]
    return [text, left + a * width, top + b * height, left + c * width, top + d * height, words, sure, tilt * height / width, turn]


def outside(place):
    """Where the whole picture is, with its edges as shares of one of its parts."""
    left, top, right, bottom = place
    width, height = right - left, bottom - top
    return -left / width, -top / height, (1 - left) / width, (1 - top) / height


def length_of(place, width, height):
    """The longer side of a part, with its edges as shares of the whole picture, which is `width` by `height` large."""
    return max((place[2] - place[0]) * width, (place[3] - place[1]) * height)


def slices_of(frame):
    """A picture as thin slices across its longer side, each with the shades in it from one end to the other."""
    (width, height), grey = frame.size, frame.convert("L")
    count = round(SLICES * max(width, height) / min(width, height))
    if width > height:
        flat = grey.resize((count, SHADES), 4).tobytes()
        return [flat[n::count] for n in range(count)]
    flat = grey.resize((SHADES, count), 4).tobytes()
    return [flat[n:n + SHADES] for n in range(0, len(flat), SHADES)]


def page_length(place, width, height):
    """How many pixels long to draw a page, `width` by `height` large, for a part of it to have the size that sight needs."""
    return round(min(9600, max(2400, 1600 * max(width, height) / length_of(place, width, height))))


def first_parts(place, slices, upright, most):
    """The parts of a part of a picture to look at first, given how it looks across its longer side, which runs down if it stands `upright`. More than
    so many of them are too small to be worth it."""
    a, b, c, d = place
    parts = pieces_of(slices, upright, most)
    return [(a, b + (d - b) * start, c, b + (d - b) * end) if upright else (a + (c - a) * start, b, a + (c - a) * end, d) for start, end in parts]


def pieces_of(slices, upright, most):
    """From where to where to look. Letters are seen better the larger they are beside the whole, so what is longer than wide is cut into pieces: where
    nothing stands, or if there is no such place so that they overlap, and then all of it is looked at as well. Pieces side by side would cut most
    lines, so without a gap there the whole must do unless it is very wide."""
    ratio = len(slices) / SLICES
    count = min(most, round(ratio / 0.72)) if ratio > 1.2 else 1
    alike = [max(map(abs, map(sub, a, b))) < 3 for a, b in pairwise(slices)]
    gaps, start = [], 0
    for same, run in groupby(alike):
        length = len([*run])
        if same and length > 2:
            gaps.append((length, start + length / 2))
        start += length
    ends, clear = [0], True
    for n in range(1, count):
        _, middle = max((gap for gap in gaps if abs(gap[1] / len(slices) - n / count) < 0.25 / count), default=(0, None))
        if middle is None and not upright and ratio < 1.7:
            return [(0, 1)]
        clear &= middle is not None
        more = 0 if middle is not None else 0.06 / ratio
        at = middle / len(slices) if middle is not None else n / count
        ends += [at + more, at - more]
    pieces = [*zip(ends[::2], [*ends[1::2], 1])]
    return pieces if clear else [(0, 1), *pieces]


def expected(share, usual):
    """The languages for sight to expect where Arabic has such a `share` of the letters, if that is known. By itself it looks at Arabic twice, once to
    find that out. `usual` is what holds for all that this is a part of."""
    if share is None or (usual and share > 0.02):
        return usual
    return "ar-SA,en-US" if share > 0.3 else ""


def languages_in(place, lines, usual=""):
    """The languages for sight to expect in a part of a picture, given the lines that were seen from further away."""
    left, top, right, bottom = place
    return expected(share_of(line[0] for line in lines if left < (line[1] + line[3]) / 2 < right and top < (line[2] + line[4]) / 2 < bottom), usual)


def innermost(level):
    """The looks of a level that lead to closer ones. One at the whole besides its pieces is only for what these cut."""
    def holds(a, b):
        return a != b and a[0] <= b[0] and a[1] <= b[1] and a[2] >= b[2] and a[3] >= b[3]

    return [look for look in level if not any(holds(look[0], other[0]) for other in level)]


def closer(place, lines, width, height, all=False):
    """The pieces of a part of a picture to look at more closely: those with letters in them that are too small to be seen well, or `all` of them. They
    overlap, so that every word is whole in one. A long line that sight is unsure of can also be two small ones that it took for one."""
    left, top, right, bottom = place
    longest = length_of(place, width, height)
    small = sorted((clearness(line, place, width, height), (line[1] + line[3]) / 2, (line[2] + line[4]) / 2, line[6] < 0.4 and len(line[0]) >= 20) for line in lines)
    small = [(clear, x, y) for clear, x, y, doubtful in small if clear < SMALL or doubtful]
    if not small and not all:
        return []
    times = min(4, max(2, ceil(SMALL / small[len(small) // 4][0]))) if small else 2

    def cut(start, end, size):
        count, more = max(1, ceil(times * (end - start) * size / longest - 0.2)), 0.1 * longest / size / times
        step = (end - start) / count
        return [(max(start, start + n * step - more), min(end, start + (n + 1) * step + more)) for n in range(count)]

    places = [(a, b, c, d) for b, d in cut(top, bottom, height) for a, c in cut(left, right, width)]
    return [(a, b, c, d) for a, b, c, d in places if all or any(a <= x <= c and b <= y <= d for _, x, y in small)]


def letter_size(line, width, height):
    """How high the letters of a line are. The box around it is higher if the line is tilted, and wider than high if it runs level."""
    _, left, top, right, bottom, _, _, tilt, _ = line
    across, down, rise = (right - left) * width, (bottom - top) * height, abs(tilt) * (right - left) * height
    return min(across, down) if rise > 0.5 * across else max(down - rise, 0.3 * down)


def clearness(line, place, width, height):
    """How high the letters of a line are for the part of the picture it was seen in, as a share of that part's longer side. Numbers are lower than
    words."""
    return letter_size(line, width, height) * (1 if any(map(str.isalpha, line[0])) else 1.3) / length_of(place, width, height)


def along(piece, other):
    """The part of another line that stands along a piece, or between them if they are apart. Where lines rise or fall more than the rest, its height
    is as if the piece ran level."""
    left, _, right, _ = piece["spot"]
    a, top, c, bottom = other["spot"]
    start, end = max(left, a), min(right, c)
    down = (other["fall"] * (start + end - a - c) - piece["fall"] * (start + end - left - right)) / 2
    return start, top + down, end, bottom + down


def covered(piece, others):
    """How much of a piece others take up."""
    left, top, right, bottom = piece["spot"]
    beside = [along(piece, other) for other in others]
    return sum(max(0, c - a) * max(0, min(bottom, d) - max(top, b)) for a, b, c, d in beside) / max(1e-9, (right - left) * (bottom - top))


def seam(before, after, near, from_right):
    """Which words of two pieces of a line, from left to right, to keep where these overlap. Best is a word that both have. Otherwise one has a word
    whole that is cut in the other, and a word that is cut in both is put together. An Arabic word and a Latin one are hardly the same."""
    spots, middle = [], (after[0][1] + before[-1][2]) / 2
    for i, (word, a, b, _) in enumerate(before):
        for j, (other, c, d, _) in enumerate(after):
            shared = min(b, d) - max(a, c)
            if shared > 0.4 * min(b - a, d - c):
                kind = 0 if word == other else 1 if min(abs(b - d), abs(a - c)) < near else 2
                unlike = any(RIGHT_TO_LEFT.search(one) and LATIN.search(two) for one, two in ((word, other), (other, word)))
                spots.append((unlike, kind, abs((a + b + c + d) / 4 - middle) if kind < 2 else -shared, i, j))
    if not spots:
        return [word for word in before if word[1] + word[2] < 2 * middle], [word for word in after if word[1] + word[2] >= 2 * middle]
    _, kind, _, i, j = min(spots)
    (word, a, b, n), (other, c, d, _) = before[i], after[j]
    # Only the last word on one side and the first on the other can be cut.
    if kind == 1 and i == len(before) - 1 and (j > 0 or abs(a - c) < abs(b - d)):
        return before[:i], after[j:]
    if kind == 2:
        first, last = (other, word) if from_right else (word, other)
        same = SequenceMatcher(None, first, last, autojunk=False).find_longest_match()
        word = first[:same.a] + last[same.b:] if same.size > 1 else max(word, other, key=len)
    return [*before[:i], (word, a, max(b, d), n)], after[j + 1:]


def numbers_at_start(words):
    return [*takewhile(lambda word: re.search(r"\d", word[0]) and not re.search(r"[^\W\d_]", word[0]), words)]


def joined(a, b, near):
    """The two pieces of a line that runs across the border between two parts, put together."""
    pieces = [sorted(((*word, n) for n, word in enumerate(piece["line"][5])), key=lambda word: word[1]) for piece in (a, b)]
    if not all(pieces):
        return None
    texts = [word for words in pieces for word, *_ in words]
    from_right = sum(bool(RIGHT_TO_LEFT.search(text)) for text in texts) > 0.5 * len(texts)
    left_words, right_words = (sorted(words, key=lambda word: word[3]) for words in seam(*pieces, near, from_right))
    if from_right:
        # A telephone number across the border still runs from the left.
        tail, head = numbers_at_start(right_words[::-1])[::-1], numbers_at_start(left_words)
        if len(tail) + len(head) > 2 and all(one[1] < other[1] for run in (tail, head) for one, other in pairwise(run)):
            right_words, left_words = [*right_words[:len(right_words) - len(tail)], *head, *tail], left_words[len(head):]
    words = [[*word[:3]] for word in ([*right_words, *left_words] if from_right else [*left_words, *right_words])]
    (_, left, top, *_, tilt, turn), (_, _, other_top, right, bottom, *_) = a["line"], b["line"]
    box = left, min(top, other_top), right, max(a["line"][4], bottom)
    line = [" ".join(word for word, *_ in words), *box, words, min(a["line"][6], b["line"][6]), tilt, turn]
    spots = [(piece["spot"], piece["fall"] * (left + right - piece["spot"][0] - piece["spot"][2]) / 2) for piece in (a, b)]
    spot = left, min(spot[1] + down for spot, down in spots), right, max(spot[3] + down for spot, down in spots)
    return {**a, "line": line, "spot": spot, "cut": a["cut"] - {"right"} | b["cut"] - {"left"}}


def join(pieces, shape):
    """Lines of one level with those put together that borders between its parts cut. `shape` is how high the picture is for its width."""
    pieces = sorted(pieces, key=lambda piece: piece["spot"][0])
    waiting, whole = [], []
    for piece in pieces:
        left, top, right, bottom = piece["spot"]
        if "left" in piece["cut"]:
            size, level = bottom - top, []
            for other in waiting:
                _, high, _, low = along(piece, other)
                if left < other["spot"][2] < right and abs(top + bottom - high - low) < 0.8 * size and 0.6 < (low - high) / size < 1.6:
                    level.append((abs(top + bottom - high - low), other))
            nearest = min(level, key=lambda pair: pair[0], default=(0, None))[1]
            both = nearest and joined(nearest, piece, 0.4 * size * shape)
            if both:
                waiting.remove(nearest)
                piece = both
        (waiting if "right" in piece["cut"] else whole).append(piece)
    return whole + waiting


def spot_of(line, tilt, width, height):
    """Where a line stands, as if the picture was turned so that its lines run level."""
    _, left, top, right, bottom, _, _, own, _ = line
    if abs(own) * height > 0.5 * width:
        return left, top - tilt * (left + right) / 2, right, bottom - tilt * (left + right) / 2
    middle, half = (top + bottom) / 2 - tilt * (left + right) / 2, letter_size(line, width, height) / height / 2
    return left, middle - half, right, middle + half


def usual_tilt(lines, width, height):
    return median([line[7] for line in lines if len(line[0]) > 5 and abs(line[7]) * height < 0.5 * width] or [0])


class Spots:
    """Pieces that can be found by where they stand."""

    def __init__(self, pieces=()):
        self.bands = {}
        for piece in pieces:
            self.add(piece)

    def bands_of(self, piece):
        left, top, right, bottom = piece["spot"]
        more = abs(piece["fall"]) * (right - left) / 2
        return range(int((top - more) * 50), int((bottom + more) * 50) + 1)

    def add(self, piece):
        for band in self.bands_of(piece):
            self.bands.setdefault(band, []).append(piece)

    def around(self, piece):
        return {id(other): other for band in self.bands_of(piece) for other in self.bands.get(band, ()) if other is not piece}.values()


def is_several(piece, found):
    """Whether something seen as one line is several ones, as closer looks show. Sight can take them for one where letters are too small."""
    left, top, right, bottom = piece["spot"]
    lines = sorted(
        (b + d, d - b) for other in found.around(piece) if other["level"] > piece["level"] for a, b, c, d in [along(piece, other)]
        if top < (b + d) / 2 < bottom and d - b < 0.75 * (bottom - top) and c - a > 0.5 * min(right - left, other["spot"][2] - other["spot"][0])
    )
    return bool(lines) and lines[-1][0] - lines[0][0] > lines[0][1]


def all_seen(looks, width, height):
    """The lines from looks at a picture and at its parts, each as it was seen best. `looks` has for each level, widest first, the parts and the lines
    seen there."""
    tilt, levels = usual_tilt([line for level in looks for _, lines in level for line in lines], width, height), []
    for n, level in enumerate(looks):
        levels.append([])
        for part, (place, lines) in enumerate(level):
            for line in lines:
                _, left, top, right, bottom, *_ = line
                size = letter_size(line, width, height) / height
                # Right beside the border another word can follow, but above or below it only the rest of this line.
                cut = {
                    side for side, gap, inner in (
                        ("left", (left - place[0]) * width / height / 1.5, place[0] > 0), ("right", (place[2] - right) * width / height / 1.5, place[2] < 1),
                        ("top", (top - place[1]) / 0.4, place[1] > 0), ("bottom", (place[3] - bottom) / 0.4, place[3] < 1),
                    ) if inner and gap < size
                }
                clear, fall = round(min(CLEAR, clearness(line, place, width, height)), 3), line[7] - tilt
                fall = fall if size < abs(fall) * (right - left) < 0.5 * (right - left) * width / height else 0
                levels[-1].append({"line": line, "spot": spot_of(line, tilt, width, height), "fall": fall, "cut": cut, "clear": clear, "level": n, "part": part})
    if sum(map(len, looks)) == 1:
        return in_order(levels[0])
    found = [piece for level in levels for piece in join(level, height / width)]
    chosen, places, all = [], Spots(), Spots(found)
    for piece in sorted(found, key=lambda piece: (bool(piece["cut"]), piece["line"][6] < 0.4, -piece["clear"], piece["level"], -piece["line"][6])):
        if covered(piece, places.around(piece)) < 0.4 and not is_several(piece, all):
            chosen.append(piece)
            places.add(piece)
    return in_order(chosen)


def runs_with_others(lines, numbers):
    """Which of the lines, sorted by height, belong to what stands beside them and not to those above and below, and from where to where that is: as
    a term beside its meaning, or a heading beside a letterhead. Such lines stand alone, level with a line beside them or with nothing there. A column
    of `numbers` with nothing there is the scale of a chart."""
    def nearest(n, wanted, most=1):
        """The next lines above and below that are `wanted`, up to so many of each."""
        _, top, _, bottom = lines[n]
        found = []
        for others in (range(n - 1, -1, -1), range(n + 1, len(lines))):
            others = takewhile(lambda m: abs(lines[m][1] + lines[m][3] - top - bottom) < 40 * (bottom - top), others)
            found.append([*islice((m for m in others if wanted(lines[m])), most)])
        return found

    def distance(a, b):
        return max(a[1], b[1]) - min(a[3], b[3])

    alone, level, others = {}, {}, {}
    for n, (left, top, right, bottom) in enumerate(lines):
        size = bottom - top
        beside = [m for found in nearest(n, lambda line: line[0] >= right) for m in found]
        if not beside:
            continue
        other = min(beside, key=lambda m: abs(lines[m][1] + lines[m][3] - top - bottom))
        start, _, end, _ = lines[other]

        def over(line):
            return min(right, line[2]) - max(left, line[0]) > 0.5 * min(right - left, line[2] - line[0])

        alone[n] = all(distance(lines[n], lines[m]) > 0.7 * size for found in nearest(n, over) for m in found)
        column = nearest(n, lambda line: over(line) and line[2] <= start, 2)
        level[n] = 2 if abs(lines[other][1] + lines[other][3] - top - bottom) < 0.6 * size else distance(lines[n], lines[other]) > 0
        others[n] = start, end, [m for found in column for m in found]
    beside = {}
    for n, (start, end, column) in others.items():
        group = [n, *(m for m in column if m in alone)]
        least = 2 if len(group) > 2 and numbers.issuperset(group) else 1
        if alone[n] and sum(alone[m] for m in group) > 0.5 * len(group) and sum(level[m] >= least for m in group) >= 0.8 * len(group):
            beside[n] = start, end
    return beside


def with_what_it_heads(block, blocks):
    """The place of a block, or if it is a line alone above a wider paragraph and so its heading, as wide as that."""
    left, top, right, bottom = block["box"]
    if len(block["lines"]) > 1 or block["beside"] is not None:
        return block["box"]
    size, others = bottom - top, [other["box"] for other in blocks if other is not block]
    paragraphs = [other["box"] for other in blocks if len(other["lines"]) > 1]
    below = [box for box in paragraphs if -0.3 * size < box[1] - bottom < 2 * size and box[0] < left + size and box[2] > right - size]
    start, _, end, _ = min(below, key=lambda box: box[1], default=block["box"])
    if any(min(bottom, box[3]) - max(top, box[1]) > 0.3 * size and min(end, box[2]) > max(start, box[0]) for box in others):
        return block["box"]
    return min(left, start), top, max(right, end), bottom


def in_order(pieces):
    """Lines in the order in which one reads them, columns one after the other. A paragraph comes before those below it, and before those beside it
    unless something between them in height reaches over both."""
    text = " ".join(piece["line"][0] for piece in pieces)
    from_right = len(RIGHT_TO_LEFT.findall(text)) > 0.5 * sum(letter.isalpha() for letter in text)
    pieces = sorted(pieces, key=lambda piece: piece["spot"][1] + piece["spot"][3])
    lines = [(1 - right, top, 1 - left, bottom) if from_right else (left, top, right, bottom) for left, top, right, bottom in (piece["spot"] for piece in pieces)]
    beside, blocks = runs_with_others(lines, {n for n, piece in enumerate(pieces) if NUMBER.fullmatch(piece["line"][0])}), []
    starts = {m for n, (start, _) in beside.items() for m in range(max(0, n - 20), min(len(lines), n + 20))
              if lines[m][0] >= start and abs(lines[m][1] + lines[m][3] - lines[n][1] - lines[n][3]) < 0.6 * (lines[n][3] - lines[n][1])}
    for n, (piece, (left, top, right, bottom)) in enumerate(zip(pieces, lines)):
        for block in reversed(blocks) if n not in starts and n not in beside else ():
            a, b, c, d = block["last"]
            size = min(bottom - top, d - b)
            near = -0.5 * size < top - d < 0.9 * size and max(bottom - top, d - b) < 1.5 * size and min(right, c) - max(left, a) > 0.5 * min(right - left, c - a)
            if near and block["beside"] is None:
                box = block["box"]
                block.update(last=(left, top, right, bottom), box=(min(left, box[0]), box[1], max(right, box[2]), max(bottom, box[3])))
                block["lines"].append(piece["line"])
                break
        else:
            blocks.append({"last": lines[n], "box": lines[n], "lines": [piece["line"]], "beside": beside.get(n)})
    boxes = [*map(with_what_it_heads, blocks, [blocks] * len(blocks))]

    def in_rows(a, b):
        """Whether the first of two blocks belongs to what the second is part of, and then goes by height."""
        found = blocks[a]["beside"]
        return found is not None and min(found[1], boxes[b][2]) > max(found[0], boxes[b][0])

    def those_after(n):
        a = boxes[n]
        # What reaches beyond this on the right, the furthest first.
        across = sorted((c for c in boxes if c[0] < a[2] < c[2]), key=lambda c: -c[2])
        for m, b in enumerate(boxes):
            if min(a[2], b[2]) - max(a[0], b[0]) > 0.1 * min(a[2] - a[0], b[2] - b[0]):
                if a[1] + a[3] < b[1] + b[3]:
                    yield m
            elif a[0] < b[0]:
                if in_rows(n, m):
                    if b[1] > a[1] - 0.5 * (a[3] - a[1]):
                        yield m
                    continue
                low, high = sorted((a[1] + a[3], b[1] + b[3]))
                if not any(low < c[1] + c[3] < high for c in takewhile(lambda c: c[2] > b[0], across)):
                    yield m
            elif in_rows(m, n) and a[1] <= b[1] - 0.5 * (b[3] - b[1]):
                yield m

    after = [[*those_after(n)] for n in range(len(boxes))]
    waits = [0] * len(boxes)
    for later in after:
        for m in later:
            waits[m] += 1
    left_over, order = {*range(len(boxes))}, []
    ready = [(boxes[n][1], boxes[n][0], n) for n in left_over if waits[n] == 0]
    heapify(ready)
    while left_over:
        # Slanted things can wait for each other in a circle.
        n = heappop(ready)[2] if ready else min(left_over, key=lambda n: (waits[n], boxes[n][1]))
        if n not in left_over:
            continue
        left_over.remove(n)
        order.append(n)
        for m in after[n]:
            waits[m] -= 1
            if waits[m] == 0 and m in left_over:
                heappush(ready, (boxes[m][1], boxes[m][0], m))
    return [line for n in order for line in blocks[n]["lines"]]
