"""Lines of a PDF read by where each letter stands: Arabic ones, whose order in the file is often wrong, and numbers with drawn points."""
import re
import unicodedata
from itertools import accumulate, pairwise
from statistics import median

import pymupdf

from fonts import as_wide, fonts_on, height, outline
from signs import RIAL, meant_by
from tables import apart, ruled

RIGHT_TO_LEFT = re.compile("[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]")
ARABIC = re.compile("[\u0621-\u064a]")
NUMBER = re.compile("\\d+(?:[.,/:\u060c\u066b\u066c]\\d+)*")
# With its thousands set apart, or as one dials it from abroad, a number runs from the left as a whole.
THOUSANDS = r"(?<![\d.,])\d{1,3}(?: \d{3})* (?:000|\u0660{3})(?![\d.,])"
ABROAD = (
    r"(?:\+ ?\(?\d{1,3}\)?|\((?:\+\d{1,3}|[9\u0669][67\u0666\u0667]\d)\)|(?<!\d)[0\u0660]{2}[1-9\u0661-\u0669]\d{1,2})"
    r"(?:(?:[ -]{0,2}|(?<=[ )]\d) - |(?<=[ )]\d\d) - )\d+){1,5}"
)
# More numbers of the same kind after it belong to it.
DIALLED = rf"({ABROAD})(?: ?[-/\u060c,] ?\d{{6,}})*"
SUM = r"[0-9]+(?:\+[0-9]+)+"
FORMULA = r"[0-9]+(?:[-+][0-9]+)+"
# From the right a sign for percent often comes before its number.
PERCENT = re.compile(r"(?<![^\s(\[|\u2010-\u2014-])([%\u066a])(\d+(?:[.,\u060c\u066b\u066c]\d+)*)(?![\w%\u066a])")
HYPHEN = " ?[-\u2010-\u2013] ?"
RANGE = re.compile(f"{NUMBER.pattern}(?:{HYPHEN}{NUMBER.pattern})+")
ONLY_RANGE = re.compile(rf"(?=.*{RANGE.pattern})[^A-Za-z]+", re.S)
# Two Latin numbers with a dash between them that have a cell to themselves.
LONE_RANGE = re.compile(r"(?:(?<=\| )|^)([(\[]?)(\d{1,3}|(?:19|20)\d\d)( ?[-\u2010-\u2014] ?)(\d{1,3}|(?:19|20)\d\d)([)\]]?)(?= \||$)", re.M | re.A)
# Two numbers before what they count, or at the end of a bracket. Those of tables, notes and sections can fall, but these are a range.
COUNTED = re.compile(
    rf"(?<![\d.,/:+-])(\d{{1,4}}(?:\.\d+)?)({HYPHEN})(\d{{1,4}}(?:\.\d+)?)(?:(\))|(?=\s?(?:%|\u066a|(?:"
    "\u0633\u0646[\u0629\u0647]|\u0633\u0646\u0648\u0627\u062a|\u0639\u0627\u0645\u0627|\u0623\u0639\u0648\u0627\u0645|\u0634\u0647\u0631\u0627?|\u0623\u0634\u0647\u0631|\u0634\u0647\u0648\u0631|"
    "\u064a\u0648\u0645\u0627?|\u0623\u064a\u0627\u0645|\u0623\u0633\u0628\u0648\u0639|\u0623\u0633\u0627\u0628\u064a\u0639|\u0633\u0627\u0639\u0629|\u0633\u0627\u0639\u0627\u062a|\u062f\u0642\u064a\u0642\u0629|\u062f\u0642\u0627\u0626\u0642|"
    "\u0645\u0631\u0627\u062a|\u062f\u0631\u062c\u0629|\u062f\u0631\u062c\u0627\u062a|\u0623\u0644\u0641|\u0645\u0644\u064a\u0648\u0646|\u0645\u0644\u064a\u0627\u0631"
    ")(?![\u0620-\u064a]))))"
)
YEAR = re.compile(r"(?:19|20)\d\d")
DRAWING = re.compile("[\u0640\u200e\u200f\u202a-\u202e\u2066-\u2069]")
OPENING, CLOSING = "([{\u00ab\u207d\u208d", ")]}\u00bb\u207e\u208e"
MIRRORED = str.maketrans(f"{OPENING}<{CLOSING}>", f"{CLOSING}>{OPENING}<")
BRACKET = re.compile(f"[{re.escape(OPENING + CLOSING)}]")
# Drawn as an opening one, by the letter that stands for it.
OPENS = dict.fromkeys(OPENING + "<", True) | dict.fromkeys(CLOSING + ">", False)
# Raised or lowered, a number is not made of digits.
RAISED = "[\u2070\u00b9\u00b2\u00b3\u2074-\u2079]+|[\u2080-\u2089]+"
# Goes before a sign that is read from the right.
FROM_RIGHT = "\u200f"
ALLAH = "\ufdf2"
# The rial's sign stands for Arabic letters among others, which the mark before it tells `side`.
ARABIC_RIAL = FROM_RIGHT + RIAL
# The hamza or madda on a letter, by its own name or that of the two together, and what it makes of the letter.
WITH_HAMZA = {letter + sign: sign for letter in "\u0627\u0622\u0623\u0625" for sign in "\u0622\u0623\u0625"} | {
    letter + sign: whole for letters, whole in (("\u0648\u0624", "\u0624"), ("\u0649\u064a\u0626", "\u0626")) for letter in letters for sign in "\u0621\u0623" + whole
}
# Letters that only stand at the end of a word.
ENDS_WORD = "\u0629\u0649"
ALEFS = "\u0627\u0622\u0623\u0625"
BULLETS = "\u2022\u00b7-\u2013\u2014"
# The letters of an Arabic word touch, so ones further apart than this, in letter heights, may be in different words.
TOUCH = 0.1
# What reading a file teaches about it: see `learn` in pdf.py. Until then letters are what the file calls them, `gap` parts two words, no letter
# usually reaches under the next, and no word is `sure`.
UNLEARNED = {"letters": {}, "parts": True, "pieces": {}, "tails": [], "gap": 0.2, "limits": {}, "usual": {}, "digits": set(), "misnamed": False, "sure": []}
ONLY_PERSIAN = re.compile("[\u0679\u067e\u0686\u0688\u0691\u0698\u06af\u06ba\u06d2]")
# Fonts draw some Persian and Arabic letters the same way, and may name them after the Persian one on an Arabic page.
PERSIAN_TWINS = {"\ufdfc": "\u0631\u064a\u0627\u0644"} | {
    persian: arabic for arabic, forms in {
        "\u0643": "\u06a9\ufb8e\ufb8f\ufb90\ufb91", "\u0647": "\u06be\u06c1\ufba6\ufba7\ufba8\ufba9\ufbaa\ufbab\ufbac\ufbad",
        "\u0649": "\ufbfc\ufbfd", "\u064a": "\ufbfe\ufbff",
    }.items() for persian in forms
}


