"""What the drawings in a PDF's fonts stand for. Many Arabic files name them wrongly or not at all, but a drawing is the same letter wherever it is
used. So what is seen in the places where it stands tells which letter it is, by vote over the whole file."""
import math
import re
import unicodedata
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from itertools import accumulate, pairwise

from arabic import MIRRORED, NUMBER, RIGHT_TO_LEFT, TOUCH, UNLEARNED, pair_key

LATIN = re.compile("[A-Za-z]")
MARKS = re.compile("[\u0640\u064b-\u0652\u0670\u200b\u200e\u200f]")
# Stands for the part of a letter that is drawn in several pieces, and is left out of the text in the end.
PIECE = "\u0640"
# Letters that are easily taken for each other: alif with and without hamza, final yeh and heh, the seats of hamza, and Persian twins.
ALIKE = str.maketrans(
    "\u0623\u0625\u0622\u0671\u0649\u06cc\u0629\u06c0\u06be\u06c1\u0624\u0626\u06a9", "\u0627\u0627\u0627\u0627\u064a\u064a\u0647\u0647\u0647\u0647\u0648\u064a\u0643"
)
ALEFS = str.maketrans("\u0623\u0625\u0622", "\u0627\u0627\u0627")
HAMZA = "\u0621\u0622\u0623\u0624\u0625\u0626"
# Fonts draw these two as one letter.
LAM_ALEF = ["\u0644\u0627", "\u0644\u0622", "\u0644\u0623", "\u0644\u0625"]
LATIN_ALIKE = str.maketrans("l1|0", "iiio")
BRACKETS = "()[]{}<>\u00ab\u00bb"
# Latin and Arabic letters, digits and signs. Sight reads others as whatever looks most like them, so the file's own names for those stand.
SURE_TO_SEE = re.compile("[\u0000-\u024f\u060c\u061b\u061f\u0621-\u0652\u0660-\u066c\u2010-\u2044\u20a0-\u20cf]+")
MOST_LETTERS = 4


def drawing_of(key):
    """The drawings in a key without what the file calls them."""
    return re.sub(r"(?s)( -?\d+) .[^+]*?(?= \+ |$)", r"\1", key)


def is_unnamed(name):
    return not name or "\ufffd" in name


def bare(letters):
    return MARKS.sub("", letters).strip()


def differ(name, letters):
    """Whether these are other letters or numbers, and not only another way to write the same, or one that looks like it."""
    def plain(text):
        text = unicodedata.normalize("NFKC", bare(text)).translate(ALIKE).lower()
        return re.sub(r"\d", lambda digit: str(int(digit[0])), re.sub(r"[^\w\ufffd]", "", text)).translate(LATIN_ALIKE)

    return plain(name) != plain(letters)


def replaces(key, name, best, times, share, misnamed):
    """Whether what was seen counts more than what the file calls a drawing. Names are mostly exact, while sight can take one letter for another
    each time, so if the file is not `misnamed` as a whole that only goes for missing names, letters drawn in parts, joined ones that are named after
    one of them, and the hamza on an alif."""
    if is_unnamed(name) or (" + " in key and best):
        return True
    if not SURE_TO_SEE.fullmatch(name):
        return False
    if RIGHT_TO_LEFT.match(name) and name in best and len(name) < len(best):
        return times > 1 and share > 0.7
    if name.translate(ALEFS) == best.translate(ALEFS):
        # Lam and alif as one drawing are more often misnamed, and easier to see.
        return times > (1 if name in LAM_ALEF else 2) and share > 0.9
    if not re.search(r"\w", name):
        # A degree sign looks like an o, and a sign for times like an x.
        return misnamed and ((name in BRACKETS and best in BRACKETS) or bool(re.search("[\u0621-\u064a\u0660-\u0669]", best)))
    return misnamed and (differ(name, best) or (name.isdecimal() and best.isdecimal()))


