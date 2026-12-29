"""Reads RTF files, which are one long row of commands and letters: their text and tables, and also the notes, page edges and pictures in them, which macOS
leaves out."""
import re
import struct

from lxml import etree

import signs
from office import PICTURE, grid, has_words, made, say, words_of

TOKEN = re.compile(rb"\\([a-zA-Z]{1,32})(-?\d{1,10})? ?|\\'([0-9a-fA-F]{2})|\\([^a-zA-Z])|([{}])|[\r\n]+|([^\\{}\r\n]+)")
# How a font for a script stores its letters. The second kind only has signs.
CHARSETS = {
    0: "cp1252", 2: "latin-1", 77: "mac_roman", 128: "cp932", 129: "cp949", 130: "johab", 134: "gb18030", 136: "big5hkscs", 161: "cp1253", 162: "cp1254", 163: "cp1258",
    177: "cp1255", 178: "cp1256", 186: "cp1257", 204: "cp1251", 222: "cp874", 238: "cp1250",
}
SIGNS = {
    "tab": " ", "emdash": "\u2014", "endash": "\u2013", "emspace": " ", "enspace": " ", "qmspace": " ", "bullet": "\u2022", "lquote": "\u2018", "rquote": "\u2019",
    "ldblquote": "\u201c", "rdblquote": "\u201d", "zwj": "\u200d", "zwnj": "\u200c", "~": " ", "_": "-", "\\": "\\", "{": "{", "}": "}",
}
# Groups with nothing to read in them, and those that have pictures and shapes again for older programs.
SKIPPED = set("""colortbl listtable listoverridetable revtbl rsidtbl filetbl fldtype sp sn sv ftnsep ftnsepc ftncn aftnsep aftnsepc aftncn template pn
    bkmkstart bkmkend objdata objclass objname atrfstart atrfend atndate atnref xe tc tcn rxe txe nonesttables nesttableprops private""".split())
AGAIN = {"nonshppict", "shprslt"}
# Some groups are marked as such that a program may leave out, although there is something to read in them.
READ_ANYWAY = {"shppict", "shpinst", "fldinst", "annotation", "atnauthor", "atnid", "footnote", "ud", "pntext"}
TWO_BYTES = {"cp932", "cp949", "johab", "gb18030", "big5hkscs"}
PICTURES = {"pngblip": "png", "jpegblip": "jpg", "emfblip": "emf", "wmetafile": "wmf"}


class Flow:
    """Text that runs through one place: the pages themselves, their edges or a note."""

    def __init__(self):
        self.page, self.line, self.box, self.cells, self.rows = made("div"), made("p"), made("div"), [], []

    def end_line(self, in_table, level=0):
        """Ends a paragraph. The first one after a table ends that too."""
        line, self.line = self.line, made("p")
        if not in_table:
            self.end_table()
        if has_words(line):
            if level and not in_table and len(words_of(line)) <= 200:
                line.tag = f"h{min(level, 6)}"
            (self.box if in_table else self.page).append(line)

    def end_cell(self):
        self.end_line(True)
        self.cells.append(self.box)
        self.box = made("div")

    def end_row(self, places):
        """Ends a row of a table. `places` has the left edge of each cell and how it goes together with others."""
        if len(self.box):
            self.cells.append(self.box)
            self.box = made("div")
        places += [(places[-1][0] + 1 + n if places else n, "") for n in range(len(self.cells) - len(places))]
        self.rows.append([(left, cell) for (left, together), cell in zip(places, self.cells) if not together or has_words(cell)])
        self.cells = []

    def end_table(self):
        if self.cells or len(self.box):
            self.end_row([])
        if self.rows:
            edges = sorted({left for row in self.rows for left, _ in row})
            for row in self.rows:
                for _, cell in row:
                    cell.tag = "td"
            self.page.append(grid([[(edges.index(left), cell) for left, cell in row] for row in self.rows]))
            self.rows = []

    def end(self):
        self.end_line(False)
        return self.page