def key_of(font, drawing, code):
    """What tells one drawing from all others. Files made from several others can use a font's name for more than one, but then name them differently."""
    return f"{font} {drawing} {chr(code)}"


def share_of(texts):
    """The share of Arabic among the letters of some texts, or nothing if there are too few to tell."""
    text = unicodedata.normalize("NFKC", "".join(texts))
    letters = sum(map(str.isalpha, text))
    return len(ARABIC.findall(text)) / letters if letters > 30 else None


def pair_key(shape, after):
    """A letter with the one that follows it in the same word. In some fonts the two together stand further from the letter before."""
    joined = after and abs(shape["left"] - after["right"]) < 0.03 * shape["size"]
    return f"{shape.get('key')} & {after.get('key')}" if joined else shape.get("key")


def side(letters):
    """r for letters read from the right, l for those read from the left, n for digits, spaces and signs, which follow the rest."""
    kind = unicodedata.bidirectional(letters[0])
    return "r" if kind in ("R", "AL") else "l" if kind == "L" else "n"


def join_parts(shapes, known):
    """Some fonts draw the hamza on a letter, its dots or its vowel mark apart from it, without any width. The two are taken as one drawing. The
    part can go by the name of a second letter that the first drawing has in it as well, or by a wrong one that adds nothing."""
    def has_width(shape):
        return shape["right"] - shape["left"] >= 0.01

    parts = [shape for line in shapes.values() for shape in line if not has_width(shape) and not unicodedata.combining(shape["letters"][0])]
    for part in sorted(parts, key=lambda part: -part["left"]):
        reach = 0.6 * part["size"]
        near = (shape for height in range(round(part["base"] - reach), round(part["base"] + reach) + 1) for shape in shapes.get(height, []))
        below = [shape for shape in near if shape["left"] - 0.1 < part["left"] < shape["right"] + 0.1 and has_width(shape) and shape["letters"].strip()]
        if below:
            whole = min(below, key=lambda shape: (round(abs(shape["base"] - part["base"])), abs(shape["left"] - part["left"])))
            last, name = whole["letters"][-1], part["letters"].strip()
            whole["letters"] = whole["letters"][:-1] + WITH_HAMZA.get(last + name, last + name * known["parts"])
            whole["key"] += f" + {part['key']}"
            whole["letters"] = known["letters"].get(whole["key"], whole["letters"])
        if below or part["letters"] == "\ufffd":
            shapes[round(part["base"])].remove(part)


def join_pieces(line, known):
    """In some fonts several letters share a tail, and the piece before it tells which letter the two make."""
    line.sort(key=lambda shape: -shape["left"] - shape["right"])
    for first, second in pairwise(line):
        for piece, tail, side in ((first, second, "after"), (second, first, "before")):
            where, letter = known["pieces"].get(piece["key"], ("", ""))
            if where == side and tail["key"] in known["tails"] and first["left"] - second["right"] < TOUCH * first["size"]:
                piece["letters"], tail["letters"] = letter, "\u0640"


