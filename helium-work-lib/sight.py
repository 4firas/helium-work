"""Mends lines of a PDF with what is seen on the page, where the file lacks letters or has them wrong."""
import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from itertools import accumulate, pairwise, takewhile
from statistics import median

import tables
from arabic import LONE_RANGE, MIRRORED, RIGHT_TO_LEFT, THOUSANDS, key_of
from drawings import ALIKE

# A letter that the file has no name for. Outside of words it is mostly a bullet, a bracket or a sign in a formula.
UNKNOWN = re.compile("[^\\W\\d_]{2}\ufffd|\ufffd[^\\W\\d_]{2}|[\u0620-\u064a]\ufffd|\ufffd[\u0620-\u064a]")
LETTER = re.compile("[^\\W\\d_]|\ufffd")
# What a line has besides its letters: the marks of raised and lowered ones, the signs between its cells, and blanks.
BETWEEN = re.compile(r"[_^]\{?|\}|\s*\|\s|\s+")
# In the place of a letter that another has with it.
GONE = "\0"
LATIN = re.compile("[A-Za-z]")
SEPARATORS = ".,\u060c\u066b\u066c"
DOTS = SEPARATORS + "\u0660"
# A cell with a number in it, and a number whose thousands are set apart.
ONLY_NUMBER = re.compile(rf"([(\s-]*)([\d{SEPARATORS}_ ]*\d[\d{SEPARATORS}]*)([)%\u066a\s-]*)")
YEAR = re.compile("\u0662[.,]\u0662[\u0660-\u0669]")
# What Arabic digits look like to someone who expects Latin ones.
LIKE_DIGITS = str.maketrans("Oo\u0627IlhM7Vv9A", "\u0665\u0665\u0661\u0661\u0661\u0662\u0663\u0666\u0667\u0667\u0669\u0668")
LATIN_DIGITS = re.compile(rf"[()\s%\u066a\u0660-\u0669{SEPARATORS}Oo\u0627IlhM7Vv9A-]+")
MISSED_YEAR = re.compile(
    r"((?:\u064a\u0646\u0627\u064a\u0631|\u0641\u0628\u0631\u0627\u064a\u0631|\u0645\u0627\u0631\u0633|[\u0623\u0627\u0625]\u0628\u0631\u064a\u0644|\u0645\u0627\u064a\u0648|\u064a\u0648\u0646\u064a\u0648|\u064a\u0648\u0644\u064a\u0648|[\u0623\u0627]\u063a\u0633\u0637\u0633|\u0633\u0628\u062a\u0645\u0628\u0631"
    r"|[\u0623\u0627]\u0643\u062a\u0648\u0628\u0631|\u0646\u0648\u0641\u0645\u0628\u0631|\u062f\u064a\u0633\u0645\u0628\u0631|\u0633\u0646\u0629|\u0639\u0627\u0645) )\u0662[.,](?=\u0662[\u0660-\u0669](?!\d))"
)
GROUPED = re.compile(rf"\d{{1,3}}(?:[{SEPARATORS}]\d{{3}})+")
ARABIC_DIGIT = re.compile("[\u0660-\u0669]")
# A number, sometimes seen with a blank in it. Among Arabic digits sight also takes zeros for dots and separators for quotes.
# Blanks that belong to a number are kept as U+00A0 meanwhile.
PART = r"\d+(?:(?:[.,:/\u060c\u066b\u066c] ?|\)?\u00a0)\d+)*"
ARABIC_PART = r"\d+(?:(?: ?[.,\u066b\u066c\u2022'\u2018\u2019\"*]{1,3} ?|[:/\u060c] ?|\)?\u00a0)\d+)*"
# Several numbers side by side, with whatever signs are between them.
RUN = re.compile(r"(\d[\W\d_]*\d)(\+?)")


def units_of(part, whole):
    """What a run is made of: ranges that nothing touches, or if they stay `whole` in any case all, numbers, blanks and signs."""
    run = rf"{part}(?:\.?[-\u2010-\u2014]{part})+"
    return re.compile(rf"{run if whole else rf'(?<!\S){run}(?!\S)'}|{part}|\s+|.")


