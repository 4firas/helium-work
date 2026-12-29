"""Reads office files from before 2007: worksheets, mails saved by Outlook, and of texts and slides what macOS leaves out of its previews. All of them hold
small files of their own, as a disk does."""
import re
import struct
from datetime import datetime, timedelta, timezone
from itertools import pairwise

import letters
from markup import raised

START = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
# Sheets from Excel 2 to 4, and those that websites write by themselves, come without anything around them.
BARE = (b"\x09\x00\x04\x00", b"\x09\x00\x06\x00", b"\x09\x02\x06\x00", b"\x09\x04\x06\x00", b"\x09\x08\x08\x00", b"\x09\x08\x10\x00")
KINDS = {"encryptedpackage": "locked", "worddocument": "doc", "powerpoint document": "ppt", "workbook": "xls", "book": "xls", "__properties_version1.0": "msg"}
NO_MORE = 0xFFFFFFFA
CODE_PAGES = {1200: "utf-16-le", 10000: "mac_roman", 10004: "mac_arabic", 32768: "mac_roman", 32769: "cp1252", 65001: "utf-8", 1361: "johab"}
ERRORS = {0: "#NULL!", 7: "#DIV/0!", 15: "#VALUE!", 23: "#REF!", 29: "#NAME?", 36: "#NUM!", 42: "#N/A"}
# Records of cells: how each kind is stored. Those of Excel 2 have one byte more before what they say.
NUMBER, SMALL, SMALL_ROW, TEXT, SHARED, FORMULA, RESULT, EITHER, WHOLE = range(9)
CELLS = {
    0x203: NUMBER, 0x03: NUMBER, 0x02: WHOLE, 0x27E: SMALL, 0xBD: SMALL_ROW, 0x204: TEXT, 0x04: TEXT, 0xD6: TEXT, 0xFD: SHARED,
    0x06: FORMULA, 0x206: FORMULA, 0x406: FORMULA, 0x207: RESULT, 0x07: RESULT, 0x205: EITHER, 0x05: EITHER,
}

# What is said of lines and of letters on slides, in this order. Each thing has bits that tell whether it is there, and a size. That of tabs varies.
ABOUT_LINES = (
    (0xF, 2), (0x80, 2), (0x10, 2), (0x40, 2), (0x20, 4), (0x800, 2), (0x1000, 2), (0x2000, 2), (0x4000, 2), (0x100, 2), (0x400, 2), (0x8000, 2), (0x100000, None),
    (0x10000, 2), (0xE0000, 2), (0x200000, 2),
)
HEIGHT = 0x80000
ABOUT_LETTERS = (0x3FFF, 2), (0x10000, 2), (0x200000, 2), (0x400000, 2), (0x800000, 2), (0x20000, 2), (0x40000, 4), (HEIGHT, 2)


def short(data, place=0):
    return struct.unpack_from("<H", data, place)[0]


def long(data, place=0):
    return struct.unpack_from("<I", data, place)[0]