def middles(page):
    """How far from the place where a vowel mark is put the middle of its drawing is, in letter heights."""
    named = fonts_on(page.parent, [page.number])

    def middle(font, drawing):
        reaches = [found[0] for xref in named.get(font, ()) if (found := outline(page.parent, xref, drawing)) and found[0]]
        return sum(reaches[0]) / 2 if reaches else 0

    return middle


def is_riyal(sign, line):
    """Whether what a file calls the letters fl is the Saudi riyal's sign, which some fonts have in their place: it stands alone in an Arabic line."""
    near = [shape for shape in line if max(shape["left"] - sign["right"], sign["left"] - shape["right"]) < 0.1 * sign["size"]]
    return not any(re.search("[A-Za-z]", shape["letters"]) for shape in near if shape is not sign) and any(ARABIC.search(shape["letters"]) for shape in line)


def shapes_on(page, trace, persian, known=UNLEARNED, called={}):
    """Every letter that stands level, as it was drawn, by its height on the page. A joined pair such as \u0644\u0627 is one shape.
    None are left out, while a PDF's plain text drops those that look printed twice, as in \u0627\u0644\u0627. For `called` see `called_on` in pdf.py."""
    found, last, middle = {}, None, middles(page)
    a, b, c, d, e, f = page.rotation_matrix
    page_width, page_height = page.rect.width, page.rect.height
    for span in trace:
        across, down = span["dir"]
        if a * across + c * down < 0.99:
            continue
        for code, glyph, (x, y), (x0, y0, x1, y1) in span["chars"]:
            left, base, width = a * x + c * y + e, b * x + d * y + f, abs(a * (x1 - x0) + c * (y1 - y0))
            letters = chr(code).translate(meant_by(span["font"]))
            letters = letters if persian else PERSIAN_TWINS.get(letters, letters)
            if letters == RIAL:
                letters = ARABIC_RIAL
            if RIGHT_TO_LEFT.match(letters) and letters != ALLAH or "\ufb00" <= letters <= "\ufb06":
                letters = unicodedata.normalize("NFKC", letters).strip()
            if glyph < 0 and width < 0.01 and last:
                # A letter's drawing can be named after the one word where it had a vowel mark, but marks that show are drawn on their own.
                if not unicodedata.combining(letters[:1] or " ") or unicodedata.combining(last["letters"][0]):
                    last["letters"] += letters
                    # Of two fonts by one name, only one can have both letters in this drawing.
                    last["key"] += letters
                continue
            last = None
            if 0 <= left <= page_width and 0 <= base <= page_height and letters:
                last = {"letters": letters, "marks": "", "left": left, "right": left + width, "base": base, "size": span["size"], "taken": False}
                last["key"] = key_of(span["font"], glyph, code)
                last["middle"] = left + (middle(span["font"], glyph) * span["size"] if width < 0.01 and glyph >= 0 else width / 2)
                last["sign"] = called.get((round(left), round(base), chr(code)))
                found.setdefault(round(base), []).append(last)
    for shape in (shape for line in found.values() for shape in line):
        if shape["key"][-1] == "\ufb02" and is_riyal(shape, found[round(shape["base"])]):
            shape["letters"] = "\u0631.\u0633"
        learned = known["letters"].get(shape["key"])
        # What the file calls a bracket can turn out to be a letter.
        shape["sign"] = shape["sign"] if learned in (None, "", shape["sign"]) or BRACKET.fullmatch(learned) else None
        shape["name"] = shape["sign"] or shape["letters"]
        shape["letters"] = shape["sign"] or learned or shape["letters"]
    join_parts(found, known)
    for line in found.values() if known["pieces"] else ():
        join_pieces(line, known)
    return found


def drawn_points(page, drawn):
    """Small filled shapes. Some design programs draw the decimal points of numbers that way, and then the text lacks them."""
    boxes = (pymupdf.Rect(drawing["rect"]) for drawing in drawn if "f" in drawing["type"])
    return [box * page.rotation_matrix for box in boxes if 0 < box.width < 3 and 0 < box.height < 3]


def add_points(boxes, shapes):
    """Adds those that stand on the line between two digits, and returns where."""
    added = []
    for box in boxes:
        beside = {-1: False, 1: False}
        for height in range(round(box.y1) - 2, round(box.y1) + 3):
            for shape in shapes.get(height, []):
                if shape["letters"].isdecimal() and abs(shape["base"] - box.y1) < 0.15 * shape["size"]:
                    beside[-1] |= -0.6 < box.x0 - shape["right"] < 0.5 * shape["size"]
                    beside[1] |= -0.6 < shape["left"] - box.x1 < 0.5 * shape["size"]
        if all(beside.values()):
            added.append((box.x0, box.y1))
            shapes.setdefault(round(box.y1), []).append(
                {"letters": ".", "marks": "", "left": box.x0, "right": box.x1, "base": box.y1, "size": 0, "taken": False}
            )
    return added