UNITS, LONE_UNITS, ARABIC_UNITS = units_of(PART, False), units_of(PART, True), units_of(ARABIC_PART, False)
PHONE = re.compile(
    "(?:\u0647\u0627\u062a\u0641|\u062a\u0644\u064a?\u0641\u0648\u0646|\u0641\u0627\u0643\u0633|\u062c\u0648\u0627\u0644|\u0646\u0642\u0627\u0644|\u0645\u0648\u0628\u0627\u064a\u0644|\u0648\u0627\u062a\u0633|\u0627\u062a\u0635|\u062a\u0648\u0627\u0635\u0644|\u0627\u0633\u062a\u0641\u0633\u0627\u0631|\u062d\u0633\u0627\u0628)\\S*(?:\\s+\\S+)?\\W*$"
)
# A telephone number that begins on the left, with the code of its country. Sight gives what stands before that at the end.
DIALLED = re.compile(r"(?<![\d.,])((?:[0\u0660]{2} ?)?[9\u0669][67\u0666\u0667]\d)(\)?)((?:[ -]?\d+){1,5})(?![\d.,])(\)?)( ?\+)?")
# Some years are printed with their digits apart.
APART = re.compile(r"(?<![\d.,] )(?<![\d.,])\d{1,3}(?: \d{1,3}){1,3}(?! ?[\d.,])")
# The time of an event comes after its date.
MOMENT = re.compile(r"\d+(?:[-/.]\d+)+ \d{1,2}:\d\d(?::\d\d)?")
# Chinese and Japanese put no spaces between words.
WORDS = re.compile("[\u3040-\u30ff\u3400-\u9fff]|[^\\W\u3040-\u30ff\u3400-\u9fff]+")


def mixes_digits_up(trace, known=()):
    """Whether a font calls neighbouring drawings the same digit. They are different ones then, and its letters are often wrong as well."""
    drawings = {}
    for span in trace:
        for code, drawing, *_ in span["chars"]:
            if drawing >= 0 and chr(code).isdecimal() and key_of(span["font"].split("+")[-1], drawing, code) not in known:
                drawings.setdefault((span["font"], code), set()).add(drawing)
    return any(b - a < 10 for same in drawings.values() for a, b in pairwise(sorted(same)))


def digits_in(text):
    return Counter(int(digit) for digit in re.findall(r"\d", text))


def letters_in(text):
    return "".join(re.findall(r"[^\W\d_]", text)).translate(ALIKE)


def unsigned(text):
    """Words without the signs around them, but with their vowel marks."""
    return " ".join(re.sub(r"[^\w\s\u064b-\u0652]", "", text).split())


def lacks_letters(typed, seen):
    """Whether a word has everything in it that the other has, in order, but for a few letters."""
    a, b = letters_in(typed), letters_in(seen)
    rest = iter(b)
    return 1 < len(a) < len(b) <= len(a) + 3 and all(letter in rest for letter in a)


def in_common(typed, seen):
    """How many letters of a line were seen in it, and then how many were seen at all, to tell the best of several looks."""
    a, b = letters_in(typed), letters_in(seen)
    return sum(block.size for block in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()), len(b)


def misread(typed, seen):
    """What is seen wrong lacks letters or is hardly like the file's text at all."""
    a, b = letters_in(typed), letters_in(seen)
    if lacks_names(typed):
        return in_common(typed, seen)[0] < 0.6 * len(a)
    return len(b) < 0.85 * len(a) or (len(a) > 3 and SequenceMatcher(None, a, b, autojunk=False).ratio() < 0.6)


def lacks_names(line):
    """Whether a line without Arabic has letters in it that the file has no name for. The first is mostly a bullet, and among Arabic it is an ornament."""
    return "\ufffd" in line[1:] and not RIGHT_TO_LEFT.search(line)


