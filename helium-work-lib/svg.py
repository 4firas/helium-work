"""The words of an SVG drawing. Most have them as text, each with its place, and some only in lines and curves."""
import re
from collections import Counter
from itertools import pairwise
from math import cos, hypot, radians, sin, tan
from statistics import median

import pymupdf
from lxml import etree

from arabic import RIGHT_TO_LEFT

FONT = pymupdf.Font("helv")
NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?", re.I)
RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
SAME = (1, 0, 0, 1, 0, 0)
HIDDEN = {"defs", "symbol", "clipPath", "mask", "pattern", "marker", "metadata", "script", "style", "title", "desc"}


def numbers(text):
    return [float(number) for number in NUMBER.findall(text or "")]


def first(element, name):
    return (numbers(element.get(name)) or [0])[0]


def after(outer, then):
    """One transform inside another."""
    a, b, c, d, e, f = outer
    g, h, i, j, k, l = then
    return a * g + c * h, b * g + d * h, a * i + c * j, b * i + d * j, a * k + c * l + e, b * k + d * l + f


def transform_of(text):
    matrix = SAME
    for kind, inside in re.findall(r"(\w+)\s*\(([^)]*)\)", text or ""):
        n = numbers(inside)
        if kind == "matrix" and len(n) == 6:
            step = tuple(n)
        elif kind == "translate" and n:
            step = (1, 0, 0, 1, n[0], n[1] if len(n) > 1 else 0)
        elif kind == "scale" and n:
            step = (n[0], 0, 0, n[-1], 0, 0)
        elif kind == "rotate" and n:
            turn, (x, y) = radians(n[0]), n[1:3] if len(n) > 2 else (0, 0)
            step = after(after((1, 0, 0, 1, x, y), (cos(turn), sin(turn), -sin(turn), cos(turn), 0, 0)), (1, 0, 0, 1, -x, -y))
        elif kind in ("skewX", "skewY") and n:
            step = (1, tan(radians(n[0])) if kind == "skewY" else 0, tan(radians(n[0])) if kind == "skewX" else 0, 1, 0, 0)
        else:
            continue
        matrix = after(matrix, step)
    return matrix


def rules_in(root):
    """What the drawing's own style sheets say about single classes, ids and kinds of elements."""
    rules = {}
    for sheet in root.iter("{*}style"):
        for names, body in RULE.findall(re.sub(r"/\*.*?\*/", "", sheet.text or "", flags=re.S)):
            for name in names.split(","):
                rules.setdefault(name.strip(), {}).update(declared(body))
    return rules


def declared(text):
    found = dict((name.strip().lower(), value.strip()) for name, _, value in (part.partition(":") for part in (text or "").split(";")) if value)
    if "font" in found and (size := re.search(r"([\d.]+)(px|pt|em|rem)?", found["font"])):
        found.setdefault("font-size", size[0])
    return found


def size_in(text, usual):
    size = numbers(text)
    if not size:
        return usual
    unit = re.sub(r"[-+.\d\s]", "", text).lower()
    return size[0] * {"em": usual, "%": usual / 100, "rem": 16, "pt": 4 / 3, "mm": 3.78, "cm": 37.8, "in": 96}.get(unit, 1)


def width_of(text, size):
    """About how wide a text is. The font it is set in is not known, but most are much like this one."""
    return size * sum(FONT.glyph_advance(ord(letter)) if letter < "\u0250" else 1 if letter > "\u2e80" else 0.5 for letter in text)


def usual_steps(texts):
    """For each font how far it is from a letter to the next in the same word, in letter sizes, as far as the texts have a place for each letter."""
    steps = {}
    for text, _, _, style, places in (piece for pieces, _ in texts for piece in pieces):
        if places and len(text) == len(places) > 2 and style["font-size"]:
            for letter, before, after in zip(text, places, places[1:]):
                steps.setdefault(style.get("font-family"), {}).setdefault(letter, []).append((after - before) / style["font-size"])
    return {font: step_after(letters) for font, letters in steps.items()}