def add_rials(rows, shapes):
    """Adds the rial's sign where it is only drawn as a shape. The lines have it already."""
    for char in (char for row in rows for piece in row["pieces"] for span in piece["spans"] for char in span["chars"] if "drawn" in char):
        (left, _, right, _), base = char["bbox"], char["origin"][1]
        shape = {"letters": ARABIC_RIAL, "marks": "", "left": left, "right": right, "base": base, "size": 0, "taken": False}
        shapes.setdefault(round(base), []).append(shape)


def is_reprint(first, second):
    """Whether a letter is only printed again, as bold is sometimes made. A short line that stretches a letter can stand beside a shorter one."""
    return first["letters"][0] == second["letters"][0] != "\u0640" and second["left"] - first["left"] < 0.1 * second["size"]


def usual_gaps(shapes):
    """How far each drawing on a page mostly stands from the letter after it, in letter heights."""
    gaps = {}
    for line in shapes.values():
        for second, first in pairwise(sorted(line, key=lambda shape: shape["left"] + shape["right"])):
            if first["letters"].strip() and second["letters"].strip() and not is_reprint(second, first):
                gaps.setdefault(first["key"], []).append((first["left"] - second["right"]) / first["size"])
    return {key: median(found) for key, found in gaps.items()}


def parts_words(blank, first, second, known):
    """Whether a blank that lies under a letter is a gap between two words after all. The tail of some letters reaches that far, but then the next
    one stands further away than usual."""
    before, after = first["letters"][-1], second["letters"][0]
    if before in BULLETS:
        return after.isalpha()
    if not after.isalnum() or not (before.isdecimal() or RIGHT_TO_LEFT.match(before)):
        return False
    more = first["left"] - second["right"] - known["usual"].get(first.get("key"), 0) * first["size"]
    return before in ENDS_WORD or more > 0.5 * (blank["right"] - blank["left"])


def without_leftovers(line, known):
    """A line without the blanks that stand where something else is drawn. Mostly those are no gaps between words."""
    ink, before = [shape for shape in line if shape["letters"].strip()], 0
    for shape in line:
        left, right = shape["left"], shape["right"]
        if shape["letters"].strip():
            before += 1
        elif sum(max(0, min(right, other["right"]) - max(left, other["left"])) for other in ink[max(0, before - 3):before + 3]) > 0.95 * (right - left):
            if not 0 < before < len(ink) or not parts_words(shape, ink[before], ink[before - 1], known):
                continue
        yield shape


def add_mark(shape, mark):
    """Puts a vowel mark on the letter it stands at. Of letters drawn as one, the first is on the right."""
    letters = [n for n, letter in enumerate(shape["letters"]) if not unicodedata.combining(letter)]
    place = int((shape["right"] - mark["middle"]) / (shape["right"] - shape["left"]) * len(letters))
    lam, alef = "".join(shape["letters"][n] for n in letters[-2:]).rjust(2)
    if lam == "\u0644" and alef in ALEFS:
        # These two cross, so which one a mark is for is told by what can have it: only an alif with a hamza has a vowel of its own.
        place = len(letters) - 1 - (mark["letters"][0] in "\u0651\u0652" or (mark["letters"][0] in "\u064e\u064f\u0650" and alef in "\u0627\u0622"))
    if 0 <= place < len(letters) - 1 and RIGHT_TO_LEFT.match(shape["letters"]) and unicodedata.combining(mark["letters"][0]):
        end = letters[place + 1]
        shape["letters"] = shape["letters"][:end] + mark["letters"] + shape["letters"][end:]
    else:
        shape["marks"] += mark["letters"]