def filled(typed, seen):
    """A line without Arabic, with what was seen in the places of the letters that the file has no name for. The others are right as they are."""
    letters, before, words = [], {}, seen.replace("|", " ").split()
    for part, sign in zip(BETWEEN.split(typed), ["", *BETWEEN.findall(typed)]):
        before[len(letters)] = before.get(len(letters), "") + sign
        letters += part
    looks, starts = "".join(words), {*accumulate(map(len, words), initial=0)}
    for _, i, j, k, l in SequenceMatcher(None, letters, looks, autojunk=False).get_opcodes():
        unnamed = [n for n in range(i, j) if letters[n] == "\ufffd"]
        if not unnamed or k == l:
            continue
        if j - i == l - k:
            # A bullet can look like a letter.
            if j > 1 or before.get(1) != " " or not looks[k].isalnum():
                for n in unnamed:
                    letters[n] = looks[k + n - i]
            continue
        # What is known at either end stands for as many letters that were seen.
        first, last = unnamed[0], unnamed[-1] + 1
        k, l = k + first - i, l - j + last
        groups = [n for n in range(first, last) if n == first or before.get(n, "").endswith(" ")]
        found = "".join(" " * (n in starts and n > k) + looks[n] for n in range(k, l)).split()
        if found:
            letters[first:last] = GONE * (last - first)
            for n, word in zip(groups, found if len(found) == len(groups) else [" ".join(found)]):
                letters[n] = word
    text = "".join(before.get(n, "") + letter for n, letter in enumerate([*letters, ""]))
    return re.sub(rf"(?<!\|) *{GONE}", "", re.sub(rf"[_^](?:\{{{GONE}+\}}|{GONE})", GONE, text))


def words_in(text):
    """Words, with numbers and signs that stand side by side as one, because their order is easily misread among Arabic words."""
    words = []
    for word in text.split():
        if words and not LETTER.search(word) and not LETTER.search(words[-1]):
            words[-1] += " " + word
        else:
            words.append(word)
    return words


def readings(typed, seen):
    """A line as the file has it and as it was seen, word by word."""
    def likeness(word):
        return "".join(map(str, sorted(digits_in(word).elements()))) + letters_in(word) or word

    a, b, pairs = words_in(typed), words_in(seen), []
    for _, i, j, k, l in SequenceMatcher(None, [*map(likeness, a)], [*map(likeness, b)], autojunk=False).get_opcodes():
        pairs += zip(a[i:j], b[k:l]) if j - i == l - k else [(" ".join(a[i:j]), " ".join(b[k:l]))]
    return pairs


def more_reliable(pairs, many, gaps, digits_wrong, sure):
    """The line made up of the more reliable reading of each word. The file's own is exact, unless it lacks letters. On a page with `many`
    such words the others can be wrong as well, except the `sure` ones, which are often seen just like that. Numbers and foreign words are still
    right, unless digits are missing."""
    not_seen = " ".join(typed for typed, seen in pairs if not seen)
    typed_line, seen_line = (" ".join(side) for side in zip(*pairs))
    well_seen = in_common(typed_line, seen_line)[0] > 0.9 * len(letters_in(typed_line))
    if many and well_seen and RIGHT_TO_LEFT.search(not_seen) and not all(typed for typed, _ in pairs):
        # The two have different words in a different order.
        return " ".join(seen for _, seen in pairs if seen)
    words = []
    for typed, seen in pairs:
        a, b = digits_in(typed), digits_in(seen)
        if "\ufffd" in typed:
            better = seen
        elif not seen or (LATIN.search(seen) and not LATIN.search(typed)) or (RIGHT_TO_LEFT.search(typed) and not RIGHT_TO_LEFT.search(seen)):
            better = typed
        elif a or b:
            # Extra digits are no gain if they are a number from elsewhere in the line, seen wrong.
            better = seen if (many and a < b and not digits_in(not_seen)) or (digits_wrong and b) else typed
        else:
            doubtful = many and not (typed and all(word in sure for word in unsigned(typed).split()))
            better = seen if RIGHT_TO_LEFT.search(seen) and (doubtful or (gaps and lacks_letters(typed, seen))) else typed
        words.append(better or typed)
    return " ".join(word for word in words if word)


def only_in(lines, text):
    """The lines whose words the text mostly lacks."""
    def words_in(text):
        return WORDS.findall(re.sub(r"\d", lambda digit: str(int(digit[0])), text.lower()))

    known = set(words_in(text))
    return [line for line in lines if (words := words_in(line[0])) and sum(word in known for word in words) < 0.6 * len(words)]