class Rich:
    def __init__(self, body):
        self.title, self.fonts, self.styles, self.pictures = None, {}, {}, {}
        self.notes, self.comments, self.edges, self.hidden, self.deleted = [], [], {"header": [], "footer": []}, [], []
        self.usual, self.first_font, self.bytes, self.half, self.who = "cp1252", None, b"", "", ""
        self.body = Flow()
        self.go_through(body)

    def go_through(self, body):
        state = {"flow": self.body, "to": "text", "font": None, "skip": 1, "hidden": False, "deleted": False, "link": None, "in_table": False, "level": 0, "beside": None}
        above, starred, left_out, at_byte = [], False, 0, 0
        places, together, row_start = [], "", 0
        while found := TOKEN.search(body, at_byte):
            at_byte = found.end()
            word, count, code, sign, brace, text = found.groups()
            if not (code or text) or left_out:
                self.decode(state)
            if brace == b"{":
                above.append(state)
                state, starred, left_out = {key: said for key, said in state.items() if key != "end"}, False, 0
                if state["to"] == "both":
                    # The same words come twice, and the second time so that all letters are kept.
                    state["to"] = "text" if body.startswith(b"\\*\\ud", at_byte) else "skip"
                continue
            if brace == b"}":
                left_out = 0
                ended, state = state, above.pop() if above else state
                if ended.get("end"):
                    ended["end"](ended)
                continue
            if left_out and (code or word or sign):
                left_out -= 1
                continue
            if code:
                if state["to"] in ("text", "fonts", "styles", "title", "who", "field"):
                    self.bytes += bytes([int(code, 16)])
                continue
            if text:
                text, left_out = text[left_out:], max(0, left_out - len(text))
                if text.isascii() and not (self.bytes and self.letters(state) in TWO_BYTES):
                    self.decode(state)
                    self.add(state, text.decode())
                else:
                    self.bytes += text
                continue
            word = (word or sign or b"").decode("latin-1")
            count = int(count) if count else None
            if word == "*":
                starred = True
                continue
            if starred:
                starred = False
                if word not in READ_ANYWAY:
                    state["to"] = "again"
                    continue
            if word == "bin":
                state["raw"] = body[at_byte:at_byte + (count or 0)]
                at_byte += count or 0
            elif state["to"] == "again" or word in AGAIN:
                state["to"] = "again"
            elif state["to"] == "skip" and word != "pict" or word in SKIPPED:
                state["to"] = "skip"
            elif word == "u":
                # Signs with high numbers come in two halves.
                letter = self.half + chr((count or 0) % 65536)
                self.half = letter if "\ud800" <= letter[-1] < "\udc00" else ""
                self.add(state, "" if self.half else letter.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace"))
                left_out = state["skip"]
            elif word == "uc":
                state["skip"] = count or 0
            elif word in SIGNS:
                self.add(state, SIGNS[word])
            elif word in ("ansicpg", "mac", "pc", "pca"):
                self.usual = {"mac": "mac_roman", "pc": "cp437", "pca": "cp850"}.get(word, f"cp{count}")
            elif word == "deff":
                self.first_font = count
            elif word == "fonttbl":
                state["to"] = "fonts"
            elif word == "stylesheet":
                state["to"] = "styles"
            elif word == "info":
                state["to"] = "about"
            elif word == "title" and state["to"] == "about":
                state.update(to="title", end=lambda _: setattr(self, "title", " ".join((self.title or "").split()) or None))
            elif state["to"] == "about":
                state["to"] = "skip"
            elif word == "f" and state["to"] == "fonts":
                state["font"] = count
                self.fonts[count] = {"name": "", "charset": None}
            elif word in ("fcharset", "cpg") and state["to"] == "fonts" and state["font"] in self.fonts:
                self.fonts[state["font"]]["charset"] = CHARSETS.get(count) if word == "fcharset" else f"cp{count}"
            elif word == "s" and state["to"] == "styles":
                state["style"] = self.styles[count] = {"name": "", "level": 0}
            elif word == "outlinelevel" and state["to"] == "styles" and "style" in state:
                state["style"]["level"] = (count or 0) + 1
            elif word == "f":
                state["font"] = count
            elif word == "plain":
                state.update(font=self.first_font, hidden=False, deleted=False, beside=None)
            elif word in ("v", "deleted"):
                state["hidden" if word == "v" else word] = count != 0
            elif state["to"] in ("fonts", "styles"):
                continue
            elif word in ("super", "sub", "nosupersub", "up", "dn"):
                state["beside"] = {"super": "sup", "sub": "sub"}.get(word) if count is None else {"up": "sup", "dn": "sub"}.get(word) if count else None
            elif word == "pard":
                state.update(in_table=False, level=0)
            elif word == "intbl":
                state["in_table"] = True
            elif word == "s":
                state["level"] = self.style(count)
            elif word == "outlinelevel":
                state["level"] = (count or 0) + 1 if (count or 0) < 9 else 0
            elif word in ("par", "sect", "page", "\n", "\r"):
                state["flow"].end_line(state["in_table"], state["level"])
            elif word in ("line", "softline", "nestrow"):
                etree.SubElement(state["flow"].line, "br")
            elif word == "nestcell":
                self.add(state, " | ")
            elif word == "cell":
                state["flow"].end_cell()
            elif word == "trowd":
                places, together, row_start = [], "", 0
            elif word == "trleft":
                row_start = count or 0
            elif word in ("clmrg", "clvmrg"):
                together = word
            elif word == "cellx":
                places.append((places[-1][2] if places else row_start, together, count or 0))
                together = ""
            elif word == "row":
                state["flow"].end_row([place[:2] for place in places])
            elif word == "upr":
                state["to"] = "both"
            elif word == "field":
                state["field"] = {"code": ""}
            elif word == "fldinst":
                state["to"] = "field"
            elif word == "fldrslt":
                to = re.search(r'HYPERLINK\s+"?((?:https?:|mailto:)[^"\s]+)', state.get("field", {}).get("code", ""))
                state.update(to="text", link=to[1] if to else state["link"])
            elif word == "footnote":
                self.notes.append(None)
                self.add(state, f"[{len(self.notes)}]")
                state.update(flow=Flow(), to="text", in_table=False, end=lambda ended, n=len(self.notes): self.keep_note(ended["flow"], n))
            elif word in ("atnauthor", "atnid"):
                self.who = ""
                state["to"] = "who"
            elif word == "annotation":
                state.update(flow=Flow(), to="text", in_table=False, end=lambda ended: self.comments.append(made("p", f"{' '.join(self.who.split()) or 'someone'}: {words_of(ended['flow'].end())}")))
            elif edge := re.fullmatch("(header|footer)[lrf]?", word):
                state.update(flow=Flow(), to="text", in_table=False, end=lambda ended, side=edge[1]: self.edges[side].append(ended["flow"].end()))
            elif word == "shptxt":
                state.update(flow=Flow(), to="text", in_table=False, end=lambda ended, page=state["flow"].page: page.extend(list(ended["flow"].end())))
            elif word == "pict":
                state.update(to="picture", hex=[], end=self.keep_picture)
            elif word in PICTURES and state["to"] == "picture":
                state["kind"] = PICTURES[word]
            elif word in ("picwgoal", "pichgoal"):
                state[word] = count
        self.decode(state)

    def style(self, n):
        """How deep a heading is that has this style, if it is one."""
        style = self.styles.get(n, {"name": "", "level": 0})
        called = re.match(r"\s*heading (\d)", style["name"], re.I)
        return style["level"] or (int(called[1]) if called else 0)

    def letters(self, state):
        """How the letters at this place are stored."""
        return self.fonts.get(state["font"] if state["font"] is not None else self.first_font, {}).get("charset") or self.usual

    def decode(self, state):
        """Adds the letters that came as mere numbers, of which many take two."""
        if self.bytes:
            raw, self.bytes = self.bytes, b""
            try:
                text = raw.decode(self.letters(state), "replace")
            except LookupError:
                text = raw.decode("cp1252", "replace")
            self.add(state, text)

    def add(self, state, text):
        to = state["to"]
        if to == "text":
            if state["deleted"] or state["hidden"]:
                (self.deleted if state["deleted"] else self.hidden).append(text)
                return
            font = self.fonts.get(state["font"], {}).get("name")
            say(state["flow"].line, text.translate(signs.meant_by(font)) if font else text, state["link"], state["beside"])
        elif to == "fonts" and state["font"] in self.fonts:
            self.fonts[state["font"]]["name"] += text.partition(";")[0]
        elif to == "styles" and "style" in state:
            state["style"]["name"] += text
        elif to == "title":
            self.title = (self.title or "") + text
        elif to == "who":
            self.who += text
        elif to == "field" and "field" in state:
            state["field"]["code"] += text
        elif to == "picture":
            state["hex"].append(text)

    def keep_note(self, flow, n):
        page = flow.end()
        if len(page):
            page[0].text = f"[{n}] {(page[0].text or '').lstrip()}"
        self.notes[n - 1] = page

    def keep_picture(self, state):
        digits, kind = re.sub("[^0-9a-fA-F]", "", "".join(state["hex"])), state.get("kind")
        raw = state.get("raw") or bytes.fromhex(digits[:len(digits) // 2 * 2])
        if not raw or not kind:
            return
        if kind == "wmf" and raw[:4] != b"\xd7\xcd\xc6\x9a":
            # Here its size stands outside of it.
            head = struct.pack("<IHhhhhHI", 0x9AC6CDD7, 0, 0, 0, min(state.get("picwgoal") or 6000, 32767), min(state.get("pichgoal") or 4500, 32767), 1440, 0)
            check = 0
            for part in struct.unpack("<10H", head):
                check ^= part
            raw = head + struct.pack("<H", check) + raw
        called = f"picture-{len(self.pictures) + 1}.{kind}"
        self.pictures[called] = raw
        state["flow"].line.append(made(PICTURE, name=called))

    def raw(self, called):
        return self.pictures.get(called, b"")

    def files(self):
        return iter(self.pictures.items())

    def parts(self):
        def once(pages):
            known = {}
            for page in pages:
                known.setdefault(words_of(page), page)
            return [page for page in known.values() if has_words(page)]

        yield from ((None, page) for page in once(self.edges["header"]))
        yield None, self.body.end()
        for label, pages in (("footnotes", [note for note in self.notes if note is not None]), ("at the bottom of its pages", once(self.edges["footer"])), ("comments", self.comments)):
            if pages:
                yield label, pages
        for label, words in (("deleted while changes were tracked", self.deleted), ("hidden", self.hidden)):
            yield label, " ".join("".join(words).split())
