"""Puts right the numbers along the edges of a chart. They rise in even steps, so their places tell what each of them must be."""
import re
from collections import Counter
from itertools import combinations, islice, pairwise, product

# A number that stands alone, maybe with marks beside it. Sight takes the marks on the edge of a chart for signs, and signs for such marks. Among small
# digits it takes some for letters, and a point for another sign.
ALONE = re.compile(r"([^\w.,%()+$\u00a3\u00a5\u20a0-\u20cf]*)([$\u00a3\u00a5\u20a0-\u20cf]?)([0-9OoIlS]+(?:[^\w\s%()+][0-9OoIlS]+)*) ?(%?)([^\w%()+]*)")
DIGITS = str.maketrans("OoIlS", "00115")
THOUSANDS = r"[.,\u066c](?=\d{3}(?!\d))"


def readings(number, places):
    """What a number can be worth without its sign, each with how much is wrong with it then, from 0 to 1, and how it is written. `places` tells how
    many digits others have after their point."""
    found, choices = {}, [(number, 0)]
    if re.fullmatch(r".*\d[1Il]", number):
        choices.append((number[:-1], 0.4 if number[-1] == "1" else 0.2))
    if re.fullmatch(r"[1Il]\d.*", number):
        # A line of the frame can touch the first or the last digit.
        choices.append((number[1:], 0.4))
    for text, wrong in choices:
        latin = text.translate(DIGITS)
        plain = re.sub(r"[^\d.,\u066b\u066c]", ".", latin)
        wrong += 0.2 * (latin != text) + 0.5 * (plain != latin)
        whole, *groups = re.split(r"\D", plain)
        digits = int(whole + "".join(groups))
        # Three digits after a point can be thousands or not, and one that has no point can lack it.
        choices = [(digits, 0)] if all(len(group) == 3 for group in groups) else []
        choices += [(digits / 10 ** len(groups[-1]), 0.5 if len(groups[-1]) == 3 else 0)] if groups else [(digits / 10**count, 1) for count in places if digits]
        for value, more in choices:
            if value not in found or wrong + more < found[value][0]:
                found[value] = (min(1, wrong + more), plain if more < 1 else f"{value:.{len(str(value).split('.')[-1])}f}")
    return found


def scale_of(labels, usual):
    """What labels in a column or a row are worth if nearly all of them lie on one scale, else nothing. Each label is its place, what it can be worth
    and whether it seems to have a minus. `usual` tells whether numbers there normally rise (1) or fall (-1)."""
    if not 4 <= len(labels) <= 24:
        return None
    gap, count = min(b[0] - a[0] for a, b in pairwise(labels)), len(labels)
    best, most = None, 0
    if gap <= 0:
        return None
    pairs = ((a, b) for a, b in combinations(labels, 2) if labels.index(b) - labels.index(a) >= count / 3)
    for (start, firsts, _), (end, seconds, _) in islice(pairs, 40):
        for first, second, one, other in product(firsts, seconds, (1, -1), (1, -1)):
            slope = (second * other - first * one) / (end - start)
            if not slope or (one < 0 and not first) or (other < 0 and not second):
                continue
            found, missed, score = [], 0, 0
            for place, values, minus in labels:
                here = first * one + slope * (place - start)
                value = min(values, key=lambda value: abs(abs(here) - value))
                if abs(abs(here) - value) > 0.2 * abs(slope) * gap:
                    missed += 1
                    found.append(None)
                    if missed > 0.25 * count:
                        break
                    continue
                negative, wrong = here < 0 and value > 0, values[value][0]
                found.append((value, negative, wrong))
                score += 1 - 0.3 * wrong - 0.1 * (negative != minus)
            fits = [label for label in found if label]
            if len(found) < count or len(fits) < 4 or score <= most or sum(wrong < 0.5 for *_, wrong in fits) <= 0.5 * len(fits):
                continue
            signs = [(label[1], minus) for label, (*_, minus) in zip(found, labels) if label and label[0]]
            below = [minus for negative, minus in signs if negative]
            # A table can have such numbers too, but then nothing beside them that looks like a minus.
            if below and sum(below) < 0.5 * len(below):
                continue
            # The same scale with all signs the other way round fits as well.
            if below and slope * usual < 0 and (len(below) == len(signs) or any(negative != minus for negative, minus in signs)):
                continue
            best, most = found, score
    return best


def mend(lines):
    """Lines seen in a picture, with the numbers along the edges of a chart as they must be."""
    # A small comma is easily taken for a point, but hardly ever the other way round.
    signs = Counter(sign for line in lines for sign in re.findall(r"(?<=\d)" + THOUSANDS, line[0]))
    thousands = "," if signs[","] >= 0.3 * signs.total() else max(signs, key=signs.get)
    alone = {n: match for n, line in enumerate(lines) if not line[8] and abs(line[7]) < 0.1 and (match := ALONE.fullmatch(line[0]))}
    mended = {}
    for start, top, end, bottom, usual in ((1, 2, 3, 4, -1), (2, 1, 4, 3, 1)):
        # Those above each other, and then those beside each other.
        def is_near(n, other):
            one, other = lines[n], lines[other]
            shared = min(one[end], other[end]) - max(one[start], other[start])
            return shared > 0.5 * min(one[end] - one[start], other[end] - other[start]) and 0.6 < (one[4] - one[2]) / (other[4] - other[2]) < 1.6

        groups = []
        for n in alone.keys() - mended.keys():
            near = [group for group in groups if any(is_near(n, other) for other in group)]
            groups = [group for group in groups if group not in near] + [[n, *sum(near, [])]]
        for group in groups:
            if len(group) < 4:
                continue
            group.sort(key=lambda n: lines[n][top] + lines[n][bottom])
            numbers = [alone[n][3] for n in group]
            places = {len(number) - 1 - at for number in numbers if (at := max(number.rfind(sign) for sign in ".,\u066b")) > 0}
            labels = [((lines[n][top] + lines[n][bottom]) / 2, readings(alone[n][3], places), bool(alone[n][1].strip())) for n in group]
            # Numbers on one scale are written alike.
            points = Counter(sign for number in numbers for sign in re.findall(r"[.,\u066b](?=\d{1,2}(?!\d))", number))
            point = max(points, key=points.get, default=".")
            for n, (_, values, _), label in zip(group, labels, scale_of(labels, usual) or []):
                if label:
                    value, negative, _ = label
                    number = values[value][1]
                    if value >= 1000 and value % 1 == 0:
                        number = re.sub(THOUSANDS, thousands, number)
                    elif value % 1:
                        number = re.sub(r"[.,\u066b](?=\d+$)", point, number)
                    mended[n] = "-" * negative + alone[n][2] + number + alone[n][4]
    # Where two looks meet, both can have the sign at the end.
    mended |= {n: re.sub(r"( ?%){2,}", "%", line[0]) for n, line in enumerate(lines) if n not in mended and re.fullmatch(r"\S*\d( ?%){2,}", line[0])}
    return [
        [mended[n], *line[1:5], [[mended[n], line[1], line[3]]], *line[6:]] if n in mended and mended[n] != line[0] else line
        for n, line in enumerate(lines)
    ]