def scripts_in(text):
    """The scripts of a text's letters. Arabic digits only count as their own if they stand among no Arabic letters."""
    found = {unicodedata.name(letter, "").split(" ")[0] for letter in set(text) if letter.isalpha() or "\u0660" <= letter <= "\u0669"}
    return found - {"ARABIC-INDIC"} if "ARABIC" in found else found


def trusted(lines, text):
    """Lines without mere guesses, as sight makes up words from the patterns in a picture, some of them in the letters of languages that the page's
    own `text` has none of. The numbers in a chart are often hardly sure."""
    usual, clear = scripts_in(text) | {"LATIN", "ARABIC"} if text else set(), [line for line in lines if line[6] > 0.4]
    usual |= {"ARABIC-INDIC"} if RIGHT_TO_LEFT.search(text) else set()
    return [
        line for line in lines
        if (line[6] > 0.4 or len(clear) > 0.7 * len(lines) or (clear and re.search(r"\d", line[0])))
        and (line[6] > 0.9 or not usual or scripts_in(line[0]) <= usual)
        and (not text or any(map(str.isalnum, line[0])))
    ]


def with_thousands(number):
    """A number whose thousands are set apart, with every sign as what it must be there, or nothing if that does not work out. The Arabic zero is a
    dot, so sight takes it for the sign between the thousands and the other way round. At the end it can even move to the front."""
    if number[0] in ".,":
        number = number[1:] + number[0]
    if len(number) % 4 == 0 or len(number) < 5 or not re.search("[\u0660-\u0669]", number) or re.fullmatch(rf"\d+[{SEPARATORS}]\d\d?", number):
        return ""
    apart = range(len(number) % 4, len(number), 4)
    if any(number[n] not in DOTS for n in apart) or any(number[n] in SEPARATORS and n not in apart and number[n] not in ".," for n in range(len(number))):
        return ""
    return "".join((sign if sign in SEPARATORS else "\u066c") if n in apart else ("\u0660" if sign in DOTS else sign) for n, sign in enumerate(number))


def cells_in(line):
    """A line seen across several cells of a table that only have numbers in them, as one for each."""
    text, left, top, right, bottom, words, *rest = line
    cells = [ONLY_NUMBER.fullmatch(word) for word, *_ in words]
    if len(cells) > 1 and all(cells) and sum(bool(GROUPED.fullmatch(cell[2])) for cell in cells) > 0.4 * len(cells):
        return [[word, a, top, b, bottom, [[word, a, b]], *rest] for word, a, b in words]
    cell = ONLY_NUMBER.fullmatch(text)
    numbers = GROUPED.findall(cell[2]) if cell else []
    if len(numbers) < 2 or cell[2].replace("_", "") != "".join(numbers):
        return [line]
    ends = [left + (right - left) * n / sum(map(len, numbers)) for n in accumulate(map(len, numbers), initial=0)]
    return [[number, a, top, b, bottom, [[number, a, b]], *rest] for number, (a, b) in zip(numbers, pairwise(ends))]


def digits_mended(line):
    """A line with letters in it that must be Arabic digits, or with a year whose zero was taken for a point."""
    text, *place, words, sure, tilt, turn = line
    digits, signs = (len(re.findall(kind, text)) for kind in ("[\u0660-\u0669]", r"[^\W_]"))
    if digits and 2 * digits >= signs > digits and LATIN_DIGITS.fullmatch(text):
        return [text.translate(LIKE_DIGITS), *place, [[word.translate(LIKE_DIGITS), a, b] for word, a, b in words], sure, tilt, turn]
    return [MISSED_YEAR.sub("\\1\u0662\u0660", text), *place, words, sure, tilt, turn]