def words_on(shapes, blanks):
    """The words of a page as they stand: drawings on one line without a space between them, each word from left to right."""
    words = []
    for line in shapes.values():
        word = []
        for shape in sorted(line, key=lambda shape: shape["left"] + shape["right"]):
            blank = shape["key"] in blanks
            if word and shape["key"] == word[-1]["key"] and shape["left"] - word[-1]["left"] < 0.1 * shape["size"]:
                # Bold is sometimes made by printing a letter more than once.
                continue
            if word and (blank or shape["left"] - word[-1]["right"] > TOUCH * shape["size"]):
                words.append(word)
                word = []
            if not blank and shape["right"] - shape["left"] >= 0.01:
                word.append(shape)
        words += [word] if word else []
    return words


def spells(word, text):
    """Whether drawings can stand for just these letters, as far as the file has names for them."""
    names = [bare(shape["letters"]) for shape in word]
    return len(names) == len(text) and all(is_unnamed(name) or name == letter for name, letter in zip(names, text))


def suits(word, text):
    """Whether a word can be what was seen, as far as the file has names for its drawings."""
    names = {name for shape in word if not is_unnamed(name := bare(shape["letters"]))}
    return spells(word, text) if LATIN.search(text) else sum(name in text for name in names) >= 0.7 * len(names)


def by_order(words, parts):
    """In an Arabic line with Latin words in it many words are seen in the wrong places. But if as many words were seen as the line has, and all those
    that it has names for are the same, their order tells which is which. `words` go from left to right, and the seen `parts` as they are read."""
    order, run = [], []
    for text, *_ in parts:
        if LATIN.search(text) or (run and NUMBER.fullmatch(text)):
            run.append(text)
        else:
            order, run = [text, *run, *order], []
    pairs = [*zip(words, map(bare, run + order))]
    agree = len(run + order) == len(words) and all(suits(word, text) for word, text in pairs)
    return [(word, text) if LATIN.search(text) else in_order(word, text, True) for word, text in pairs] if agree else []


def in_order(word, text, among_arabic):
    """A word's drawings and the letters seen there, both in the order in which they were written, or nothing if that is hard to tell. Brackets
    are given as they look, and among Arabic that is the other way round."""
    before, core, after = re.fullmatch(r"(\W*)(.*?)(\W*)", text).groups()
    if re.fullmatch("[^\\W\\d_]+", core) and RIGHT_TO_LEFT.match(core):
        return word[::-1], text.translate(MIRRORED)
    number = NUMBER.fullmatch(core)
    if number and among_arabic:
        return word[::-1], (before + core[::-1] + after).translate(MIRRORED)
    return None if RIGHT_TO_LEFT.search(text) else (word, text)