class Box:
    """The files in a file, by name."""

    def __init__(self, body):
        self.body, self.size, self.least = body, 1 << short(body, 30), long(body, 56)
        tables, more = list(struct.unpack_from("<109I", body, 76)), long(body, 68)
        for _ in range(long(body, 72)):
            if more >= NO_MORE:
                break
            *found, more = struct.unpack(f"<{self.size // 4}I", self.sector(more))
            tables += found
        self.next = self.numbers(b"".join(self.sector(n) for n in tables if n < NO_MORE))
        folder = self.chain(long(body, 48))
        entries = [folder[place:place + 128] for place in range(0, len(folder) - 127, 128)]
        self.next_small, self.small = self.numbers(self.chain(long(body, 60))), self.chain(long(entries[0], 116))
        self.files, seen, left = {}, set(), [(long(entries[0], 76), "")]
        while left:
            n, above = left.pop()
            if n >= len(entries) or n in seen:
                continue
            seen.add(n)
            entry = entries[n]
            called = above + entry[:max(0, short(entry, 64) - 2)].decode("utf-16-le", "replace")
            left += [(long(entry, 68), above), (long(entry, 72), above)]
            if entry[66] == 1:
                left.append((long(entry, 76), called + "/"))
            elif entry[66] == 2:
                self.files[called.lower()] = long(entry, 116), long(entry, 120)

    def numbers(self, data):
        return struct.unpack(f"<{len(data) // 4}I", data)

    def sector(self, n):
        return self.body[(n + 1) * self.size:(n + 2) * self.size]

    def places(self, n, following):
        """The numbers of the pieces of a file, in order."""
        found, seen = [], set()
        while n < len(following) and n not in seen:
            seen.add(n)
            found.append(n)
            n = following[n]
        return found

    def chain(self, n):
        return b"".join(map(self.sector, self.places(n, self.next)))

    def read(self, called):
        start, size = self.files.get(called.lower(), (NO_MORE, 0))
        if size >= self.least:
            return self.chain(start)[:size]
        return b"".join(self.small[n * 64:n * 64 + 64] for n in self.places(start, self.next_small))[:size]

    def where(self, called, place):
        """Where in the whole a byte of one of its files is."""
        start, size = self.files[called]
        if size < self.least:
            start, place = long(self.chain(long(self.body, 48)), 116), self.places(start, self.next_small)[place // 64] * 64 + place % 64
        return (self.places(start, self.next)[place // self.size] + 1) * self.size + place % self.size

    def kind(self):
        return next((kind for called, kind in KINDS.items() if called in self.files), None)


def kind_of(body):
    """What an old file is, or nothing if it is none that can be read. What is in it can be of another kind."""
    if body.startswith(BARE):
        return "xls"
    try:
        return Box(body).kind()
    except (struct.error, IndexError):
        return "damaged"


def book_in(body):
    """The workbook in a file of Excel."""
    if body.startswith(BARE):
        return body
    box = Box(body)
    return box.read("workbook") or box.read("book")


def text_at(data, place, wide=2):
    """A text of Excel 97 and later, which has before it how long it is and how its letters are stored."""
    count, place = (short(data, place) if wide == 2 else data[place]), place + wide
    how, place = data[place], place + 1
    place += 2 * bool(how & 8) + 4 * bool(how & 4)
    return data[place:place + 2 * count].decode("utf-16-le", "replace") if how & 1 else data[place:place + count].decode("latin-1")


def shared_texts(blocks):
    """The texts that cells share, each with where in it another font begins. One that goes on in the next block has there again how its letters are stored."""
    found, total, block, place = [], long(blocks[0], 4), 0, 8

    def take(size):
        nonlocal block, place
        out = b""
        while size:
            if place >= len(blocks[block]):
                block, place = block + 1, 0
            part = blocks[block][place:place + size]
            out, place, size = out + part, place + len(part), size - len(part)
        return out

    try:
        while len(found) < total:
            count, how = short(take(2)), take(1)[0]
            fonts, after = short(take(2)) if how & 8 else 0, long(take(4)) if how & 4 else 0
            text = []
            while count:
                if place >= len(blocks[block]):
                    block, place = block + 1, 1
                    how = blocks[block][0]
                each = 1 + (how & 1)
                here = min(count, max(1, (len(blocks[block]) - place) // each))
                text.append(blocks[block][place:place + here * each].decode("utf-16-le" if how & 1 else "latin-1", "replace"))
                place, count = place + here * each, count - here
            changes = take(4 * fonts)
            take(after)
            found.append(("".join(text), [struct.unpack_from("<HH", changes, 4 * n) for n in range(len(changes) // 4)]))
    except (IndexError, struct.error):
        pass
    return found


def small_number(said):
    """A number as Excel stores it to save room."""
    amount = (said >> 2) - (said >> 31 << 30) if said & 2 else struct.unpack("<d", struct.pack("<II", 0, said & 0xFFFFFFFC))[0]
    return amount / 100 if said & 1 else amount


class Sheet:
    def __init__(self, called, state="visible"):
        self.name, self.state, self.cells, self.boxes, self.comments, self.charts = called, state, {}, {}, [], []


class Workbook:
    """The sheets of a file of Excel, from its second version on. `show` turns a number and the format of its cell into text."""

    def __init__(self, data, show):
        self.data, self.show, self.letters, self.late = data, show, "cp1252", 0
        self.formats, self.styles, self.fonts, self.texts, self.sheets, places = {}, [], [], [], [], []
        first = short(data)
        self.version = {0x09: 2, 0x209: 3, 0x409: 4}.get(first) or (8 if short(data, 4) == 0x600 else 5)
        shared = []
        for kind, said in self.records(0):
            self.set_up(kind, said)
            if kind == 0x85:
                state = {0: "visible"}.get(said[4] & 3, "hidden")
                called = text_at(said, 6, 1) if self.version == 8 else self.decoded(said[7:7 + said[6]])
                # Macros have sheets of their own.
                if said[5] in (0, 2):
                    places.append((long(said), Sheet(called, state)))
            elif kind == 0xFC:
                shared.append(said)
            elif kind == 0x3C and shared:
                shared.append(said)
            elif shared:
                self.texts, shared = self.texts or shared_texts(shared), []
        self.texts = [self.with_heights(*text) for text in self.texts or (shared_texts(shared) if shared else [])]
        for place, sheet in places or [(0, Sheet(""))]:
            self.fill(sheet, place)
            self.sheets.append(sheet)

    def records(self, place):
        """What a sheet or the part before them has, up to its end. A sheet can have charts in it, which end in the same way."""
        depth = 0
        while place + 4 <= len(self.data):
            kind, size = struct.unpack_from("<HH", self.data, place)
            yield kind, self.data[place + 4:place + 4 + size]
            place += 4 + size
            depth += (kind & 0xFF) == 9 and kind in (0x09, 0x209, 0x409, 0x809)
            if kind == 0x0A:
                depth -= 1
                if depth <= 0:
                    return

    def decoded(self, raw):
        return raw.decode(self.letters, "replace")

    def set_up(self, kind, said):
        """What holds for all cells."""
        if kind == 0x42:
            self.letters = CODE_PAGES.get(short(said), f"cp{short(said)}")
            try:
                "".encode(self.letters)
            except LookupError:
                self.letters = "cp1252"
        elif kind == 0x22:
            # Files from old Macs count their days from 1904.
            self.late = 1462 * short(said)
        elif kind == 0x2F:
            raise RuntimeError("it is locked with a password")
        elif kind == 0x41E:
            # Before Excel 5 they are only counted.
            self.formats[short(said) if self.version > 4 else len(self.formats)] = text_at(said, 2) if self.version == 8 else self.decoded(said[3:3 + said[2]])
        elif kind == 0x1E:
            self.formats[len(self.formats)] = self.decoded(said[1:1 + said[0]])
        elif kind == 0x31 and self.version == 8:
            self.fonts.append({1: "sup", 2: "sub"}.get(short(said, 8)))
        elif kind == 0xE0:
            self.styles.append(short(said, 2))
        elif kind in (0x443, 0x243):
            self.styles.append(said[1])
        elif kind == 0x43:
            self.styles.append(said[2] & 63)

    def with_heights(self, text, changes):
        """A text in which what stands raised or lowered is marked. There is no font with the number 4."""
        kinds = dict(enumerate(self.fonts))
        return marked(text, [(start, end, kinds.get(font - (font > 4))) for (start, font), (end, _) in pairwise([*changes, (len(text), 0)])])

    def fill(self, sheet, place):
        waiting = box = chart = None
        for kind, said in self.records(place):
            if kind in (0x09, 0x209, 0x409, 0x809):
                chart = [] if len(said) > 3 and short(said, 2) == 0x20 else None
                if chart is not None:
                    sheet.charts.append(chart)
            elif kind == 0x0A:
                chart = None
            elif chart is not None:
                if kind == 0x100D and len(said) > 3:
                    chart.append(text_at(said, 2, 1) if self.version == 8 else self.decoded(said[3:3 + said[2]]))
            elif kind in CELLS:
                try:
                    waiting = self.cell(sheet, CELLS[kind], said, waiting, kind < 0x10 and self.version == 2)
                except (struct.error, IndexError):
                    continue
            elif kind == 0x5D and len(said) > 8 and self.version == 8:
                box = [short(said, 6), 0]
            elif kind == 0x1B6 and box:
                box[1] = short(said, 10)
            elif kind == 0x3C and box and box[1]:
                each = 1 + (said[0] & 1)
                part = said[1:1 + each * box[1]]
                sheet.boxes[box[0]] = sheet.boxes.get(box[0], "") + part.decode("utf-16-le" if each == 2 else "latin-1", "replace")
                box[1] -= len(part) // each
            elif kind == 0x1C and len(said) > 5:
                row, column, last = struct.unpack_from("<3H", said)
                sheet.comments.append((row, column, sheet.boxes.pop(short(said, 6), "") if self.version == 8 else self.decoded(said[6:6 + last])))

    def cell(self, sheet, kind, said, waiting, is_first):
        """Puts what a record says in its cell. Gives the cell for which a text is still to come."""
        if kind == RESULT:
            if waiting:
                sheet.cells[waiting] = text_at(said, 0) if self.version == 8 else self.decoded(said[1:1 + said[0]] if is_first else said[2:2 + short(said)])
            return None
        row, column = struct.unpack_from("<HH", said)
        style, place = (said[5] & 63, 7) if is_first else (short(said, 4), 6)
        if kind == SMALL_ROW:
            for n in range((len(said) - 6) // 6):
                style, amount = struct.unpack_from("<HI", said, 4 + 6 * n)
                sheet.cells[row, column + n] = self.number(small_number(amount), style)
        elif kind == SMALL:
            sheet.cells[row, column] = self.number(small_number(long(said, place)), style)
        elif kind == NUMBER:
            sheet.cells[row, column] = self.number(struct.unpack_from("<d", said, place)[0], style)
        elif kind == WHOLE:
            sheet.cells[row, column] = self.number(short(said, place), style)
        elif kind == SHARED:
            sheet.cells[row, column] = self.texts[long(said, place)]
        elif kind == TEXT:
            sheet.cells[row, column] = text_at(said, place) if self.version == 8 else self.decoded(said[place + 1:place + 1 + said[place]] if is_first else said[place + 2:place + 2 + short(said, place)])
        elif kind == EITHER:
            sheet.cells[row, column] = self.either(said[place], said[place + 1])
        elif said[place + 6:place + 8] != b"\xff\xff":
            sheet.cells[row, column] = self.number(struct.unpack_from("<d", said, place)[0], style)
        elif said[place] == 0:
            return row, column
        elif said[place] in (1, 2):
            sheet.cells[row, column] = self.either(said[place + 2], said[place] == 2)
        return None

    def either(self, said, is_error):
        return ERRORS.get(said, "#ERROR") if is_error else "TRUE" if said else "FALSE"

    def number(self, amount, style):
        n = self.styles[style] if style < len(self.styles) else 0
        return self.show(amount, self.formats.get(n), n, self.late)


class Writing:
    """What Word keeps apart from a text itself, and macOS leaves out: footnotes, comments, and boxes that lie on the pages."""

    def __init__(self, body):
        self.body, self.box = body, Box(body)
        self.main = main = self.box.read("WordDocument")
        if short(main, 2) < 0xC1:
            raise IndexError("Word 95 and before stored it in another way")
        self.table = self.box.read("1Table" if main[11] & 2 else "0Table")
        found, place, self.pieces, self.text = self.part(33), 0, [], b""
        while found[place] == 1:
            place += 3 + short(found, place + 1)
        count, found = (long(found, place + 1) - 4) // 12, found[place + 5:]
        for n in range(count):
            first, last, start = long(found, 4 * n), long(found, 4 * n + 4), long(found, 4 * count + 8 * n + 6)
            each = 1 if start & 0x40000000 else 2
            start = (start & 0x3FFFFFFF) // 2 if each == 1 else start
            self.pieces.append((first, last, start, each))
            raw = main[start:start + each * (last - first)]
            self.text += raw if each == 2 else raw.decode("cp1252", "replace").encode("utf-16-le")
        # The parts follow each other: the text, footnotes, headers, macros, comments, endnotes, boxes.
        self.sizes = struct.unpack_from("<8i", main, 76)
        # Where each note belongs, and what it says.
        self.notes = []
        for story, refs, ends in ((1, 2, 3), (5, 46, 47)):
            if self.sizes[story] > 0:
                refs = self.part(refs)
                self.notes += zip(struct.unpack_from(f"<{(len(refs) - 4) // 6}I", refs), self.said(story, self.part(ends)))
        self.notes.sort()

    def part(self, n):
        start, size = struct.unpack_from("<II", self.main, 154 + 8 * n)
        return self.table[start:start + size]

    def letters(self, first, last):
        return self.text[2 * first:2 * last].decode("utf-16-le", "replace")

    def said(self, story, ends):
        """The texts in one of the parts."""
        ends, start = struct.unpack(f"<{len(ends) // 4}I", ends), sum(self.sizes[:story])
        for first, last in zip(ends, ends[1:]):
            yield cleaned(self.letters(start + first, start + min(last, self.sizes[story])))

    def whole(self):
        """All of the text itself, only without the numbers of lists."""
        return cleaned(self.letters(0, self.sizes[0]))

    def edges(self):
        """What is at the top and at the bottom of the pages, in each part of the text."""
        found = [*self.said(2, self.part(11))] if self.sizes[2] > 0 else []
        # The first six are lines above footnotes, and then each part has two of each kind for its pages and one for its first.
        return ([*dict.fromkeys(text for n, text in enumerate(found[6:]) if text and n % 6 in ways)] for ways in ((0, 1, 4), (2, 3, 5)))

    def more(self):
        found = {"footnotes": [f"[{n}] {text}" for n, (_, text) in enumerate(self.notes, 1)]}
        if self.sizes[4] > 0:
            owners, names, refs = self.part(36), [], self.part(4)
            while owners:
                size = 2 + 2 * short(owners)
                names.append(owners[2:size].decode("utf-16-le", "replace"))
                owners = owners[size:]
            count = (len(refs) - 4) // 34
            whose = [short(refs, 4 * count + 4 + 30 * n + 20) for n in range(count)]
            found["comments"] = [f"{''.join(names[who:who + 1]).strip() or 'someone'}: {one}" for who, one in zip(whose, self.said(4, self.part(5)))]
        # Boxes on the pages, and those at the edges of all pages.
        for story, ends in ((6, 56), (7, 58)):
            if self.sizes[story] > 0:
                found.setdefault("boxes", []).extend(self.said(story, self.part(ends)[:4 * ((len(self.part(ends)) - 4) // 26 + 1)]))
        return {label: [one for one in texts if one.strip(" :")] for label, texts in found.items()}

    def marked(self):
        """The file with a sign wherever a note belongs, that sign, and what to put in its place. The preview has nothing there, so the sign has to stand for
        the letter before or after as well."""
        text = self.letters(0, self.sizes[0])
        sign = next((sign for sign in "\u00a4\u00a6\u00ac\u00b6\u00fe\u00de\u00f0\u00d0\u00a8\u00af\u00b8" if sign not in text), None)
        body, meant, places = bytearray(self.body), {}, {place for place, _ in self.notes}
        for n, (place, _) in enumerate(self.notes if sign else (), 1):
            before = place - 1
            while before in places:
                before -= 1
            for near, form in ((before, "{}[{}]"), (place + 1, "[{1}]{0}")):
                letter = self.letters(near, near + 1)
                if near in meant:
                    meant[near] += f"[{n}]"
                    break
                if letter.isprintable() and letter.strip():
                    first, _, start, each = next(piece for piece in self.pieces if piece[0] <= near < piece[1])
                    at_byte = self.box.where("worddocument", start + each * (near - first))
                    body[at_byte:at_byte + each] = sign.encode("cp1252" if each == 1 else "utf-16-le")
                    meant[near] = form.format(letter, n)
                    break
        return bytes(body), sign, [meant[place] for place in sorted(meant)]


def cleaned(text):
    """What Word shows of its text: of a field only what comes out of it, and none of its own signs."""
    while (less := re.sub(r"\x13[^\x13\x14\x15]*(?:\x14([^\x13\x14\x15]*))?\x15", r"\1", text)) != text:
        text = less
    text = re.sub(r"[\r\x0b\x0c]", "\n", text.replace("\x07", " | ").replace("\x1e", "-"))
    return re.sub(r"[\x00-\x08\x0e-\x1f]", "", text).strip()


def marked(text, parts):
    """A text in which those parts are marked that stand raised or lowered. Of each part is known where it starts and ends, and whether it is a sup or a sub."""
    said, done = "", 0
    for start, end, kind in parts:
        said += text[done:start]
        said, done = said + raised(kind, text[start:end], said, text[end:end + 1]), end
    return said + text[done:]


def heights_in(data, place, end, size):
    """Which parts of a text on a slide stand raised or lowered, as `marked` takes them."""
    done, parts = 0, []
    while done < size and place + 10 <= end:
        count, _, about = struct.unpack_from("<IHI", data, place)
        place, done = place + 10, done + count
        for bits, wide in ABOUT_LINES:
            place += (wide or 2 + 4 * short(data, place)) if about & bits and place + 2 <= end else 0
    done = 0
    while done < size and place + 8 <= end:
        count, about = struct.unpack_from("<2I", data, place)
        place += 8 + sum(wide for bits, wide in ABOUT_LETTERS if about & bits)
        if about & HEIGHT and place <= end and (height := struct.unpack_from("<h", data, place - 2)[0]):
            parts.append((done, done + count, "sup" if height > 0 else "sub"))
        done += count
    return parts if place == end else []


def pieces_of(data, place=0, end=None):
    """The parts of a presentation: what each is, its number among its like, and where it starts and ends."""
    end = len(data) if end is None else end
    while place + 8 <= end:
        head, kind, size = struct.unpack_from("<HHI", data, place)
        yield kind, head >> 4, place + 8, min(place + 8 + size, end), head & 15 == 15 or kind == 0x138B
        place += 8 + size


def all_of(data, wanted, place=0, end=None):
    """All parts of the kinds wanted, however deep in others they are."""
    for kind, number, start, stop, has_parts in pieces_of(data, place, end):
        if kind in wanted:
            yield kind, number, start, stop
        elif has_parts:
            yield from all_of(data, wanted, start, stop)


def written_in(data, start, stop, outline=()):
    """The text of a box on a slide, and what it is for there. The `outline` of the slide has the texts of its title and its main part."""
    text, use = "", None
    for kind, _, at_byte, end, _ in pieces_of(data, start, stop):
        if kind == 0xF9F:
            use = long(data, at_byte)
        elif kind in (0xFA0, 0xFBA):
            text += data[at_byte:end].decode("utf-16-le", "replace")
        elif kind == 0xFA8:
            text += data[at_byte:end].decode("latin-1")
        elif kind == 0xF9E and long(data, at_byte) < len(outline):
            text += outline[long(data, at_byte)]
    # A star stands for the date or the number of the slide.
    return re.sub("[\r\x0b]", "\n", text).strip("\n\t *") or "", use


def words_of_slides(body):
    """The text of a presentation from 1995, which has all of it in one place."""
    try:
        return re.sub("[\r\x0b]", "\n", letters.read(Box(body).read("Text_Content"))).strip()
    except (struct.error, IndexError):
        return ""


class Show:
    """What a presentation has on its slides that macOS may leave out: notes, comments, tables, other groups with words, and which slides are hidden."""

    def __init__(self, body):
        box = Box(body)
        self.data, places, main = box.read("PowerPoint Document"), {}, None
        data, user = self.data, box.read("Current User")
        edit = long(user, 16) if len(user) > 19 else 0
        if data[edit + 2:edit + 4] != b"\xf5\x0f":
            edit = max(start - 8 for kind, _, start, *_ in pieces_of(data) if kind == 0xFF5)
        # Each time it was saved the changed parts were added at the end, so the last ones count.
        while edit:
            before, folder, document = struct.unpack_from("<3I", data, edit + 16)
            main = document if main is None else main
            at_byte, end = folder + 8, folder + 8 + long(data, folder + 4)
            while at_byte < end:
                head = long(data, at_byte)
                for n in range(head >> 20):
                    places.setdefault((head & 0xFFFFF) + n, long(data, at_byte + 4 + 4 * n))
                at_byte += 4 + 4 * (head >> 20)
            edit = before if before < edit else 0
        lists = {0: [], 2: []}
        for kind, number, start, stop, _ in pieces_of(data, places[main] + 8, places[main] + 8 + long(data, places[main] + 4)):
            if kind == 0xFF0 and number in lists:
                for part, _, at_byte, end, _ in pieces_of(data, start, stop):
                    if part == 0x3F3:
                        lists[number].append((long(data, at_byte + 12), places.get(long(data, at_byte)), []))
                    elif part == 0xF9F:
                        lists[number][-1][2].append("")
                    elif part in (0xFA0, 0xFA8) and lists[number][-1][2]:
                        lists[number][-1][2][-1] += data[at_byte:end].decode("utf-16-le" if part == 0xFA0 else "latin-1", "replace")
        # Lines with something raised or lowered in them, by how they read without that, which is all that the preview has.
        self.raised, text = {}, ""
        for kind, _, start, stop in [part for box in all_of(data, (0xF00D, 0xFF0)) for part in all_of(data, (0xFA0, 0xFA8, 0xFA1), *box[2:])]:
            if kind != 0xFA1:
                text = data[start:stop].decode("utf-16-le" if kind == 0xFA0 else "latin-1", "replace")
            elif parts := heights_in(data, start, stop, len(text) + 1):
                lines = [re.split("[\r\x0b]", one) for one in (text, marked(text, parts))]
                self.raised |= {" ".join(plain.split()): " ".join(line.split()) for plain, line in zip(*lines) if plain != line}
        notes = {n: place for n, place, _ in lists[2]}
        self.slides = [self.slide(place, notes, outline) for _, place, outline in lists[0] if place is not None]

    def slide(self, place, notes, outline):
        """What is on a slide: each group of shapes, or a single one, with its place."""
        data = self.data
        found = {"hidden": False, "notes": "", "comments": [], "groups": []}
        for kind, _, start, stop, _ in pieces_of(data, place + 8, place + 8 + long(data, place + 4)):
            if kind == 0x3EF and (note := notes.get(long(data, start + 16))) is not None:
                said = [written_in(data, *box[2:]) for box in all_of(data, (0xF00D,), note + 8, note + 8 + long(data, note + 4))]
                found["notes"] = "\n".join(text for text, use in said if use == 2 and text)
            elif kind == 0x3F9:
                found["hidden"] = bool(short(data, start + 10) & 4)
            elif kind == 0x40C:
                for _, _, first, last in all_of(data, (0xF003,), start, stop):
                    # The outermost group is the slide itself.
                    found["groups"] += [self.group(kind, one, end, outline) for kind, _, one, end, _ in pieces_of(data, first, last) if kind in (0xF003, 0xF004)]
            elif kind == 0x1388:
                for _, _, first, last in all_of(data, (0x2EE0,), start, stop):
                    said = {number: data[at_byte:end].decode("utf-16-le", "replace") for kind, number, at_byte, end, _ in pieces_of(data, first, last) if kind == 0xFBA}
                    found["comments"].append(f"{said.get(0) or 'someone'}: {' '.join(said.get(1, '').split())}")
        found["groups"] = [group for group in found["groups"] if group["cells"]]
        return found

    def group(self, kind, start, stop, outline):
        """Where a group is on its slide and what is written in it: the place and the text of each shape."""
        data, found = self.data, {"place": None, "cells": [], "table": False}
        for _, _, start, stop in all_of(data, (0xF004,), start, stop) if kind == 0xF003 else [(0, 0, start, stop)]:
            text, corner = "", None
            for part, _, at_byte, end, _ in pieces_of(data, start, stop):
                if part == 0xF010 and found["place"] is None:
                    top, left, right, bottom = struct.unpack_from("<4h" if end - at_byte < 16 else "<4i", data, at_byte)
                    found["place"] = left, top, right, bottom
                elif part == 0xF00F:
                    corner = struct.unpack_from("<4i", data, at_byte)
                elif part == 0xF00D:
                    text = written_in(data, at_byte, end, outline)[0]
                elif part == 0xF122:
                    found["table"] |= any(short(data, one) & 0x3FFF == 0x39F for one in range(at_byte, end - 5, 6))
            corner = corner or (found["place"] if kind == 0xF004 else None)
            if text and corner:
                found["cells"].append((*corner, text))
        return found


def mail_policy():
    """How the head of a mail is read: with the lines that name people as they stand, as Python stumbles over some of them."""
    from email.headerregistry import HeaderRegistry, UnstructuredHeader
    from email.policy import default

    lines = HeaderRegistry()
    for name in ("from", "to", "cc", "date"):
        lines.map_to_type(name, UnstructuredHeader)
    return default.clone(header_factory=lines)


def as_mail(body):
    """A mail saved by Outlook as one that every program can read."""
    from email.message import EmailMessage

    box = Box(body)
    about = box.read("__properties_version1.0")
    facts = {long(about, place): about[place + 8:place + 16] for place in range(32, len(about) - 15, 16)}
    page = long(facts[0x3FDE0003]) if 0x3FDE0003 in facts else 1252

    def said(number, above=""):
        if wide := box.read(f"{above}__substg1.0_{number}001F"):
            return wide.decode("utf-16-le", "replace")
        raw = box.read(f"{above}__substg1.0_{number}001E")
        try:
            return raw.decode(CODE_PAGES.get(page, f"cp{page}"), "replace")
        except LookupError:
            return raw.decode("cp1252", "replace")

    mail, address = EmailMessage(mail_policy()), next((one for one in (said("5D01"), said("0C1F")) if re.match("[^/ ]+@", one)), "")
    when = next((facts[key] for key in (0x00390040, 0x0E060040) if key in facts), None)
    who = said("0C1A")
    for key, one in (
        ("From", f"{who} <{address}>" if address and address != who else who or address), ("To", said("0E04")), ("Cc", said("0E03")), ("Subject", said("0037")),
        ("Date", (datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=struct.unpack("<Q", when)[0] // 10)).strftime("%a, %d %b %Y %H:%M:%S +0000") if when else ""),
    ):
        if one := " ".join(one.replace("\0", "").split()):
            mail[key] = one
    mail.set_content(said("1000"))
    page_of_it = said("1013") or box.read("__substg1.0_10130102")
    if page_of_it:
        mail.add_alternative(page_of_it if isinstance(page_of_it, str) else letters.read(page_of_it), subtype="html")
    for above in sorted({called.rpartition("/")[0] + "/" for called in box.files if called.startswith("__attach_version1.0_#") and called.count("/") == 1}):
        kind = (said("370E", above) or "application/octet-stream").split("/")
        name, mark = said("3707", above) or said("3704", above) or said("3001", above) or "attachment", said("3712", above)
        mail.add_attachment(box.read(f"{above}__substg1.0_37010102"), maintype=kind[0], subtype=kind[-1], filename=name.replace("\0", ""), cid=f"<{mark}>" if mark else None)
    return mail