def mend_numbers(lines):
    """Lines seen on a page, with the numbers in its tables as they must be if their thousands are set apart."""
    lines = [*map(digits_mended, lines)]
    if sum(bool((cell := ONLY_NUMBER.fullmatch(line[0])) and GROUPED.fullmatch(cell[2])) for line in lines) < 5:
        return lines
    lines = [cell for line in lines for cell in cells_in(line)]
    cells = [ONLY_NUMBER.fullmatch(line[0]) for line in lines]
    decimals = any(cell and re.fullmatch(rf"\d+[{SEPARATORS}]\d\d", cell[2]) and not YEAR.fullmatch(cell[2]) for cell in cells)
    mended = []
    for line, cell in zip(lines, cells):
        year = cell and YEAR.fullmatch(cell[2]) and not decimals
        number = "\u0662\u0660\u0662" + cell[2][-1] if year else with_thousands(cell[2]) if cell else ""
        text = cell[1] + number + cell[3] if number else line[0]
        mended.append([text, *line[1:5], [[text, line[1], line[3]]], *line[6:]] if number else line)
    return mended


def is_phone_number(run, before, alone):
    """Whether numbers side by side are the groups of a single one, which goes from left to right in any language, unless its digits are Arabic."""
    groups = re.findall(PART, run)
    digits = sum(map(len, groups))
    if ARABIC_DIGIT.search(run):
        return False
    if PHONE.search(before):
        return min(map(len, groups)) < 7
    plain = all(map(str.isdigit, groups)) and not re.search(r"[^\d\s-]", run)
    return alone and plain and len(groups) < 5 and 7 <= digits <= 15 and not all(re.fullmatch("(?:19|20)..", group) for group in groups)


def goes_from_right(lines):
    """Whether most letters in some lines belong to words that are written from right to left. Without any letter there is no telling."""
    whole = " ".join(line[0] for line in lines)
    return len(RIGHT_TO_LEFT.findall(whole)) > len(LATIN.findall(whole)) if LETTER.search(whole) else None


def held(found):
    return found[0].replace(" ", "\u00a0")


def hold_together(text):
    """A text with U+00A0 for the blanks that belong to a number. Telephone numbers get back what sight gives at their end."""
    def dialled(found):
        code, bracket, number, other, plus = found.groups()
        known = bracket or plus or code[0] in "0\u0660" or PHONE.search(text[:found.start()])
        if not known or not 7 <= len(re.findall(r"\d", number)) <= 9:
            return found[0]
        sign = "" if not plus else "+\u2060" if " " in plus else "+"
        return f"{sign}{'(' if bracket else ''}{code}{bracket}{number}".replace(" ", "\u00a0") + ("" if bracket else other)

    text = re.sub(THOUSANDS, held, DIALLED.sub(dialled, text))
    return APART.sub(lambda found: held(found) if 1900 <= int(found[0].replace(" ", "")) < 2100 else found[0], text)


def turn_numbers(text, from_right):
    """A line as sight gives it, with numbers side by side in the order in which one reads them. Blanks within what runs from the left as a whole
    become U+00A0, and those that go U+2060."""
    letters = "".join(LETTER.findall(text))
    # A Latin range alone stays as it is drawn, until all on the page are seen (`rising`).
    if LATIN.search(letters) and not RIGHT_TO_LEFT.search(letters) or not (from_right or RIGHT_TO_LEFT.search(text)) or LONE_RANGE.fullmatch(text):
        return text
    text = hold_together(re.sub(r"(?<=\d )[xX](?= \d)", "\u00d7", text))

    def turned(found):
        run, before, after = found[1], text[:found.start()], text[found.end():]
        beside = LETTER.findall(before)[-1:] + LETTER.findall(after)[:1]
        if LATIN.search("".join(beside)):
            return found[0]
        signs = run + re.sub(r"\+$", "", before).rstrip()[-1:] + after.lstrip()[:1]
        formula = re.search(r"[=+<>\u00d7\u00f7]|\d\*\d", signs) and not ARABIC_DIGIT.search(run)
        numbers = [int(number) for number in re.findall(r"\d+", run)]
        # The year comes last in dates and in the numbers of laws, so those are the right way round.
        dated = re.fullmatch(r"\d{1,4}(?: ?/ ?\d+)+", run) and 1900 < numbers[-1] < 2100 and not 1900 < numbers[0] < 2100
        if formula or dated or MOMENT.fullmatch(run) or is_phone_number(run, before, not letters):
            return held(found)
        # In lines without a letter a range of Latin digits is the right way round, even if something touches it.
        kind = ARABIC_UNITS if ARABIC_DIGIT.search(run) else UNITS if letters else LONE_UNITS
        units = [unit[0] for unit in takewhile(lambda unit: unit.start() < found.end(1), kind.finditer(text, found.start()))]
        units = [unit if "\u00a0" in unit else unit.translate(MIRRORED) for unit in reversed(units)]
        run = "".join(re.sub(r"(?<=\d) (?=[^\w\s-])|(?<=[^\w\s-]) (?=\d)", "\u2060", unit) for unit in units)
        # A telephone number begins with its plus.
        return found[2] + run if " " in found[1] else run + found[2]

    return re.sub(rf"(?<!\S)({PART})\.([-\u2010-\u2014]{PART})(?!\S)", r"\1\2.", RUN.sub(turned, text))