def shapes_in(row, shapes, known):
    """What was drawn where a line stands, from left to right, with vowel marks added to their letters."""
    def scale(shape):
        """A large sign, such as a quotation mark beside a paragraph, takes in none of the smaller letters around it."""
        return min(row["size"], shape["size"] or row["size"])

    def stored(shape):
        x, y = round(shape["left"]), round(shape["base"])
        return any((x + right, y + down) in spots for right in (-1, 0, 1) for down in (-1, 0, 1))

    size = row["size"]
    spots = {tuple(map(round, char["origin"])) for piece in row["pieces"] for span in piece["spans"] for char in span["chars"]}
    heights = [height for _, height in spots]
    near = [shape for height in range(round(min(heights) - 0.6 * size), round(max(heights) + 0.6 * size) + 1) for shape in shapes.get(height, [])]
    marks = [shape for shape in near if shape["right"] - shape["left"] < 0.01]
    # A large number beside a paragraph, or a year in a table's heading, can stand a little lower than the rest of its line.
    level = [shape for shape in near if shape["right"] - shape["left"] >= 0.01 and (abs(shape["base"] - row["base"]) < 0.25 * scale(shape) or stored(shape))]
    level.sort(key=lambda shape: shape["left"])
    inside = [n for n, shape in enumerate(level) if row["left"] - 1 <= shape["left"] < row["right"]]
    if not inside:
        return []
    # A line can be stored as shorter than it is, so letters that touch its ends belong to it, and so does the bullet before it.
    first, end = inside[0], inside[-1] + 1
    while first > 0 and level[first]["left"] - level[first - 1]["right"] < 0.1 * scale(level[first - 1]):
        first -= 1
    while end < len(level) and level[end]["left"] - level[end - 1]["right"] < (1.5 if level[end]["letters"] == "\u2022" else 0.1) * scale(level[end]):
        end += 1
    line = []
    for shape in sorted(level[first:end], key=lambda shape: shape["left"] + shape["right"]):
        if line and is_reprint(line[-1], shape):
            shape["taken"] = True
        else:
            line.append(shape)
    found = [*without_leftovers(line, known)]
    def nearest(shapes, place, before=0):
        """How far the nearest is and which. Letters to the right may be a little further away than others, by `before`: marks follow their letter."""
        return min(((max(shape["left"] - place - before, place - shape["right"], 0), n) for n, shape in enumerate(shapes)), default=(size, 0))

    ink, added = [shape for shape in found if shape["letters"].strip()], []
    for mark in reversed(marks):
        away, n = nearest(ink, mark["middle"], 0.05 * size)
        among = ink
        if ink and side(ink[n]["letters"]) != "r":
            # Beside numbers they are used as signs for degrees and minutes.
            away, n = nearest(found, mark["left"])
            among = found
        if away < 0.3 * size and not mark["taken"]:
            if not any(mark["letters"] == other["letters"] and abs(mark["left"] - other["left"]) < 0.1 * size for other in added):
                add_mark(among[n], mark)
            added.append(mark)
            mark["taken"] = True
    return found


def arabic_digits(doc, pages, keys, widths={}):
    """Which of the drawings with these keys, used on some pages, show Arabic digits. Many files call those by the Latin ones, but an Arabic zero is
    only a dot. `widths` tells how wide drawings are on the page."""
    drawn, shown = {}, set()
    for key in keys:
        if found := re.fullmatch("(.*) (-?\\d+) ([0-9\u0660-\u0669])", key):
            drawn.setdefault(found[1], {})[key] = int(found[2])
    named = fonts_on(doc, pages) if drawn else {}
    for font, digits in drawn.items():
        sizes = {}
        for key, drawing in digits.items():
            sizes[key] = max((height(doc, xref, drawing) for xref in as_wide(doc, named.get(font, ()), drawing, widths.get(key))), default=0)
        arabic, latin = ([key for key in digits if (key[-1] > "9") == kind] for kind in (True, False))
        usual = median([size for key, size in sizes.items() if size and int(key[-1])] or [0])
        zeros, others = [sizes[key] for key in latin if key[-1] == "0"], [sizes[key] for key in arabic if sizes[key] > 0.5 * usual]
        # The ten digits of one kind mostly follow each other in a font.
        dots = {digits[key] for key in digits if key[-1] in "0\u0660" and 0 < sizes[key] < 0.5 * usual}
        in_order = [key for key in latin if digits[key] - int(key[-1]) in dots]
        if (zeros or others) and all(0 < size < 0.5 * usual for size in zeros):
            arabic += latin
        elif len(in_order) > 5:
            arabic += in_order
        elif others and abs(median(others) - max(zeros)) > 0.05:
            # The font has both kinds, and calls some of each the same. They are not as high here.
            own = median(others)
            arabic += [key for key in latin if 0 < sizes[key] < 0.5 * usual or 3 * abs(sizes[key] - own) < abs(sizes[key] - max(zeros)) < max(zeros)]
        shown.update(arabic)
    return shown


def one_kind_of_digits(number):
    """Some fonts mix Arabic and Latin digits within a number."""
    mixed = re.search("[0-9]", number[0]) and re.search("[\u0660-\u0669]", number[0])
    return re.sub(r"\d", lambda digit: str(int(digit[0])), number[0]) if mixed else number[0]


def beside_brackets(line):
    """Every bracket in a line listed from left to right, by its place among what is drawn there, and whether it touches that on its left and right."""
    ink, touch, blank = [], [], True
    for shape in line:
        if not shape["letters"].strip():
            blank = True
            continue
        touch.append(not blank and shape["left"] - ink[-1]["right"] < 0.2 * shape["size"])
        ink.append(shape)
        blank = False
    return ink, [(at, *before_and_after) for at, before_and_after in enumerate(pairwise([*touch, False])) if BRACKET.fullmatch(ink[at]["letters"])]


def font_of(shape):
    return shape["key"].rsplit(" ", 2)[0]