def step_after(letters):
    """Gives the usual step after a letter in a font, given all the steps after each."""
    every = [step for found in letters.values() for step in found]
    middle = median(every)
    if sum(abs(step - middle) < 0.02 for step in every) > 0.6 * len(every):
        # Typewriter fonts have the same step after every letter.
        return lambda letter: middle
    # Some letters mostly end words, and then the blank after them is in most of their steps, or even in all.
    short = {letter: sorted(found)[len(found) // 5] for letter, found in letters.items() if len(found) > 2}
    share = median(step / width_of(letter, 1) for letter, step in short.items()) if len(short) > 4 else 1
    known = {letter: step for letter, step in short.items() if step - share * width_of(letter, 1) < 0.17}
    # Capitals differ more from font to font.
    return lambda letter: known.get(letter, share * width_of(letter, 1) + 0.08 * letter.isupper())


def with_blanks(text, places, size, usual):
    """A text with a place for each of its letters, from a program that leaves out the blanks. They belong where the next letter is further away than
    `usual`."""
    gaps = [(after - before) / size - usual(letter) for letter, before, after in zip(text, places, places[1:])]
    return "".join(letter + " " * (gap > 0.15) for letter, gap in zip(text, [*gaps, 0]))


def steps_in(places, size):
    """How far it is from each letter to the next, in letter sizes, with the steps of the letters before and after it."""
    steps = [-9, *((after - before) / size for before, after in pairwise(places)), -9]
    return [*zip(steps, steps[1:], steps[2:]), (steps[-2], -9, -9)]


def single_steps(texts):
    """For each font how often a letter has a step on its own, where those beside it have others."""
    known = Counter()
    for text, _, _, style, places in (piece for pieces, _ in texts for piece in pieces):
        if places and len(text) == len(places) > 2 and style["font-size"]:
            for letter, (before, own, after) in zip(text, steps_in(places, style["font-size"])):
                known[style.get("font-family"), letter, round(own, 2)] += min(abs(before - own), abs(after - own)) > 0.002
    return known


def as_read(text, places, size, font, single):
    """A text with a place for each of its letters as one reads it. Some programs have Arabic in the order in which it stands there, from left to right,
    but the letters that a font joins into one drawing the other way round. These share its width in equal steps that they do not have on their own."""
    if places[-1] < places[0] or 2 * len(RIGHT_TO_LEFT.findall(text)) < sum(map(str.isalpha, text)):
        return text
    if len(text) == len(places):
        parts = [""]
        for letter, (before, own, _) in zip(text, steps_in(places, size)):
            pair = parts[-1][-1:] + letter
            both = len(RIGHT_TO_LEFT.findall(pair)) == 2 and abs(before - own) < 0.002
            joined = both and not all(single[font, one, round(own, 2)] for one in pair)
            parts[-1:] = [parts[-1] + letter] if joined else [*parts[-1:], letter]
        text = "".join(part[::-1] for part in parts)
    turned = re.sub(r"(?<=\u0627)[\u0622\u0623\u0625]\u0644", lambda pair: pair[0][::-1], text[::-1])
    return re.sub(r"[0-9A-Za-z\u0660-\u0669](?:[^\s\u0590-\u060b\u060d-\u065f\u066d-\u08ff]*[0-9A-Za-z\u0660-\u0669])?", lambda run: run[0][::-1], turned)


class Drawing:
    def __init__(self, body):
        self.root = etree.fromstring(body, etree.XMLParser(recover=True, huge_tree=True, resolve_entities=False, no_network=True))
        if self.root is None:
            raise RuntimeError("the drawing is damaged")
        box, size = numbers(self.root.get("viewBox")), [size_in(self.root.get(side) or "", 0) if "%" not in (self.root.get(side) or "") else 0 for side in ("width", "height")]
        self.left, self.top, self.width, self.height = box if len(box) == 4 and box[2] > 0 and box[3] > 0 else (0, 0, size[0] or 1000, size[1] or 1000)
        # How large it is shown if nothing else is said.
        self.shown = size if all(size) else [self.width, self.height]
        self.rules, self.texts, self.lines, self.blanks = rules_in(self.root), [], [], 0
        self.walk(self.root, SAME, {"font-size": 16.0, "text-anchor": "start"})
        steps, single = usual_steps(self.texts), single_steps(self.texts)
        for pieces, matrix in self.texts:
            self.put(pieces, matrix, steps, single)

    @classmethod
    def in_page(cls, element):
        """A drawing that is part of a web page, where the names of all its parts are in small letters."""
        text = etree.tostring(element, encoding="unicode", with_tail=False)
        for name in ("viewBox", "foreignObject", "textPath", "clipPath", "systemLanguage"):
            text = re.sub(rf"(</?|\s){name.lower()}\b", rf"\1{name}", text)
        return cls(text.encode())

    def style_of(self, element, given):
        """How an element is shown, with what it takes over from those around it."""
        own = {name: element.get(name) for name in ("font-size", "font-family", "text-anchor", "display", "visibility") if element.get(name)}
        kind = etree.QName(element).localname
        for name in (kind, *(f".{name}" for name in (element.get("class") or "").split()), f"#{element.get('id')}"):
            own |= self.rules.get(name, {})
        own |= declared(element.get("style"))
        style = given | {name: own[name] for name in ("font-family", "text-anchor", "visibility") if name in own}
        if "font-size" in own:
            style["font-size"] = size_in(own["font-size"], given["font-size"])
        return style, own.get("display") == "none"

    def walk(self, element, matrix, given):
        if not isinstance(element.tag, str):
            return
        kind = etree.QName(element).localname
        style, hidden = self.style_of(element, given)
        if kind in HIDDEN or hidden:
            return
        matrix = after(matrix, transform_of(element.get("transform")))
        if kind == "svg" and element is not self.root:
            matrix = after(matrix, (1, 0, 0, 1, first(element, "x"), first(element, "y")))
        if kind == "text":
            if style.get("visibility") not in ("hidden", "collapse"):
                self.read(element, matrix, style)
            return
        if kind == "foreignObject":
            self.read_box(element, matrix, style)
            return
        inside = [child for child in element if isinstance(child.tag, str)]
        if kind == "switch":
            # One of several languages.
            english = [child for child in inside if "en" in (child.get("systemLanguage") or "").lower().replace("-", ",").split(",")]
            inside = (english or [child for child in inside if not child.get("systemLanguage")] or inside)[:1]
        for child in inside:
            self.walk(child, matrix, style)

    def add(self, text, x, y, matrix, style, width=None):
        """A piece of text that starts at a place, or ends there, or has its middle there."""
        text, size = " ".join(text.split()), style["font-size"]
        if not text:
            return
        a, b, c, d, e, f = matrix
        width = width or width_of(text, size)
        x -= width * {"middle": 0.5, "end": 1}.get(style["text-anchor"], 0)
        corners = [(a * p + c * q + e, b * p + d * q + f) for p in (x, x + width) for q in (y - 0.8 * size, y + 0.2 * size)]
        across, down = [(p - self.left) / self.width for p, _ in corners], [(q - self.top) / self.height for _, q in corners]
        tilt = (b / self.height) / (a / self.width or 1e-9)
        box, length = (min(across), min(down), max(across), max(down)), sum(map(len, text.split())) + text.count(" ")
        words, at = [], 0
        for word in text.split():
            words.append([word, box[0] + (box[2] - box[0]) * at / length, box[0] + (box[2] - box[0]) * (at + len(word)) / length])
            at += len(word) + 1
        same = any(line[0] == text and abs(line[1] - box[0]) < 0.6 * size * hypot(a, b) / self.width and abs(line[2] - box[1]) < 0.6 * size * hypot(c, d) / self.height for line in self.lines)
        # Some draw a text twice, once as its own shadow.
        if not same and box[2] > 0 and box[3] > 0 and box[0] < 1 and box[1] < 1:
            self.lines.append([text, *box, words, 1, tilt, 0])

    def read(self, element, matrix, given):
        """Takes in a text, whose parts can each have a place of their own."""
        pieces = [["", 0.0, 0.0, given, None]]

        def go(part, style):
            xs, ys = numbers(part.get("x")), numbers(part.get("y"))
            dy = size_in(part.get("dy") or "", style["font-size"]) if part.get("dy") else 0
            text, x, y, *_ = pieces[-1]
            if xs or ys or abs(dy) > 0.6 * style["font-size"]:
                pieces.append(["", xs[0] if xs else x, (ys[0] if ys else y) + dy, style, xs])
            # The blanks at the ends of a text that has a place for each letter can stand anywhere.
            text = part.text or ""
            if len(xs) == len(text) > 2 and text.strip():
                self.blanks += len(text) if re.search(r"\s", text) else -len(text)
                start, end = len(text) - len(text.lstrip()), len(text.rstrip())
                text, pieces[-1][1], pieces[-1][4] = text[start:end], xs[start], xs[start:end]
            pieces[-1][0] += text
            for child in part:
                if isinstance(child.tag, str) and etree.QName(child).localname not in HIDDEN:
                    own, hidden = self.style_of(child, style)
                    if not hidden:
                        go(child, own)
                pieces[-1][0] += child.tail or ""

        go(element, given)
        self.texts.append((pieces, matrix))

    def put(self, pieces, matrix, steps, single):
        """Adds the parts of a text as lines, those of them as one that follow each other. `steps` tells how far apart the letters of a word are, and
        `single` what each has on its own."""
        row = None
        for text, x, y, style, xs in pieces:
            if not text.strip():
                continue
            if xs and len(xs) > 2:
                if len(xs) == len(text) and self.blanks < 0:
                    text = with_blanks(text, xs, style["font-size"], steps[style.get("font-family")])
                text = as_read(text, xs, style["font-size"], style.get("font-family"), single)
            # With a place for each letter it is known where the text ends.
            width = xs[-1] - xs[0] + 0.55 * style["font-size"] if xs and len(xs) > 2 else width_of(text.strip(), style["font-size"])
            if row and y == row[2] and style["text-anchor"] == "start" and -0.5 < (x - row[1] - row[4]) / style["font-size"] < 0.8:
                gap = " " if (x - row[1] - row[4]) / style["font-size"] > 0.2 or row[0][-1:].isspace() or text[:1].isspace() else ""
                row[0], row[4] = row[0].rstrip() + gap + text.lstrip(), x + width - row[1]
                continue
            if row:
                self.add(row[0], row[1], row[2], matrix, row[3], row[4])
            row = [text, x, y, style, width]
        if row:
            self.add(row[0], row[1], row[2], matrix, row[3], row[4])

    def read_box(self, element, matrix, style):
        """Text that is set like a page within a box, as the labels in many flow charts."""
        x, y, width, height = (first(element, name) for name in ("x", "y", "width", "height"))
        parts = [" ".join(part.split()) for part in re.split(r"\n+", "".join(block_text(element)))]
        parts = [part for part in parts if part]
        for n, part in enumerate(parts):
            middle = y + (height or 1.2 * style["font-size"] * len(parts)) * (n + 0.5) / len(parts)
            self.add(part, x + width / 2, middle + 0.3 * style["font-size"], matrix, style | {"text-anchor": "middle"})

    def labels(self):
        """What the parts of the drawing say of themselves when one points at them, such as the numbers behind the bars of a chart."""
        known, found = " ".join(line[0] for line in self.lines), []
        for title in self.root.iter("{*}title"):
            text = " ".join("".join(title.itertext()).split())
            if text and title.getparent() is not self.root and text not in known:
                found.append(text)
        return list(dict.fromkeys(found))

    def title(self):
        own = self.root.find("{*}title")
        return " ".join("".join(own.itertext()).split()) if own is not None else ""

    def picture(self):
        """The drawing without its text as a picture, if there can be words among its shapes."""
        shapes = [*self.root.iter("{*}path", "{*}image", "{*}polygon")]
        if not any(len(shape.get("d") or shape.get("points") or "") > 150 or shape.tag.endswith("image") for shape in shapes):
            return None
        for text in [*self.root.iter("{*}text", "{*}foreignObject")]:
            text.getparent().remove(text)
        try:
            return pymupdf.open(stream=self.enlarged(2400), filetype="svg")[0].get_pixmap(alpha=True).tobytes("png")
        except Exception:
            return None

    def enlarged(self, longest):
        """The file itself, but shown so large that its longer side has this many pixels."""
        scale = longest / max(self.width, self.height)
        self.root.set("viewBox", f"{self.left} {self.top} {self.width} {self.height}")
        self.root.set("width", str(round(self.width * scale)))
        self.root.set("height", str(round(self.height * scale)))
        return etree.tostring(self.root)


def words_of(drawing, more=()):
    """The words of a drawing in rows, with any `more` that were seen in it, and then what comes up when one points at its parts."""
    import looks
    import sight

    lines, size, labels = [*drawing.lines, *more], (drawing.width, drawing.height), drawing.labels()
    tilt = looks.usual_tilt(lines, *size)
    rows = sight.in_rows(looks.in_order([{"line": line, "spot": looks.spot_of(line, tilt, *size)} for line in lines]))
    return "\n".join([*rows, *(["", "[shown when pointed at]", *labels] if labels else [])])


def block_text(element):
    """The text of HTML with a line of its own for each block."""
    yield element.text or ""
    for child in element:
        if isinstance(child.tag, str):
            block = etree.QName(child).localname.lower() in ("p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "pre", "table")
            yield "\n" * block
            yield from block_text(child)
            yield "\n" * block
        yield child.tail or ""