def as_displayed(parts, from_right):
    """The numbers of a line's `parts` from left to right. In a line that is read `from_right` foreign words and the numbers after them still run
    from the left, and in others Arabic words run from the right."""
    kinds = "".join("r" if RIGHT_TO_LEFT.search(part) else "l" if LETTER.search(part) else "n" if re.search(r"\d", part) else "o" for part in parts)
    runs = [range(*run.span()) for run in re.finditer("l(?:[lno]*[ln])?|." if from_right else "r(?:[rno]*[rn])?|.", kinds)]
    return [n for run in reversed(runs) for n in run] if from_right else [n for run in runs for n in reversed(run)]


def numbers_in_order(lines, from_right=False):
    """Lines as sight gives them, but with numbers side by side in the order in which one reads them. Among Arabic, sight lists them as they stand on
    the screen, from left to right, though not within a range that nothing touches. It also puts a full stop after such a range in its middle. Lines
    without a letter go by whether the page is read `from_right`."""
    found = []
    for line in lines:
        text = turn_numbers(line[0], from_right)
        # What is held together runs from the left.
        parts = [part.split("\u00a0") for part in re.split(r"[^\S\u00a0]+", text)]
        turned, letter = text != line[0], LETTER.search(text)
        mixed = RIGHT_TO_LEFT.search(text) and re.search(r"[^\W_]", RIGHT_TO_LEFT.sub("", text))
        if not (turned or mixed) or sum(len(word.split("\u2060")) for part in parts for word in part) != len(line[5]):
            found.append([re.sub("\u2060", "", text).replace("\u00a0", " "), *line[1:]])
            continue
        # The places that sight gives are right, but not which word of a line in two directions has which of them.
        places, words = iter(sorted(place[1:] for place in line[5])), {}
        begins_right = RIGHT_TO_LEFT.match(letter[0]) or line[5][0][1] > line[5][-1][1] if letter else turned
        for n in as_displayed([" ".join(part) for part in parts], begins_right):
            own = [[next(places) for _ in word.split("\u2060")] for word in parts[n]]
            words[n] = [[word.replace("\u2060", ""), spots[0][0], max(right for _, right in spots)] for word, spots in zip(parts[n], own)]
        words = [word for n in range(len(parts)) for word in words[n]]
        found.append([" ".join(word for word, *_ in words), *line[1:5], words, *line[6:]])
    return found


def rest_in_order(looks, usual=False):
    """The lines from several looks at a page, of which those with letters are in order. Which way the numbers go where a look saw nothing else is known
    from the others, or if there are no letters at all from what is `usual`."""
    known = goes_from_right([line for lines in looks for line in lines])
    from_right = usual if known is None else known
    return [numbers_in_order(lines, from_right) if goes_from_right(lines) is None else lines for lines in looks]


def is_short(text):
    """Whether this can be a cell of a table rather than a line of plain text."""
    return len(text.split()) < 5 and len(text) < 40


def halves(lines, tilt):
    """Lines on the two sides of a gap from top to bottom, if what stands there has nothing to do with each other, as on two pages side by side.
    The cells of a table stand at the same heights."""
    def middle(line):
        return (line[2] + line[4]) / 2 - tilt * (line[1] + line[3]) / 2

    edge, gaps = 0, []
    for line in sorted(lines, key=lambda line: line[1]):
        gaps.append((line[1] - edge, line[1])) if 0.3 < (line[1] + edge) / 2 < 0.7 else None
        edge = max(edge, line[3])
    width, start = max(gaps, default=(0, 0))
    sides = [line for line in lines if line[1] < start], [line for line in lines if line[1] >= start]
    few, many = sorted(sides, key=len)
    if width < 0.015 or len(few) < 8:
        return [lines]
    level = sum(any(abs(middle(line) - middle(other)) < 0.25 * (line[4] - line[2]) for other in many) for line in few)
    return [lines] if level > 0.6 * len(few) else sides