def mark_brackets(line, by_role):
    """Tells of the brackets in a line, listed from left to right, which ones touch Arabic, and which others stand `among` it. The rest are part of a
    Latin text or belong to a number. Fonts that name brackets `by_role` have another name for them than their look among Arabic, and only there."""
    def nearest(kinds):
        return next((kind for kind in kinds if kind != "n"), "r")

    ink, brackets = beside_brackets(line)
    sides, pairs, waiting = [side(shape["letters"]) for shape in ink], {}, []
    for at, *_ in brackets:
        if ink[at]["letters"] in OPENING:
            waiting.append(at)
        elif waiting:
            first = waiting.pop()
            if "r" not in sides[first:at]:
                pairs |= dict.fromkeys((first, at), (first, at))
    for at, before, after in brackets:
        both = pairs.get(at, (at,))
        named = {bool(ink[n]["sign"]) for n in both if font_of(ink[n]) in by_role}
        if at not in pairs and before != after and side(ink[at + after - before]["letters"]) == "r":
            ink[at]["touches"] = True
        elif at not in pairs and nearest(reversed(sides[:at])) == nearest(sides[at:]) == "l":
            # Of (A (B, as some programs draw A (B) among Arabic, the second one is where it belongs.
            ink[at]["among"] = False
        elif len(named) == 1:
            ink[at]["among"] = True in named
        else:
            # In a Latin text the bracket follows a word, but a text in brackets of its own is one among the Arabic ones.
            ink[at]["among"] = at not in pairs or nearest(reversed(sides[:both[0]])) != "l"


def from_the_right(letters):
    """Letters listed from left to right, as an Arabic reader takes them. Numbers and foreign words still run from the left."""
    out, letters = [], with_numbers_dialled(letters)
    for part in reversed([*re.finditer("r+|[ln]+", "".join(map(side, letters)))]):
        between = letters[part.start():part.end()]
        if part[0][0] == "r":
            out += reversed(between)
            continue
        text = "".join(between)
        opening, closing = map(re.escape, (OPENING, CLOSING))
        if "l" in part[0]:
            pieces = re.fullmatch(rf"([^\w{opening}{closing}]*)(.*?)([^\w{opening}{closing}]*)", text, re.S).groups()
        else:
            dialled = [found[0] for found in dialled_in(text)]
            in_brackets = f"[{opening}][^{opening}{closing}]*[{closing}]"
            number = f"[{opening}]*(?:{FORMULA if '=' in letters else SUM}|{NUMBER.pattern}|{RAISED})[{closing}]*"
            pieces = re.findall("|".join([*map(re.escape, dialled), THOUSANDS, in_brackets, number, "."]), text, re.S)
            pieces = [re.sub(SUM, summed, piece) if "+" in piece and "=" not in letters else piece for piece in pieces]
        # Signs among Arabic words are drawn the other way round.
        out += [piece if re.search(rf"[\w{opening}{closing}]", piece) else piece[::-1].translate(MIRRORED) for piece in reversed(pieces)]
    return "".join(out)


def dialled_in(text):
    return [found for found in re.finditer(DIALLED, text) if 9 <= sum(map(str.isdigit, found[1])) <= 15]


def with_numbers_dialled(letters):
    """The same letters, but with telephone numbers as one of them each. The brackets in those are drawn as they are meant, even among Arabic."""
    drawn = [letter[1:].translate(MIRRORED) if BRACKET.fullmatch(letter[1:]) and letter[0] == FROM_RIGHT else letter for letter in letters]
    starts = [*accumulate(map(len, drawn), initial=0)]
    for found in reversed(dialled_in("".join(drawn))):
        if found.start() in starts and found.end() in starts:
            letters = [*letters[:starts.index(found.start())], found[0], *letters[starts.index(found.end()):]]
    return letters


def summed(found):
    """What is added up is listed as it rises, whichever way it is drawn."""
    numbers = found[0].split("+")
    return "+".join(numbers[::-1] if all(int(first) > int(second) for first, second in pairwise(numbers)) else numbers)


def of_two_kinds(first, second):
    """Whether an Arabic letter stands beside a digit or a Latin letter. Those never touch or overlap as two Arabic ones do."""
    return any(ARABIC.match(a) and a != "\u0640" and (b.isdecimal() or "a" <= b.lower() <= "z") for a, b in ((first, second), (second, first)))


def turn_range(text):
    """A range of Arabic digits, listed from left to right, as one reads it: from the right."""
    return "".join(reversed(re.split(f"({HYPHEN})", text[0])))


def as_written(text, page=""):
    """The text of a `page`, or of a part of it, with signs and ranges the way one writes them, even if they are drawn from right to left."""
    def counted(found):
        first, dash, last, closing = found.groups("")
        # A year before a number has its own value after it.
        falls = float(first) > float(last) and (not closing or float(last) >= 10) and bool(YEAR.fullmatch(first)) == bool(YEAR.fullmatch(last))
        return f"{last}{dash}{first}{closing}" if falls else found[0]

    share = share_of([page, text]) or 0
    return PERCENT.sub(r"\2\1", COUNTED.sub(counted, rising(text, share))) if share > 0.05 else text