def matches(page, shapes, blanks, seen):
    """Pairs each word that stands on the page with what was seen just there."""
    width, height, words, found = page.rect.width, page.rect.height, defaultdict(list), []
    for word in words_on(shapes, blanks):
        letters = [shape for shape in word if shape["letters"] != PIECE]
        if letters:
            words[round(word[0]["base"] / 20)].append((word[0]["left"], word[-1]["right"], word[0]["base"] - 0.3 * word[0]["size"], letters))
    for line, start, top, end, bottom, parts, *_ in seen:
        top, bottom, among_arabic = top * height, bottom * height, bool(RIGHT_TO_LEFT.search(line))
        near = [word for band in range(int(top // 20), int(bottom // 20) + 3) for word in words[band] if top < word[2] < bottom]
        mixed, pairs = among_arabic and LATIN.search(line), []
        if mixed:
            here = sorted((word for word in near if start * width < (word[0] + word[1]) / 2 < end * width), key=lambda word: word[0])
            pairs = by_order([letters for *_, letters in here], parts)
        for text, left, right in [] if pairs else parts:
            left, right = left * width, right * width
            here = [letters for a, b, _, letters in near if min(right, b) - max(left, a) > 0.7 * (max(right, b) - min(left, a))]
            if len(here) == 1 and (not mixed or suits(here[0], bare(text))):
                pairs.append(in_order(here[0], bare(text), among_arabic))
        found += [(tuple(shape["key"] for shape in word), text) for word, text in filter(None, pairs) if text]
    return found


def spaces_seen(page, shapes, blanks, letters, seen):
    """Small gaps between two letters without a blank there, each with whether a space was seen in it, as `(first, second), gap, space`. In some
    fonts letters stand further apart within a word than others do between two words."""
    width, height, found = page.rect.width, page.rect.height, []
    for text, left, top, right, bottom, *_ in seen:
        if not RIGHT_TO_LEFT.search(text):
            continue
        near = [shape for base in range(int(top * height), int(bottom * height) + 2) for shape in shapes.get(base, [])]
        line = [shape for shape in near if left * width - 1 < (shape["left"] + shape["right"]) / 2 < right * width + 1 and shape["right"] - shape["left"] >= 0.01]
        line.sort(key=lambda shape: -shape["left"] - shape["right"])
        gaps = [(first["left"] - second["right"]) / first["size"] for first, second in pairwise(line)]
        if not any(0.03 < gap < 0.3 for gap in gaps):
            continue
        typed, ends = "", []
        for shape in line:
            typed += "" if shape["key"] in blanks else bare(letters.get(shape["key"], shape["letters"])).translate(ALIKE)
            ends.append(len(typed))
        words = [bare(word).translate(ALIKE) for word in text.split()]
        breaks = {*accumulate(map(len, words))}
        place = {a + n: b + n for a, b, size in SequenceMatcher(None, typed, "".join(words), autojunk=False).get_matching_blocks() for n in range(size)}
        for first, second, after, gap, end in zip(line, line[1:], [*line[2:], None], gaps, ends):
            if 0.03 < gap < 0.3 and end in place and place.get(end - 1) == place[end] - 1 and not {first["key"], second["key"]} & blanks:
                found.append((first["key"], pair_key(second, after), gap, place[end] in breaks))
    return found


def learn_gaps(spaces):
    """How far apart letters stand at least if they are in different words: mostly the `gap`, and for some pairs of drawings their `limits`."""
    by_pair, limits = defaultdict(lambda: ([], [])), defaultdict(dict)
    # Files that store a blank between all words show none of this, and what looks like a gap there is a word that was spread a little.
    usual = min((n / 100 for n in range(20, 5, -1)), key=lambda limit: sum((gap > limit) != space for _, _, gap, space in spaces))
    for first, second, gap, space in spaces:
        by_pair[first, second][space].append(gap)
    for (first, second), (within, between) in by_pair.items():
        if len(within) > 2 * len(between):
            limit = max(usual, max(within) + 0.02)
        elif len(between) > 2 * len(within):
            limit = min(usual, min(between) - 0.02)
        else:
            limit = (sum(within) / len(within) + sum(between) / len(between)) / 2
        if limit != usual:
            limits[first][second] = round(limit, 3)
    return {"gap": usual, "limits": limits}


class Votes:
    """How often each drawing stood for what, and before any votes what its name suggests. If `strict`, a drawing that mostly stood for one thing
    counts as always standing for it, so that the odd words must find another way to be right."""

    def __init__(self, names, found=(), strict=False):
        self.names, self.found, self.own = names, defaultdict(Counter), defaultdict(lambda: defaultdict(Counter))
        for word, key, letters, times in found:
            self.found[key][letters] += times
            self.own[word][key][letters] += times
        self.most = {}
        for key, votes in self.found.items() if strict else ():
            (best, times), *_ = votes.most_common(1)
            if times > 0.75 * votes.total():
                self.most[key] = best
        self.total = {key: votes.total() for key, votes in self.found.items()}
        self.several = {key: max((times for letters, times in votes.items() if len(letters) > 1), default=0) for key, votes in self.found.items()}
        self.costs = {}

    def cost(self, key, letters, own):
        """How unlikely it is that a drawing stands for these letters. What a word itself has said about that is no proof for it."""
        if own or (key, letters) not in self.costs:
            name = self.names[key]
            if letters == name:
                likely = 0.6
            elif len(letters) > 1 and letters[0] == name[:1]:
                likely = 0.02 ** (len(letters) - 1)
            elif len(letters) > 1 and letters not in LAM_ALEF:
                likely = 0.0075 * 0.03 ** (len(letters) - 1)
            else:
                likely = 0.0075 if letters else 0.02
            times = 0 if letters != self.most.get(key, letters) else self.found[key][letters] - (own[letters] if own else 0)
            total = self.total.get(key, 0) - (own.total() if own else 0)
            cost = -math.log((times + 2 * likely) / (total + 2))
            if own:
                return cost
            self.costs[key, letters] = cost
        return self.costs[key, letters]

    def least(self, key, several, own):
        """No drawing can cost less than this with no letter at all, or with `several`."""
        name, votes = self.names[key], self.found.get(key, {})
        likely = 0.6 if (len(name) > 1 if several else not name) else 0.02
        times = self.several.get(key, 0) if several else votes.get("", 0)
        return -math.log((times + 2 * likely) / (self.total.get(key, 0) - (own.total() if own else 0) + 2))

    def one_each(self, keys, text, own):
        """Whether it is certainly best to give each drawing one letter. Any other way leaves one without and gives another several."""
        if len(keys) != len(text):
            return False
        others = sum(min(self.least(key, several, own.get(key)) for key in keys) for several in (False, True))
        return sum(self.cost(key, letter, own.get(key)) for key, letter in zip(keys, text)) < others

    def share_out(self, keys, text):
        """The letters of a word given to its drawings in the likeliest way, and how badly that fits what other words say about them."""
        own = self.own.get(core(text), {})
        best = [None] * len(text) + [(0.0, tuple(text))] if self.one_each(keys, text, own) else [(0.0, ())] + [None] * len(text)
        for key in keys if best[0] else ():
            after = [None] * (len(text) + 1)
            for at, so_far in enumerate(best):
                for end in range(at, min(at + MOST_LETTERS, len(text)) + 1) if so_far else ():
                    cost = so_far[0] + self.cost(key, text[at:end], own.get(key))
                    if after[end] is None or cost < after[end][0]:
                        after[end] = (cost, (*so_far[1], text[at:end]))
            best = after
        if not best[-1]:
            return (), math.inf
        letters = best[-1][1]
        known = [self.cost(key, part, own.get(key)) for key, part in zip(keys, letters) if self.total.get(key, 0) > (own[key].total() if key in own else 0)]
        return letters, sum(known) / len(known) if known else 0


def core(text):
    """A word without the signs around it."""
    return re.sub(r"\W", "", text)


def vote(words, names, rounds=5):
    """Every word votes on what its drawings are, each time with what the last round taught. Words that the file has right go first."""
    right = [(keys, text, times) for (keys, text), times in words.items() if "".join(names[key] for key in keys) == text]
    votes = Votes(names, [(core(text), key, names[key], times) for keys, text, times in right for key in keys])
    for turn in range(rounds):
        found, shared = [], []
        for (keys, text), times in words.items():
            letters, unlikely = votes.share_out(keys, text)
            # Once most letters are known, a word that does not fit was seen wrong.
            if letters and (turn < 2 or unlikely < 3):
                shared.append((keys, letters, times))
                found += [(core(text), key, part, times) for key, part in zip(keys, letters)]
        votes = Votes(names, found, strict=0 < turn < rounds - 1)
    return votes, shared


def settle(votes, shared, names):
    """What most looks agree on for each drawing. One look alone can be wrong, so it only counts if the rest of its word fits, and against the
    file's own name only if many of those are wrong."""
    first = {key: found.most_common(1)[0] for key, found in votes.found.items()}
    settled = {key: best for key, (best, times) in first.items() if times > max(1, 0.5 * votes.total[key])}
    named = [key for key in settled if not is_unnamed(names[key]) and SURE_TO_SEE.fullmatch(names[key])]
    wrong = [key for key in named if differ(names[key], settled[key])]
    misnamed = len(wrong) > 0.05 * len(named) and sum(votes.total[key] for key in wrong) > 0.003 * sum(votes.total[key] for key in named)
    fitting = set()
    for keys, parts, _ in shared:
        odd = [key for key, part in zip(keys, parts) if part != settled.get(key, names[key])]
        if len(odd) == 1 < len(keys):
            fitting.add(odd[0])
        elif all(len(part) == 1 for part in parts):
            fitting.update(key for key in odd if is_unnamed(names[key]))
    for key, (best, times) in first.items():
        if key not in settled and key in fitting and best and times == votes.total[key] and (is_unnamed(names[key]) or (misnamed and differ(names[key], best))):
            settled[key] = best
    share = {key: times / votes.total[key] for key, (_, times) in first.items()}
    return {key: best or PIECE for key, best in settled.items() if replaces(key, names[key], best, first[key][1], share[key], misnamed)}


def has_odd_part(key):
    """Whether a letter is drawn with a part apart from it that is no hamza. What the file calls that can be wrong."""
    return " + " in key and key[-1] not in HAMZA


def is_odd(key, name):
    """Whether only a look can tell what a drawing stands for."""
    return "\ufffd" in name or has_odd_part(key)


def parts_count(votes, names):
    """Whether the names of such parts add to the text."""
    shares = Counter()
    for key, found in votes.found.items():
        if has_odd_part(key):
            shares[found.most_common(1)[0][0] == names[key]] += votes.total[key]
    return shares[True] >= shares[False]


def borrow(letters, names):
    """Letters for drawings without a name that were not seen often enough. Another part of the file can have a name for them, and a family's
    fonts mostly have the same drawings in the same places."""
    by_drawing, families = defaultdict(set), defaultdict(dict)
    for key, name in names.items():
        if key in letters or not is_unnamed(name):
            by_drawing[drawing_of(key)].add(letters.get(key, name))
    for drawing, found in by_drawing.items():
        font, _, place = drawing.rpartition(" ")
        if len(found) == 1 and " + " not in drawing:
            families[re.split("[-,]", font)[0]].setdefault(font, {})[place] = min(found)
    borrowed = {}
    for key, name in names.items():
        drawing = drawing_of(key)
        font, _, place = drawing.rpartition(" ")
        if key in letters or not is_unnamed(name):
            continue
        if len(by_drawing[drawing]) == 1:
            borrowed[key] = min(by_drawing[drawing])
        else:
            family = families.get(re.split("[-,]", font)[0], {})
            own = family.get(font, {})
            for other in family.values():
                both = own.keys() & other.keys()
                if place in other and len(both) > 2 and all(own[place] == other[place] for place in both):
                    borrowed[key] = other[place]
    return borrowed


def learn(pairs, names):
    """The letters that drawings stand for, as `{key: letters}`, and whether any of them is `misnamed`. Some fonts draw a letter as a piece that
    tells which it is and a tail that several letters share. `pieces` has the letter for each of those, whether the tail is written after it or
    before, and `tails` the others."""
    votes, shared = vote(Counter(pairs), names)
    letters = settle(votes, shared, names)
    misnamed = any(best != names[key] for key, best in letters.items() if not is_unnamed(names[key]) and not has_odd_part(key))
    letters |= borrow(letters, names)
    shares = {key: found.most_common(1)[0][1] / votes.total[key] for key, found in votes.found.items()}
    beside = defaultdict(lambda: {"after": Counter(), "before": Counter()})
    ends = defaultdict(Counter)
    for keys, parts, times in shared:
        for a, b in pairwise(range(len(keys))):
            for piece, tail, side in ((a, b, "after"), (b, a, "before")):
                if letters.get(keys[piece]) == PIECE and shares[keys[piece]] > 0.8 and not names[keys[piece]].isalnum() and shares[keys[tail]] < 0.9:
                    beside[keys[piece]][side][parts[a] + parts[b]] += times
                    ends[keys[piece], side][keys[tail]] += times
    pieces, tails = {}, set()
    for key, sides in beside.items():
        side = max(sides, key=lambda side: sides[side].total())
        (best, times), *_ = sides[side].most_common(1)
        if times > 0.6 * sides[side].total() > 0.3 * votes.total[key] and best:
            pieces[key] = [side, best]
            tails |= ends[key, side].keys()
    return UNLEARNED | {"letters": letters, "parts": parts_count(votes, names), "pieces": pieces, "tails": sorted(tails), "misnamed": misnamed}