def side_by_side(lines, tilt):
    """Lines seen at one height as rows, from top to bottom. A scan can be tilted."""
    rows = []
    for line in sorted(lines, key=lambda line: line[2] + line[4]):
        _, left, top, right, bottom, *_ = line
        middle, size = (top + bottom) / 2 - tilt * (left + right) / 2, bottom - top
        for row in reversed(rows[-6:]):
            apart = all(tables.shared((left, right), spot) < 0.2 * min(right - left, spot[1] - spot[0]) for spot in row["spots"])
            if apart and abs(middle - row["base"]) < 0.5 * min(size, row["size"]):
                row["lines"].append(line)
                row["spots"].append((left, right))
                break
        else:
            rows.append({"lines": [line], "spots": [(left, right)], "base": middle, "size": size})
    return sorted(rows, key=lambda row: row["base"])


def in_rows(lines):
    """The text of lines as they were seen, but with the cells of a table side by side. Columns of plain text stay one below the other."""
    if not lines:
        return []
    whole = " ".join(line[0] for line in lines)
    order = -1 if len(RIGHT_TO_LEFT.findall(whole)) > len(LATIN.findall(whole)) else 1
    # Text that runs up or down the side belongs to no row.
    level = [line for line in lines if abs(line[7]) < 0.5]
    tilt, blocks = median(line[7] for line in level or lines), []
    for half in halves(level, tilt) if level else []:
        last, between = None, []
        for row in side_by_side(half, tilt):
            if len(row["lines"]) < 2:
                between.append(row)
                continue
            if last and len(between) < 3 and row["base"] - last[-1]["base"] < 3 * (len(between) + 1) * row["size"]:
                last += [*between, row]
            else:
                last = [row]
                blocks.append(last)
            between = []
    table_of = {}
    for block in blocks:
        cells = [line[0] for row in block for line in row["lines"] if len(row["lines"]) > 1]
        if sum(map(is_short, cells)) > 0.5 * len(cells):
            for row in block:
                found = sorted(zip(row["spots"], row["lines"]), key=lambda pair: pair[0][::order], reverse=order < 0)
                row.update(cells=[line[0] for _, line in found], spots=[spot[::order] if order > 0 else (-spot[1], -spot[0]) for spot, _ in found])
                row.update(left=min(row["spots"])[0], right=max(spot[1] for spot in row["spots"]))
                table_of.update((id(line), block) for _, line in found)
            tables.keep_blanks(block)
    # A table goes before the first line that stands below it, but its cells were seen in any order.
    texts, level = [((n, 1), line[0]) for n, line in enumerate(lines) if id(line) not in table_of], {*map(id, level)}
    for block in {id(block): block for block in table_of.values()}.values():
        left, right = min(row["left"] for row in block), max(row["right"] for row in block)
        beside = [(n, line) for n, line in enumerate(lines) if id(line) in level and id(line) not in table_of and tables.shared((left, right), (line[1], line[3])) > 0]
        above = max((n for n, line in beside if line[2] < block[0]["lines"][0][2]), default=None)
        below = min((n for n, line in beside if line[2] >= block[0]["lines"][0][2]), default=None)
        first = min(n for n, line in enumerate(lines) if table_of.get(id(line)) is block)
        place = (below, 0) if below is not None else (above, 2) if above is not None else (first, 1)
        texts += [((*place, block[0]["base"], n), " | ".join(row["cells"])) for n, row in enumerate(block)]
    return [text for _, text in sorted(texts, key=lambda found: found[0])]