def rising(text, share):
    """The text of a page with its ranges the way they rise. Those of Latin digits in a cell of their own are given as they are drawn, but on a page
    that is read from the right, with this `share` of Arabic, they often stand there from right to left."""
    def is_beside(found):
        return "|" in text[text.rfind("\n", 0, found.start()) + 1:found.start()] or text[found.end():found.end() + 2] == " |"

    ranges = [found for found in LONE_RANGE.finditer(text) if bool(found[1]) == bool(found[5])]
    # The number of a table above it is not one of the ranges in it.
    inside = [found for found in ranges if is_beside(found)]
    ranges = inside if 3 * len(inside) >= 2 * len(ranges) else ranges
    pairs = {(int(found[2]), int(found[4])) for found in ranges}
    many, falling, sides = len(pairs) > 2, sum(first > last for first, last in pairs), [set(side) for side in zip(*pairs)]
    if not pairs:
        return text
    # Tables and figures are numbered within a chapter, so one side hardly changes. That is the chapter, which comes first.
    numbering = many and min(map(len, sides)) < 0.5 * len(pairs)
    counted = numbering and len(sides[1]) < len(sides[0]) >= 0.7 * (max(sides[0]) - min(sides[0]) + 1) and max(sides[1]) < 1900
    # Ages, grades and the like begin where others end.
    ends = {end + more for pair in pairs for end, more in ((max(pair), 0), (max(pair), 1))}
    follow = many and sum(min(pair) in ends - {max(pair)} for pair in pairs) >= 0.5 * len(pairs)
    turned = []
    for found in ranges:
        _, first, dash, last, _ = found.groups()
        if numbering:
            wrong = " " in dash and counted
        else:
            most = falling > 0.9 * len(pairs)
            wrong = int(first) > int(last) and (follow and (" " in dash or most) or " " in dash and share > 0.8 and (most or not many))
        turned += [(found.start(2), found.end(4), last + dash + first)] if wrong else []
    for start, end, new in reversed(turned):
        text = text[:start] + new + text[end:]
    return text


def cells_of(shapes, size, mostly_arabic, known, cuts, digits):
    """The cells of a line, and from where to where each goes. Lines are drawn across it at the `cuts`. `digits` has the keys of the Arabic ones."""
    def of_word(shape, inner):
        """A bracket around Arabic is like a letter of it and unlike one around a number."""
        return inner["letters"] if inner and BRACKET.fullmatch(shape["letters"]) and side(inner["letters"]) == "r" else shape["letters"]

    following = {id(shape): other for shape, other in pairwise(shape for shape in shapes if shape["letters"].strip())}
    cells, spots, latin, last, ink, after = [], [], [], None, None, None
    # Without Arabic the same as in all other lines.
    usual = 0.2 if any(side(shape["letters"]) == "r" for shape in shapes) else 0.15
    for shape in shapes:
        space = 0 if last is None else shape["left"] - last
        limit = usual
        if ink and "r" in (side(shape["letters"]), side(ink["letters"])):
            limit = known["limits"].get(shape.get("key"), {}).get(pair_key(ink, after), known["gap"])
            limit = min(limit, 0.08) if of_two_kinds(ink["letters"][-1], shape["letters"][0]) else limit
        between = ink and shape["letters"].strip() and ruled(ink["right"], shape["left"], cuts)
        away = ink and (shape["left"] - ink["right"]) / size
        if last is None or between or (ink and apart(of_word(ink, after), of_word(shape, following.get(id(shape))), space / size, away)):
            cells.append([])
            latin.append(False)
            spots.append((shape["left"], shape["right"]))
        elif space > limit * size:
            cells[-1].append({"letters": " ", "marks": ""})
        cells[-1].append(shape)
        latin[-1] |= shape["letters"].isdecimal() and shape.get("key") not in digits
        last = shape["right"]
        if shape["letters"].strip():
            ink, after, spots[-1] = shape, ink, (spots[-1][0], shape["right"])
    texts = []
    for shapes, has_latin in zip(cells, latin):
        sides = {side(shape["letters"]) for shape in shapes}
        # A line of only numbers and signs reads as its block does.
        from_right = "r" in sides if "l" in sides else mostly_arabic or "r" in sides
        turned = ("touches", "among") if from_right and (mostly_arabic or "l" not in sides) else ("touches",)
        letters = [
            (FROM_RIGHT + shape["letters"].translate(MIRRORED) if any(map(shape.get, turned)) else shape["letters"]) + shape["marks"] for shape in shapes
        ]
        sides = "".join(map(side, letters))
        if "r" in sides and (mostly_arabic or "l" not in sides):
            text = from_the_right(letters)
        else:
            text, at = "", 0
            for run in re.finditer("r(?:[rn]*r)?", sides):
                text += "".join(letters[at:run.start()]) + from_the_right(letters[run.start():run.end()])
                at = run.end()
            text += "".join(letters[at:])
            if not has_latin and "r" not in sides:
                text = RANGE.sub(turn_range, text)
        # Some fonts draw the whole name of God as one shape, others all but its first letter, and some call the signs above it another lam.
        text = re.sub(f"\u0627?{ALLAH}", "\u0627\u0644\u0644\u0647", text).replace("\u0644\u0644\u0644\u0647", "\u0644\u0644\u0647")
        # And some call the dot in an address an Arabic comma.
        text = re.sub("(?<=[A-Za-z0-9])\u060c(?=[A-Za-z])", ".", text)
        texts.append(re.sub(f"{RANGE.pattern}|{NUMBER.pattern}", one_kind_of_digits, DRAWING.sub("", text)).strip())
    return [text for text in texts if text], [spot for text, spot in zip(texts, spots) if text]