def mend(page, trace, rows, looks, from_right, known):
    """`looks` has the lines seen on the page, at first and then twice close up: their text, then their edges as shares of the page's size.
    Returns the `places` to look at more closely, the Arabic `words` that could be compared, each with whether it was seen just as the file has it,
    how many of them are `lacking` letters without a sign of it, and whether any line was `mended`."""
    width, height = page.rect.width, page.rect.height
    order = -1 if from_right else 1
    rows = [row | {"in": row, "views": [], "middle": row["base"] - 0.3 * row["size"], "text": " | ".join(row["cells"][::order])} for row in rows if row["level"]]
    rows = [row for row in rows if re.search(r"\w", row["text"])]
    # Where the file has hardly a letter to compare with, a mere guess would go unnoticed.
    bare, whole = {n for n, row in enumerate(rows) if lacks_names(row["text"]) and len(letters_in(row["text"])) < 4}, "\n".join(row["text"] for row in rows)
    for look, seen in enumerate(looks):
        found, clear = {}, {id(line) for line in trusted(seen, whole) if scripts_in(line[0]) <= scripts_in(whole) | {"LATIN", "GREEK"}} if bare else ()
        for line in seen:
            text, left, top, right, bottom, words, *_ = line
            left, top, right, bottom = left * width, top * height, right * width, bottom * height
            here = [n for n, row in enumerate(rows) if top < row["middle"] < bottom and min(right, row["right"]) - max(left, row["left"]) > row["size"]]
            here = [n for n in here if n not in bare or id(line) in clear]
            nearest = min(here, key=lambda n: abs(rows[n]["middle"] - (top + bottom) / 2), default=None)
            level = [n for n in here if abs(rows[n]["middle"] - rows[nearest]["middle"]) < 0.5 * rows[nearest]["size"]]
            if look == 0 and len(level) == 1:
                found.setdefault(nearest, []).append((left, text))
                continue
            # Lines side by side can be seen as one, and close up the ends of others come into view, so then each word goes where it stands.
            for n in level:
                near, size = rows[n], 0.3 * rows[n]["size"]
                inside = [(a, word) for word, a, b in words if near["left"] - size < (a + b) / 2 * width < near["right"] + size]
                if inside:
                    found.setdefault(n, []).append((min(inside)[0] * width, " ".join(word for _, word in inside)))
        for n, lines in found.items():
            rows[n]["views"].append(" | ".join(text for _, text in sorted(lines)[::order]))
    for row in rows:
        row["seen"] = max(row["views"], key=lambda view: in_common(row["text"], view), default="")
        row["pairs"] = [] if misread(row["text"], row["seen"]) else readings(row["text"], row["seen"])

    unknown = [row for row in rows if UNKNOWN.search(row["text"]) or lacks_names(row["text"])]
    numbers = [row for row in rows if row["pairs"] and digits_in(row["text"])] if mixes_digits_up(trace, known["letters"]) else []
    digits_wrong = sum(digits_in(row["text"]) != digits_in(row["seen"]) for row in numbers) > 0.5 * len(numbers)
    many = digits_wrong or sum(bool(UNKNOWN.search(row["text"])) for row in unknown) > 0.3 * len(rows)
    words = [pair for row in rows for pair in row["pairs"] if RIGHT_TO_LEFT.search(pair[0]) and "\ufffd" not in pair[0]]
    lacking = sum(lacks_letters(*pair) for pair in words)
    gaps = lacking > max(1, 0.01 * len(words))
    missed = []
    for row in rows if many or gaps else unknown:
        if row["pairs"] and lacks_names(row["text"]) and not digits_wrong:
            row["in"]["cells"] = filled(row["text"], row["seen"]).split(" | ")[::order]
        elif row["pairs"]:
            row["in"]["cells"] = more_reliable(row["pairs"], many, gaps, digits_wrong, known["sure"]).split(" | ")[::order]
        elif many or row in unknown:
            missed.append((row["left"] / width - 0.01, (row["base"] - 1.4 * row["size"]) / height, row["right"] / width + 0.01, (row["base"] + 0.7 * row["size"]) / height))
            if digits_wrong:
                row["in"]["cells"] = [re.sub(r"\d", "\ufffd", cell) for cell in row["cells"]]
    compared = [(unsigned(typed), unsigned(typed) == unsigned(seen)) for typed, seen in words]
    return {"places": missed, "words": compared, "lacking": lacking, "mended": bool(many or gaps or unknown)}