def is_persian(text):
    return bool(ONLY_PERSIAN.search(unicodedata.normalize("NFKC", text)))


def reads_from_right(row, rows):
    """Whether a line without any letters stands among Arabic, by the nearest one above or below it that has some."""
    beside = [
        other for other in rows
        if abs(other["base"] - row["base"]) < 3 * row["size"] and min(row["right"], other["right"]) > max(row["left"], other["left"]) and re.search(r"[^\W\d_]", other["text"])
    ]
    sides = [*map(side, min(beside, key=lambda other: abs(other["base"] - row["base"]))["text"])] if beside else ()
    return sides.count("r") >= sides.count("l") if beside else None


def add_cells(page, trace, drawn, rows, known, called):
    """Gives each line with Arabic, a drawn point or renamed letters in it its cells, and says whether the page as a whole reads from the right."""
    whole, boxes = "".join(row["text"] for row in rows), drawn_points(page, drawn)
    if not any(key_of(span["font"], drawing, code) in known["letters"] for span in trace for code, drawing, *_ in span["chars"]):
        known = known | {"letters": {}, "pieces": {}}
    if not RIGHT_TO_LEFT.search(whole) and not boxes and not known["letters"]:
        return False
    shapes = shapes_on(page, trace, is_persian(whole), known, called)
    renamed = []
    for row in rows if known["letters"] else []:
        found = shapes_in(row, shapes, known) if row["level"] else []
        if any(shape["letters"] != shape["name"] for shape in found):
            row["text"] = "".join(shape["letters"] for shape in found)
            renamed.append(id(row))
    texts = {}
    for row in rows:
        texts[row["block"]] = texts.get(row["block"], "") + row["text"]
    sides = {block: "".join(map(side, text)) for block, text in texts.items()}
    points = add_points(boxes, shapes)
    add_rials(rows, shapes)
    by_role = {font_of(shape) for line in shapes.values() for shape in line if shape.get("sign") and BRACKET.fullmatch(shape["name"])}
    digits = known["digits"] or arabic_digits(page.parent, [page.number], {key_of(span["font"], drawing, code) for span in trace for code, drawing, *_ in span["chars"]})
    has_arabic = any(RIGHT_TO_LEFT.search(row["text"]) for row in rows)
    beside_arabic = has_arabic and re.compile(rf"[^A-Za-z]*{BRACKET.pattern}[^A-Za-z]*", re.S)
    arabic = [
        row for row in rows if row["level"] and (
            RIGHT_TO_LEFT.search(row["text"]) or id(row) in renamed or (digits and ONLY_RANGE.fullmatch(row["text"]))
            or (beside_arabic and beside_arabic.fullmatch(row["text"]))
            or any(row["left"] < left < row["right"] and abs(row["base"] - base) < 0.3 * row["size"] for left, base in points)
        )
    ]
    for row in arabic:
        found = [shape for shape in shapes_in(row, shapes, known) if not shape["taken"]]
        if beside_arabic:
            mark_brackets(found, by_role)
        mostly_arabic = None if re.search(r"[^\W\d_]", row["text"]) else reads_from_right(row, rows)
        mostly_arabic = sides[row["block"]].count("r") >= sides[row["block"]].count("l") if mostly_arabic is None else mostly_arabic
        row["cells"], row["spots"] = cells_of(found, row["size"], mostly_arabic, known, row["cuts"], digits)
        for shape in found:
            shape["taken"] = True
    for row in rows:
        # A number inside an Arabic line can also be stored as a line of its own.
        found = [shape for shape in shapes_in(row, shapes, known) if shape["letters"].strip()] if row["level"] and "cells" not in row else []
        if found and all(shape["taken"] for shape in found):
            row["cells"], row["spots"] = [], []
    return sum(found.count("r") - found.count("l") for found in sides.values()) > 0
