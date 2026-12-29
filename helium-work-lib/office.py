"""Reads the files of office programs, e-books and saved mails. Each becomes a small page of headings, paragraphs and tables, in the order in which one
reads it, for `render` in web.py. The formats from before 2007 are opened by macOS itself."""
import gzip
import json
import posixpath
import re
import struct
import subprocess
import zipfile
import zlib
from base64 import b64decode
from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from html import escape, unescape
from io import BytesIO
from urllib.parse import unquote, urljoin

from lxml import etree, html

import markup
import old
import signs
from markup import raised, written
from office_preview import preview

# Stands for a picture until it is known what that says.
PICTURE = "x-picture"
XML = etree.XMLParser(recover=True, huge_tree=True, resolve_entities=False, no_network=True)
ARABIC = re.compile("[\u0621-\u064a]")
LETTER = re.compile(r"[^\W\d_]")
# Words, pictures, charts, diagrams and signs.
TO_READ = ("{*}t", "{*}blip", "{*}imagedata", "{*}chart", "{*}relIds", "{*}sym")
# How each of the old formats shows that it asks for a password.
LOCKED = re.compile(rb"(?s)\xec\xa5.{9}[\x01\x03\x05\x07\x09\x0b\x0d\x0f\x11\x13\x15\x17\x19\x1b\x1d\x1f]|\x09\x08.\0.{8,16}\x2f\0|\xdf\xc4\xd1\xf3")
# What programs call a sheet that nobody gave a name.
UNNAMED = re.compile(r"(?i)(?:sheet|\u0648\u0631\u0642\u0629|feuil|tabelle|hoja|foglio|planilha|blad|arkusz|\u043b\u0438\u0441\u0442)?\s*1?")
OLD_DRAWING = re.compile(r"(?i)\.(?:emf|wmf|emz|wmz)$")
MAIL = re.compile(rb"(?i)(?:from |(?:return-path|received|delivered-to|mime-version|from|to|message-id|date|subject|x-[\w-]+|snapshot-content-location):)")
ZIPPED = {
    "wordprocessingml.document.main": "docx", "wordprocessingml.template.main": "docx", "document.macroEnabled.main": "docx", "template.macroEnabledTemplate.main": "docx",
    "presentationml.presentation.main": "pptx", "presentationml.slideshow.main": "pptx", "presentationml.template.main": "pptx", "presentation.macroEnabled.main": "pptx",
    "slideshow.macroEnabled.main": "pptx", "spreadsheetml.sheet.main": "xlsx", "spreadsheetml.template.main": "xlsx", "sheet.macroEnabled.main": "xlsx",
}
OPEN = {"opendocument.text": "odt", "opendocument.spreadsheet": "ods", "opendocument.presentation": "odp", "epub+zip": "epub"}

# The formats a spreadsheet only gives the number of. How 14 and 22 look depends on where one is, so they stand for a date as such.
FORMATS = dict(pair.split("=", 1) for pair in """1=0|2=0.00|3=#,##0|4=#,##0.00|9=0%|10=0.00%|11=0.00E+00|14=yyyy-mm-dd|15=d-mmm-yy|16=d-mmm|17=mmm-yy|18=h:mm AM/PM|
19=h:mm:ss AM/PM|20=h:mm|21=h:mm:ss|22=yyyy-mm-dd h:mm|37=#,##0;(#,##0)|38=#,##0;(#,##0)|39=#,##0.00;(#,##0.00)|40=#,##0.00;(#,##0.00)|41=#,##0;(#,##0);"-"|
42=$#,##0;$(#,##0);$"-"|43=#,##0.00;(#,##0.00);"-"|44=$#,##0.00;$(#,##0.00);$"-"|45=mm:ss|46=[h]:mm:ss|47=mm:ss.0|48=0.0E+0""".replace("\n", "").split("|"))
MARKS = re.compile(r'"([^"]*)"|\\(.)|_.|\*.|\[\$([^\]-]*)[^\]]*\]|\[(?![hms]+\])[^\]]*\]', re.I)
TIMES = re.compile(r"(?i)\[h+\]|\[m+\]|\[s+\]|y+|m+|d+|h+|s+(?:\.0+)?|am/pm|a/p|.")
# A picture in one of Windows' newer drawings: how wide and high it is, how many bytes a row has, how its colors are stored, and whether it is a file.
PICTURE_IN = re.compile(rb"(?s)\x08\x40.\x05.{8}.\x10\xc0\xdb\x01\0\0\0(.{20})")
LINKS = '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{}</Relationships>'
LINK = '<Relationship Id="{}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/{}" Target="{}"/>'
PLACES = re.compile(r"[0#?][0#?,]*(?:\.[0#?]*,*)?|\.[0#?]+,*")


def kind_of(body):
    """What kind of file it is, going by what is in it, or nothing if it is none of those here."""
    if body[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(BytesIO(body)) as file:
                names = set(file.namelist())
                if "[Content_Types].xml" in names:
                    types = file.read("[Content_Types].xml").decode("utf-8", "replace")
                    if "fixeddocumentsequence" in types:
                        return "xps"
                    return next((kind for part, kind in ZIPPED.items() if part in types), "zip")
                if "mimetype" in names:
                    said = file.read("mimetype")[:200].decode("latin-1")
                    return next((kind for part, kind in OPEN.items() if part in said), "zip")
                files = [name for name in names if not name.endswith("/")]
                return "cbz" if files and all(re.search(r"(?i)\.(?:jpe?g|png|gif|webp)$|comicinfo\.xml$", name) for name in files) else "zip"
        except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, KeyError):
            return "damaged"
    if body.startswith((old.START, *old.BARE)):
        return old.kind_of(body)
    if body[:5] == b"{\\rtf":
        return "rtf"
    if body[60:68] == b"BOOKMOBI":
        return "mobi"
    if b"<FictionBook" in body[:1000]:
        return "fb2"
    if body.lstrip()[:1] == b"{":
        return "notebook" if b'"nbformat"' in body else "view" if body.startswith(b'{"driveView":') else None
    head = re.split(rb"\r?\n\r?\n", body[:50_000].lstrip(), maxsplit=1)[0]
    lines = {said.lower() for said in re.findall(rb"(?im)^(from|to|date|subject|message-id|received|return-path|mime-version|content-type):", head)}
    return "mail" if MAIL.match(head) and (b"mime-version" in lines or len(lines) > 3) else None


def opened(body, kind):
    """The file with its `title`, and with `parts()`: what to call each, if anything, and the text or the page that it has."""
    if kind in ("locked", "damaged"):
        raise RuntimeError("it is locked with a password" if kind == "locked" else "it is damaged, or not all of it came")
    if kind == "rtf":
        import rtf

        return rtf.Rich(body)
    readers = {"docx": Word, "pptx": Slides, "xlsx": Sheets, "odt": Open, "ods": Open, "odp": Open, "epub": Book, "fb2": Tale, "mail": Mail, "msg": Mail, "zip": Archive, "xls": OldSheets, "notebook": Notebook, "view": View}
    return readers[kind](body) if kind in readers else Old(body, kind)


def name(el):
    return el.tag.rpartition("}")[2] if isinstance(el.tag, str) else ""


def at(el, path):
    """The first element on a path below another, whatever their namespaces."""
    return None if el is None else el.find("/".join(part if part.startswith(".") or not part else "{*}" + part for part in path.split("/")))


def chosen(el):
    """What to take of something that is there in a newer and an older form: the newer one, unless there is nothing in it to read."""
    forms = [form for form in el if name(form) in ("Choice", "Fallback")]
    return next((form for form in forms if next(form.iter(*TO_READ), None) is not None), made("div"))


def value(el, key="val", default=None):
    """An attribute, whatever its namespace."""
    return default if el is None else next((said for full, said in el.attrib.items() if full.rpartition("}")[2] == key), default)


def link_of(el):
    """The number by which something refers to another part of the file. It can have one of its own as well."""
    return next((said for full, said in el.attrib.items() if re.search(r"/relationships\}(?:id|embed|link|pict)$", full)), None) if el is not None else None


def number(said, default=0):
    try:
        return int(float(said))
    except (TypeError, ValueError):
        return default


def is_on(el):
    """Whether a switch is there and not turned off."""
    return el is not None and value(el, default="1") not in ("0", "false", "off", "none")


def made(tag, text="", **about):
    el = html.Element(tag, about)
    el.text = text or None
    return el


def say(el, text, link=None, beside=None):
    """Adds text to the end of an element, as part of a link if it is one. What stands raised or lowered `beside` the line comes with "sup" or "sub"."""
    for tag, about in (("a", {"href": link} if link and text else None), (beside, {} if beside and text.strip() else None)):
        if about is not None:
            last = el[-1] if len(el) else None
            if last is None or last.tag != tag or last.get("href") != about.get("href") or last.tail:
                last = etree.SubElement(el, tag, about)
            el = last
    if len(el):
        el[-1].tail = (el[-1].tail or "") + text
    else:
        el.text = (el.text or "") + text


def words_of(el):
    """The words of an element in one line."""
    return " ".join("".join(f"{'' if part.tag in ('span', 'a', 'sup', 'sub') else ' '}{part.text or ''}{part.tail or ''}" for part in el.iter() if isinstance(part.tag, str)).split())


def has_words(el):
    return any(part.strip() for part in el.itertext()) or el.tag == PICTURE or el.find(f".//{PICTURE}") is not None


def is_from_right(text):
    return len(ARABIC.findall(text)) > 0.3 * len(LETTER.findall(text))


def grid(rows):
    """A table from its rows, each given as cells with the column they start in. Columns in which nothing starts only serve the layout."""
    used = sorted({column for row in rows for column, cell in row if has_words(cell)})
    table = made("table")
    if len(used) == 1:
        # A box around some text rather than a table.
        table.tag = "div"
        for row in rows:
            for _, cell in row:
                if has_words(cell):
                    cell.tag = "div"
                    table.append(cell)
        return table
    for row in rows:
        cells, line = {column: cell for column, cell in reversed(row) if has_words(cell)}, etree.SubElement(table, "tr")
        for column in used if cells else ():
            if column <= max(cells):
                line.append(cells.get(column, made("td")))
    return table


def in_order(boxes, from_right):
    """What stands on a slide in the order one reads it: parted wherever a straight line fits between, first from top to bottom and then across. Each
    box has its edges before what is in it."""
    for low, high in ((1, 3), (0, 2)) if len(boxes) > 1 else ():
        groups, end = [], None
        for box in sorted(boxes, key=lambda box: box[low]):
            # Boxes are often a bit larger than what is in them.
            if groups and box[low] < end - 0.15 * min(box[high] - box[low], end - groups[-1][-1][low]):
                groups[-1].append(box)
                end = max(end, box[high])
            else:
                groups.append([box])
                end = box[high]
        if len(groups) > 1:
            return [box for group in (reversed(groups) if low == 0 and from_right else groups) for box in in_order(group, from_right)]
    return sorted(boxes, key=lambda box: (box[1], -box[2] if from_right else box[0]))


def formula(el):
    """A formula from an office program in the way of TeX."""
    def of(part):
        return "".join(formula(child) for child in el if name(child) == part)

    kind = name(el)
    if kind == "t":
        return el.text or ""
    if kind == "f":
        return rf"\frac{{{of('num')}}}{{{of('den')}}}"
    if kind in ("sSup", "sSub", "sSubSup", "sPre"):
        low, high = of("sub"), of("sup")
        raised = (f"_{{{low}}}" if low else "") + (f"^{{{high}}}" if high else "")
        return raised + of("e") if kind == "sPre" else of("e") + raised
    if kind == "rad":
        return rf"\sqrt{f'[{degree}]' if (degree := of('deg')) else ''}{{{of('e')}}}"
    if kind == "nary":
        low, high = of("sub"), of("sup")
        return value(at(el, "naryPr/chr"), default="∫") + (f"_{{{low}}}" if low else "") + (f"^{{{high}}}" if high else "") + f" {of('e')}"
    if kind == "d":
        around = at(el, "dPr")
        parts = [formula(child) for child in el if name(child) == "e"]
        return value(at(around, "begChr"), default="(") + value(at(around, "sepChr"), default="|").join(parts) + value(at(around, "endChr"), default=")")
    if kind == "m" and at(el, "mr") is not None:
        return r" \\ ".join(" & ".join(formula(cell) for cell in row if name(cell) == "e") for row in el if name(row) == "mr")
    if kind in ("limLow", "limUpp"):
        return f"{of('e')}{'_' if kind == 'limLow' else '^'}{{{of('lim')}}}"
    if kind == "acc":
        return of("e") + value(at(el, "accPr/chr"), default="\u0302")
    return "" if kind.endswith("Pr") else "".join(map(formula, el))


def shown(said, code):
    """A number as a cell with this format shows it, and with the format of a date as that."""
    amount = float(said)
    if code in (None, "", "General", "@"):
        return str(int(amount)) if amount == int(amount) and abs(amount) < 1e15 else f"{amount:.10G}"
    literal = []

    def keep(found):
        literal.append(found[1] or found[2] or found[3] or "")
        return chr(0xE000 + len(literal) - 1)

    # What stands in quotes and the like is put back at the end, so that none of it counts for a format.
    chosen = re.findall(r"\[([<>=]+)(-?[\d.]+)\]", code)
    parts = MARKS.sub(keep, code).split(";")
    if chosen:
        compare = {"<": amount.__lt__, ">": amount.__gt__, "=": amount.__eq__, "<=": amount.__le__, ">=": amount.__ge__, "<>": amount.__ne__}
        which = next((n for n, (sign, than) in enumerate(chosen) if sign in compare and compare[sign](float(than))), len(chosen))
        part, minus = parts[min(which, len(parts) - 1)], amount < 0
    elif amount < 0 and len(parts) > 1 and parts[1]:
        part, minus = parts[1], False
    elif amount == 0 and len(parts) > 2:
        part, minus = parts[2], False
    else:
        part, minus = parts[0], amount < 0

    def back(text):
        return re.sub("[\ue000-\uefff]", lambda found: literal[ord(found[0]) - 0xE000], text).strip()

    if "general" in part.lower():
        return ("-" if minus else "") + back(re.sub("(?i)general", shown(str(abs(amount)), None), part))
    if re.search("(?i)[ymdhs]", part):
        return back(moment(amount, part))
    if not (place := PLACES.search(part)):
        return back(part)
    digits, amount = place[0], abs(amount)
    whole, _, rest = digits.partition(".")
    amount *= 100 ** part.count("%")
    amount /= 1000 ** (len(digits) - len(digits.rstrip(",")))
    most, least, padded = len(re.sub("[^0#?]", "", rest)), rest.count("0"), len(re.sub("[^0]", "", whole))
    if power := re.search(r"[eE]([+-])0+", part):
        text = f"{amount:.{most}E}"
        part = part.replace(power[0], "")
    elif re.search(r"[?#]/[?#\d]", part):
        return ("-" if minus else "") + f"{amount:.10g}"
    else:
        # Halves go up, and only the first 15 digits count, as in every spreadsheet.
        text = f"{Decimal(f'{amount:.15g}').quantize(Decimal(1).scaleb(-most), ROUND_HALF_UP):{',' if ',' in whole.rstrip(',') else ''}f}"
        if most > least:
            text = text[:-(most - least)] + text[-(most - least):].rstrip("0")
            text = text.removesuffix(".") if not least else text
        text = text.zfill(padded + len(text) - len(text.partition(".")[0])) if padded > 1 else text
        text = text[1:] if not padded and text.partition(".")[0] == "0" else text
    return ("-" if minus else "") + back(part.replace(digits, text, 1))


def counted(said, code, late):
    """A number as its cell shows it, in a file whose days start `late`."""
    is_time = late and code and re.search(r"(?i)[yd]", MARKS.sub("", code))
    return shown(str(float(said) + late) if is_time else said, code)


def in_columns(rows):
    """The cells of a sheet, given by row and column, line by line. Columns that are empty all the way down are left out."""
    rows = [cells for cells in rows if cells]
    used = sorted({column for cells in rows for column in cells})
    lines = (re.sub(" +", " ", " | ".join(cells.get(column, "") for column in used if column <= max(cells))).strip() for cells in rows)
    # Some rows have a value far to the right.
    return "\n".join(re.sub(r"\|(?: \|){10,}", lambda gap: f"| ({gap[0].count('|') - 1} empty) |", line) for line in lines)


def moment(amount, code):
    """A point in time, given in days, in the format of a cell."""
    try:
        # Spreadsheets take 1900 for a leap year.
        when = datetime(1899, 12, 30) + timedelta(days=amount + (0 < amount < 60))
    except OverflowError:
        return f"{amount:.10g}"
    exact, when = when, when + timedelta(milliseconds=500)
    signs_in, out, half = TIMES.findall(code), [], re.search("(?i)am/pm|a/p", code)
    seconds = round(amount * 86400)
    for n, sign in enumerate(signs_in):
        kind, long = sign.lower().strip("[]")[:1], len(sign)
        before = next((other.lower().strip("[]")[:1] for other in reversed(signs_in[:n]) if other.strip("[]")[:1].lower() in "ymdhs" and other.strip()), "")
        after = next((other.lower().strip("[]")[:1] for other in signs_in[n + 1:] if other.strip("[]")[:1].lower() in "ymdhs" and other.strip()), "")
        if len(sign) == 1 and not re.match("(?i)[ymdhs]", sign):
            out.append(sign)
        elif sign.lower() in ("am/pm", "a/p"):
            out.append(when.strftime("%p"))
        elif sign.startswith("["):
            out.append(str(seconds // {"h": 3600, "m": 60, "s": 1}[kind]))
        elif kind == "y":
            out.append(f"{when.year}" if long > 2 else f"{when.year % 100:02}")
        elif kind == "m" and (before == "h" or after == "s"):
            out.append(f"{when.minute:0{min(long, 2)}}")
        elif kind == "m":
            out.append(f"{when.month:0{long}}" if long < 3 else when.strftime("%b" if long == 3 else "%B")[: 1 if long == 5 else None])
        elif kind == "d":
            out.append(f"{when.day:0{long}}" if long < 3 else when.strftime("%a" if long == 3 else "%A"))
        elif kind == "h":
            out.append(f"{(when.hour % 12 or 12) if half else when.hour:0{min(long, 2)}}")
        else:
            whole, _, rest = sign.partition(".")
            out.append(f"{when.second if not rest else exact.second:0{len(whole)}}" + (f".{exact.microsecond // 10 ** (6 - len(rest)):0{len(rest)}}" if rest else ""))
    return "".join(out)


def picture_in(body):
    """The picture that is all there is in some drawings of Windows, where macOS shows nothing."""
    kinds, at_byte = set(), 0
    while at_byte + 8 <= len(body) and body[:4] == b"\1\0\0\0":
        kind, size = struct.unpack("<II", body[at_byte:at_byte + 8])
        kinds.add(kind)
        at_byte += max(size, 8)
    found = PICTURE_IN.search(body) if kinds and kinds <= {1, 14, 70} else None
    if not found:
        return None
    width, height, stride, colors, is_file = struct.unpack("<5i", found[1])
    if is_file:
        return body[found.end():]
    from PIL import Image

    order = "BGRA" if colors in (0x26200A, 0xE200B) else "BGR" if colors == 0x21808 else "BGRX"
    out = BytesIO()
    Image.frombytes("RGBA" if order == "BGRA" else "RGB", (width, height), body[found.end():found.end() + stride * height], "raw", order, stride).save(out, "PNG")
    return out.getvalue()


def old_drawings(pictures):
    """Drawings in the old formats of Windows, by name, as PDFs or pictures. macOS draws them only as part of a file, so a small Word file is made for
    them."""
    pictures = {name: gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body for name, body in pictures.items()}
    whole = {name: picture for name, body in pictures.items() if (picture := picture_in(body))}
    pictures = {name: body for name, body in pictures.items() if name not in whole}
    file, lines, links = BytesIO(), [], []
    with zipfile.ZipFile(file, "w") as word:
        for n, body in enumerate(pictures.values(), 1):
            kind, width, height = "wmf", 4_000_000, 3_000_000
            if body[:4] == b"\1\0\0\0":
                left, top, right, bottom = struct.unpack("<4i", body[24:40])
                kind, width, height = "emf", (right - left) * 360, (bottom - top) * 360
            elif body[:4] == b"\xd7\xcd\xc6\x9a":
                left, top, right, bottom, inch = struct.unpack("<4hH", body[6:16])
                width, height = (abs(side) * 914_400 // max(1, inch) for side in (right - left, bottom - top))
            size = f'cx="{max(9525, width)}" cy="{max(9525, height)}"'
            word.writestr(f"word/media/{n}.{kind}", body)
            links.append(LINK.format(f"r{n}", "image", f"media/{n}.{kind}"))
            lines.append(f"""<w:p><w:r><w:t>{n}</w:t></w:r><w:r><w:drawing><wp:inline><wp:extent {size}/><wp:docPr id="{n}" name="{n}"/><a:graphic><a:graphicData
                uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic><pic:nvPicPr><pic:cNvPr id="{n}" name="{n}"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip
                r:embed="r{n}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext {size}/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom>
                </pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>""")
        word.writestr("[Content_Types].xml", """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels"
            ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="emf" ContentType="image/x-emf"/><Default Extension="wmf"
            ContentType="image/x-wmf"/><Override PartName="/word/document.xml"
            ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>""")
        word.writestr("_rels/.rels", LINKS.format(LINK.format("r1", "officeDocument", "word/document.xml")))
        word.writestr("word/_rels/document.xml.rels", LINKS.format("".join(links)))
        word.writestr("word/document.xml", f"""<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
            xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
            xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><w:body>{"".join(lines)}</w:body>
            </w:document>""")
    found, names = preview(file.getvalue(), "docx") if pictures else {}, [*pictures]
    for el in html.document_fromstring(found.get("Preview.html") or "<p>").iter("img"):
        n = number("".join(el.xpath("ancestor::p[1]//text()")).strip())
        if 0 < n <= len(names) and el.get("src") in found:
            whole[names[n - 1]] = found[el.get("src")]
    return whole


class Parts:
    """A file that is an archive of others, most of them XML."""

    def __init__(self, body):
        self.zip = zipfile.ZipFile(BytesIO(body))
        self.names = {found.lower(): found for found in self.zip.namelist()}
        # E-books from shops say in a file of its own what is locked in them, and fonts that are can be left alone.
        self.damaged = False
        self.locked = any(not re.search(r"(?i)\.(?:[ot]tf|woff2?)$", value(el, "URI", "")) for el in (self.xml("META-INF/encryption.xml") if "meta-inf/encryption.xml" in self.names else ()) for el in el.iter("{*}CipherReference"))
        self.title = None

    def raw(self, part):
        found = self.names.get((part or "").lower())
        try:
            return self.zip.read(found) if found else b""
        except RuntimeError:
            self.locked = True
            return b""
        except (zipfile.BadZipFile, zlib.error, EOFError):
            self.damaged, pieces = True, []
        # What comes before the damage is still good.
        try:
            with self.zip.open(found) as file:
                while piece := file.read(4096):
                    pieces.append(piece)
        except (zipfile.BadZipFile, zlib.error, EOFError):
            pass
        return b"".join(pieces)

    def xml(self, part):
        raw = self.raw(part)
        return etree.fromstring(raw, XML) if raw else None

    def files(self):
        """The pictures in the file: what each is called there, and what it is."""
        for found in self.zip.namelist():
            if re.search(r"(?i)\.(?:jpe?g|png|gif|bmp|tiff?|webp|heic|svg|emf|wmf|emz|wmz|jp2)$", found) and "thumbnail" not in found.lower():
                yield found, self.raw(found)


class Office(Parts):
    """What the files of Microsoft's programs since 2007 have in common."""

    def __init__(self, body, main):
        super().__init__(body)
        self.main = next((to for kind, to in self.relations("").values() if kind == "officeDocument"), main)
        about = self.xml("docProps/core.xml")
        self.title = (at(about, "title").text or "").strip() or None if at(about, "title") is not None else None
        self.here, self.links = "", {}

    def relations(self, part):
        """What a part refers to: the kind and the place of each by its number."""
        folder, _, file = part.rpartition("/")
        found = self.xml(f"{folder}/_rels/{file}.rels".lstrip("/"))
        out = {}
        for el in found if found is not None else ():
            to = value(el, "Target", "")
            if value(el, "TargetMode") != "External":
                to = posixpath.normpath(posixpath.join(folder, unquote(to))) if not to.startswith("/") else to[1:]
            out[value(el, "Id")] = value(el, "Type", "").rpartition("/")[2], to
        return out

    def go_to(self, part):
        """Opens a part and what it refers to."""
        self.here, self.links = part, self.relations(part)
        return self.xml(part)

    def files(self):
        # Each drawing is there as a picture as well.
        return (found for found in super().files() if not found[0].lower().endswith(".svg"))

    def of_kind(self, kind):
        return [to for found, to in self.links.values() if found == kind]

    def address(self, number):
        kind, to = self.links.get(number, ("", ""))
        return to if kind == "hyperlink" and re.match(r"(?i)https?:|mailto:", to) else None

    def picture(self, number, into, about=""):
        to = self.links.get(number, ("", ""))[1]
        if to.lower() in self.names:
            into.append(made(PICTURE, name=self.names[to.lower()], about=about))

    def chart(self, part, into):
        """A chart as the table that it shows."""
        chart = self.xml(part)
        if chart is None:
            return
        titles = " ".join(" ".join(self.words(el).split()) for el in chart.iter("{*}title"))
        if titles or next(chart.iter("{*}ser", "{*}series"), None) is not None:
            names = [" ".join("".join(el.itertext("{*}v", "{*}t")).split()) for el in chart.iterfind(".//{*}ser/{*}tx")]
            into.append(made("p", f"[chart] {titles or ', '.join(filter(None, names))}"))

        def points(el):
            """The values in a row of data, by their number. Groups of names come from the innermost to the outermost."""
            levels = [level for level in el.iter("{*}lvl")] if el is not None else []
            found = []
            for level in levels or ([el] if el is not None else []):
                code = value(level, "formatCode") or getattr(next(level.iter("{*}formatCode"), None), "text", None)
                points = {}
                for point in level.iter("{*}pt"):
                    said = "".join(point.itertext()).strip()
                    if code and re.fullmatch(r"-?[\d.]+(?:[eE][+-]?\d+)?", said):
                        said = shown(said, code)
                    points[number(value(point, "idx"))] = said
                found.append(points)
            if len(found) < 2:
                return found[0] if found else {}
            names, last = {}, [""] * len(found)
            for n in sorted(found[0]):
                last = [level.get(n, old) for level, old in zip(found, last)]
                names[n] = " ".join(filter(None, reversed(last)))
            return names

        series = []
        for one in chart.iter("{*}ser"):
            title, sources = at(one, "tx"), [el.text or "" for data in ("val", "yVal") for el in (at(one, data) if at(one, data) is not None else ()) for el in el.iter("{*}f")]
            if part.startswith("xl/") and sources and not any("[" in source for source in sources):
                # In a workbook the numbers are in the sheets already, unless they come from another one.
                continue
            head = " ".join("".join(title.itertext("{*}v", "{*}t")).split()) if title is not None else ""
            names = points(next((el for el in (at(one, "cat"), at(one, "xVal")) if el is not None), None))
            series.append((head, names, points(next((el for el in (at(one, "val"), at(one, "yVal")) if el is not None), None))))
        data = {value(el, "id"): el for el in chart.iter("{*}data") if value(el, "id") is not None}
        for one in chart.iter("{*}series"):
            # The kinds of charts that came in 2016.
            source = data.get(value(at(one, "dataId")))
            title = at(one, "tx")
            series.append(("".join(title.itertext("{*}v")) if title is not None else "", points(at(source, "strDim")), points(at(source, "numDim"))))
        while series:
            names = series[0][1]
            same = [one for one in series if one[1] == names or not one[1]]
            series = [one for one in series if one not in same]
            rows = [[(0, made("td")), *((n, made("td", head)) for n, (head, *_) in enumerate(same, 1))]]
            for place in sorted({*names, *(place for *_, values in same for place in values)}):
                rows.append([(0, made("td", names.get(place, str(place + 1)))), *((n, made("td", values.get(place, ""))) for n, (*_, values) in enumerate(same, 1))])
            into.append(grid(rows))

    def diagram(self, numbers, into):
        """The words of a diagram, as a list."""
        points = self.xml(self.links.get(value(numbers, "dm"), ("", ""))[1])
        if points is None:
            return
        words = {value(el, "modelId"): " ".join(self.words(el).split()) for el in points.iter("{*}pt") if value(el, "type", "node") in ("node", "asst", "doc")}
        below, known = {}, set()
        for el in points.iter("{*}cxn"):
            if value(el, "type", "parOf") == "parOf":
                below.setdefault(value(el, "srcId"), []).append((number(value(el, "srcOrd")), value(el, "destId")))

        def go_down(one, depth):
            if one in known:
                return
            known.add(one)
            if words.get(one):
                self.point(words[one], depth, into)
            for _, other in sorted(below.get(one, [])):
                go_down(other, depth + bool(words.get(one)))

        under = {other for some in below.values() for _, other in some}
        for one in [*(one for one in words if one not in under), *words]:
            go_down(one, 0)

    def words(self, el):
        """All that is written in a part of a drawing."""
        return " ".join("".join(part.text or "" for part in line.iter("{*}t")) for line in el.iter("{*}p")) or "".join(part.text or "" for part in el.iter("{*}v"))

    def point(self, line, depth, into):
        """Adds a line to a list."""
        item = made("li", line) if isinstance(line, str) else line
        for _ in range(depth + 1):
            box = made("ul")
            box.append(item)
            item = box
        into.append(item)

    def drawn(self, el, into, boxes=None):
        """What a drawing has in it: words in boxes, pictures, charts and diagrams."""
        for child in el:
            kind = name(child)
            if kind == "AlternateContent":
                self.drawn(chosen(child), into, boxes)
            elif kind in ("blip", "imagedata"):
                # A drawing comes with a picture of it, which has its words only for the eye.
                drawing = next(child.iter("{*}svgBlip"), None)
                about = next((said for above in child.iterancestors("{*}pic", "{*}inline", "{*}anchor") for el in above.iter("{*}cNvPr", "{*}docPr") if (said := value(el, "descr"))), "")
                self.picture(link_of(drawing if b"<text" in self.raw(self.links.get(link_of(drawing), ("", ""))[1]) else child), into, about)
            elif kind == "chart" and link_of(child) in self.links:
                self.chart(self.links[link_of(child)][1], into)
            elif kind == "relIds":
                self.diagram(child, into)
            elif kind == "textpath" and value(child, "string"):
                into.append(made("p", value(child, "string")))
            elif kind == "txbxContent" and boxes:
                boxes(child, into)
            elif kind == "txBody":
                self.lines(child, into)
            else:
                self.drawn(child, into, boxes)

    def lines(self, body, into, bullet=None):
        """The paragraphs in a box of a drawing."""
        counts = {}
        for p in body.iter("{*}p"):
            line, about = made("p"), at(p, "pPr")
            depth = number(value(about, "lvl"))
            self.line(p, line)
            if not has_words(line):
                continue
            sign = bullet(p, depth) if bullet else next((el for el in about if name(el) in BULLETS), None) if about is not None else None
            counts = {level: n for level, n in counts.items() if level < depth or (level == depth and name(sign) == "buAutoNum")} if sign is not None else {}
            if sign is None or name(sign) == "buNone":
                into.append(line)
            elif name(sign) == "buAutoNum":
                counts[depth] = counts[depth] + 1 if depth in counts else number(value(sign, "startAt"), 1)
                kind = value(sign, "type", "arabicPeriod")
                kinds = {"alphaLc": "a", "alphaUc": "A", "romanLc": "i", "romanUc": "I", "arabic1Minus": "arabicAlpha", "arabic2Minus": "arabicAbjad"}
                said = written(counts[depth], next((to for start, to in kinds.items() if kind.startswith(start)), "decimal"))
                said = f"({said})" if kind.endswith("ParenBoth") else f"{said})" if kind.endswith("ParenR") else said if kind.endswith("Plain") else f"{said}."
                line.text = f"{said} {line.text or ''}"
                into.append(line)
            else:
                line.tag = "li"
                self.point(line, depth, into)

    def line(self, p, line):
        """The words of one paragraph in a drawing."""
        for run in p:
            kind = name(run)
            if kind == "AlternateContent":
                self.line(chosen(run), line)
            elif kind == "br":
                etree.SubElement(line, "br")
            elif kind == "m":
                say(line, f" ${formula(run)}$ ")
            elif kind in ("r", "fld") and value(run, "type") != "slidenum":
                font, for_signs = (value(at(run, f"rPr/{part}"), "typeface") or "" for part in ("latin", "sym"))
                text = "".join(part.text or "" for part in run.iterfind("{*}t"))
                text = text.translate(signs.meant_by(font)) if font else text
                # The font for signs is not for letters.
                text = text.translate({code: sign for code, sign in signs.meant_by(for_signs).items() if code > 0xF000}) if for_signs else text
                height = number(value(at(run, "rPr"), "baseline"))
                say(line, text, self.address(link_of(at(run, "rPr/hlinkClick"))), "sup" if height > 0 else "sub" if height < 0 else None)

    def table(self, el):
        """A table in a drawing."""
        rows = []
        for tr in el.iterfind("{*}tr"):
            row = []
            for column, tc in enumerate(tr.iterfind("{*}tc")):
                cell = made("td")
                if value(tc, "hMerge") not in ("1", "true") and value(tc, "vMerge") not in ("1", "true") and at(tc, "txBody") is not None:
                    self.lines(at(tc, "txBody"), cell)
                row.append((column, cell))
            rows.append(row)
        return grid(rows)


BULLETS = {"buNone", "buChar", "buAutoNum", "buBlip"}
BESIDE = {"superscript": "sup", "subscript": "sub"}


class Word(Office):
    def __init__(self, body):
        super().__init__(body, "word/document.xml")
        links = {kind: to for kind, to in self.relations(self.main).values()}
        self.styles, self.usual, self.schemes, self.lists, self.counts = {}, None, {}, {}, {}
        styles, lists = self.xml(links.get("styles")), self.xml(links.get("numbering"))
        for el in styles.iterfind("{*}style") if styles is not None else ():
            self.styles[value(el, "styleId")] = el
            if value(el, "type") == "paragraph" and value(el, "default") in ("1", "true"):
                self.usual = value(el, "styleId")
        for el in lists if lists is not None else ():
            if name(el) == "abstractNum":
                self.schemes[value(el, "abstractNumId")] = el
            elif name(el) == "num":
                self.lists[value(el, "numId")] = el
        # Notes in the order in which the text refers to them, fields that are open, and what is there without being shown.
        self.notes, self.fields, self.deleted, self.hidden, self.in_table = {"footnote": [], "endnote": []}, [], [], [], 0

    def parts(self):
        document = self.go_to(self.main)
        body, top, bottom = made("div"), [], []
        self.blocks(at(document, "body"), body)
        for el in document.iter("{*}headerReference", "{*}footerReference"):
            to = self.links.get(link_of(el), ("", ""))[1]
            (top if name(el) == "headerReference" else bottom).append(to)
        texts = {}
        for kind, label in (("footnote", "footnotes"), ("endnote", "endnotes"), ("comment", "comments")):
            source = next(iter(self.of_kind(f"{kind}s")), None)
            texts[label] = made("div")
            if not source or not (self.notes.get(kind) or kind == "comment"):
                continue
            main, notes = (self.here, self.links), self.go_to(source)
            notes = {value(el, "id"): el for el in notes.iterfind(f"{{*}}{kind}")}
            for n, one in enumerate(self.notes.get(kind) or notes, 1):
                if one in notes:
                    box = made("div")
                    self.blocks(notes[one], box)
                    sign = f"{value(notes[one], 'author', 'someone')}: " if kind == "comment" else f"[{self.note_sign(kind, n)}] "
                    first = next((el for el in box if el.tag in ("p", "li")), None)
                    if first is None:
                        box.insert(0, made("p", sign))
                    else:
                        first.text = sign + (first.text or "").lstrip()
                    texts[label].append(box)
            self.here, self.links = main
        for parts in (top, bottom):
            seen = {}
            for part in dict.fromkeys(parts):
                box = made("div")
                root = self.go_to(part)
                if root is not None:
                    self.blocks(root, box)
                seen.setdefault(" ".join("".join(box.itertext()).split()) or " ".join(el.get("name") for el in box.iter(PICTURE)), box)
            parts[:] = [box for words, box in seen.items() if words]
        yield from ((None, box) for box in top)
        yield None, body
        yield from ((label, box) for label, box in texts.items() if len(box))
        yield "deleted while changes were tracked", " ".join("".join(self.deleted).split())
        yield "hidden", " ".join("".join(self.hidden).split())
        yield from (("at the bottom of its pages", box) for box in bottom)

    def note_sign(self, kind, n):
        return written(n, "i") if kind == "endnote" else str(n)

    def style(self, p):
        """The styles of a paragraph, from its own to the one it goes back to."""
        now, found = value(at(p, "pPr/pStyle"), default=self.usual), []
        while now in self.styles and self.styles[now] not in found:
            found.append(self.styles[now])
            now = value(at(self.styles[now], "basedOn"))
        return found

    def level(self, p, styles):
        """The level of a heading, or nothing for other text."""
        for el in (p, *styles):
            called = value(at(el, "name"), default="").lower()
            if (found := at(el, "pPr/outlineLvl")) is not None:
                depth = number(value(found), 9)
                return depth + 1 if depth < 9 else None
            if known := re.fullmatch(r"heading (\d)", called):
                return int(known[1])
            if called == "title":
                return 1
        return None

    def number(self, p, styles):
        """What stands before a paragraph of a list, with how deep in the list it is."""
        given, depth = None, None
        for el in (p, *styles):
            found = at(el, "pPr/numPr")
            depth = value(at(found, "ilvl")) if depth is None else depth
            if (given := value(at(found, "numId"))) is not None:
                break
        chosen = self.lists.get(given)
        if chosen is None:
            return None, 0
        scheme = value(at(chosen, "abstractNumId"))
        levels = self.levels(scheme)
        if depth is None:
            own = {value(el, "styleId") for el in styles}
            depth = next((place for place, level in levels.items() if value(at(level, "pStyle")) in own), 0)
        depth = number(depth)
        changed = {number(value(el, "ilvl")): el for el in chosen.iterfind("{*}lvlOverride")}
        level = at(changed.get(depth), "lvl")
        level = levels.get(depth) if level is None else level
        if level is None:
            return None, 0
        counts, known = self.counts.setdefault(scheme, ({}, set()))
        # A list can go on with the numbers of another, from where it is told to for each level.
        if (given, depth) not in known:
            known.add((given, depth))
            if (start := at(changed.get(depth), "startOverride")) is not None:
                counts[depth] = number(value(start), 1) - 1

        def start(place):
            return number(value(at(levels.get(place), "start")), 1)

        counts[depth] = counts.get(depth, start(depth) - 1) + 1
        for place in [place for place in counts if place > depth]:
            del counts[place]
        kind = value(at(level, "numFmt"), default="decimal")
        if kind == "bullet":
            return "-", depth
        plain = is_on(at(level, "isLgl"))

        def said(found):
            place = int(found[1]) - 1
            other = value(at(levels.get(place), "numFmt"), default="decimal")
            return written(counts.get(place, start(place)), "decimal" if plain and other != "none" else other if place != depth else kind)

        return re.sub(r"%(\d)", said, value(at(level, "lvlText"), default="")), depth

    def levels(self, scheme):
        """The levels of a list. Some are only the name of a style that has them."""
        el = self.schemes.get(scheme)
        if (to := value(at(el, "numStyleLink"))) and at(self.styles.get(to), "pPr/numPr/numId") is not None:
            other = value(at(self.lists.get(value(at(self.styles[to], "pPr/numPr/numId"))), "abstractNumId"))
            el = self.schemes.get(other, el) if other != scheme else el
        return {number(value(level, "ilvl")): level for level in el.iterfind("{*}lvl")} if el is not None else {}

    def blocks(self, parent, into):
        for el in parent if parent is not None else ():
            kind = name(el)
            if kind == "p":
                self.paragraph(el, into)
            elif kind == "tbl":
                self.in_table += 1
                into.append(self.table(el))
                self.in_table -= 1
            elif kind == "AlternateContent":
                self.blocks(chosen(el), into)
            elif kind in ("sdt", "sdtContent", "ins", "moveTo", "customXml"):
                self.blocks(el, into)

    def paragraph(self, p, into):
        styles, later = self.style(p), made("div")
        sign, depth = self.number(p, styles)
        level = None if self.in_table else self.level(p, styles)
        line = made("li" if sign == "-" else f"h{min(level, 6)}" if level else "p")
        self.inline(p, line, later)
        # Some give whole paragraphs the style of a heading.
        if level and len("".join(line.itertext())) > 200:
            line.tag = "p"
        if has_words(line) or (sign and sign != "-"):
            if sign == "-":
                self.point(line, depth, into)
            else:
                line.text = f"{sign} {line.text or ''}" if sign else line.text
                into.append(line)
        into.extend(list(later))

    def inline(self, el, line, later, link=None):
        """What stands in a paragraph. Boxes and pictures in it come `later`."""
        for child in el:
            kind = name(child)
            if kind == "r":
                self.run(child, line, later, link)
            elif kind == "hyperlink":
                self.inline(child, line, later, self.address(link_of(child)) or link)
            elif kind in ("del", "moveFrom"):
                self.deleted.append(" ".join(part.text or "" for part in child.iter("{*}delText")) + " ")
            elif kind in ("oMath", "oMathPara"):
                say(line, f" ${formula(child)}$ ")
            elif kind == "AlternateContent":
                self.inline(chosen(child), line, later, link)
            elif kind in ("ins", "moveTo", "smartTag", "customXml", "sdt", "sdtContent", "fldSimple", "dir", "bdo"):
                self.inline(child, line, later, link)

    def beside(self, about):
        """Whether text stands raised or lowered, going by what is said of it or of its style."""
        found, style = value(at(about, "vertAlign")), value(at(about, "rStyle"))
        for _ in range(5):
            if found or style not in self.styles:
                break
            found, style = value(at(self.styles[style], "rPr/vertAlign")), value(at(self.styles[style], "basedOn"))
        return BESIDE.get(found)

    def run(self, run, line, later, link):
        about = at(run, "rPr")
        font = value(at(about, "rFonts"), "ascii", "")
        secret = is_on(at(about, "vanish"))
        beside = self.beside(about) if about is not None else None

        def add(text):
            if any(not field["shown"] for field in self.fields):
                return
            if secret:
                self.hidden.append(text)
            else:
                say(line, text, link or next((field["link"] for field in reversed(self.fields) if field["link"]), None), beside)

        for el in run:
            kind = name(el)
            if kind == "t":
                add((el.text or "").translate(signs.meant_by(font)) if font else el.text or "")
            elif kind in ("tab", "ptab"):
                add(" ")
            elif kind in ("br", "cr"):
                if not secret:
                    etree.SubElement(line, "br")
            elif kind == "noBreakHyphen":
                add("-")
            elif kind == "sym":
                code = int(value(el, "char", "20"), 16)
                add(chr(code if code > 0xF000 else 0xF000 + code).translate(signs.meant_by(value(el, "font", ""))))
            elif kind in ("footnoteReference", "endnoteReference"):
                notes = self.notes[kind.removesuffix("Reference")]
                if value(el, "id") not in notes:
                    notes.append(value(el, "id"))
                add(f"[{self.note_sign(kind.removesuffix('Reference'), notes.index(value(el, 'id')) + 1)}]")
            elif kind == "fldChar":
                self.field(el, add)
            elif kind == "instrText" and self.fields:
                self.fields[-1]["code"] += el.text or ""
            elif kind in ("drawing", "pict", "object"):
                self.drawn(el, later, self.blocks)
            elif kind == "ruby":
                # How something is read, in small letters above it.
                for part, around in (("rubyBase", "{}"), ("rt", "({})")):
                    add(around.format("".join(text.text or "" for text in (at(el, part) if at(el, part) is not None else ()) for text in text.iter("{*}t"))))
            elif kind == "AlternateContent":
                self.run(chosen(el), line, later, link)

    def field(self, el, add):
        """Goes into a field or out of it. What it is told to do comes first, and then what it shows."""
        kind = value(el, "fldCharType")
        if kind == "begin":
            box, choices = at(el, "ffData/checkBox"), at(el, "ffData/ddList")
            if box is not None:
                ticked = at(box, "checked") if at(box, "checked") is not None else at(box, "default")
                add("\u2612" if is_on(ticked) else "\u2610")
            elif choices is not None:
                entries = [value(entry) for entry in choices.iterfind("{*}listEntry")]
                place = number(value(at(choices, "result"), default=value(at(choices, "default"))))
                add(entries[place] if place < len(entries) else "")
            self.fields.append({"code": "", "shown": False, "link": None})
        elif kind == "separate" and self.fields:
            to = re.match(r'\s*HYPERLINK\s+"(https?:[^"]+)"', self.fields[-1]["code"])
            self.fields[-1].update(shown=True, link=to[1] if to else None)
        elif kind == "end" and self.fields:
            self.fields.pop()

    def table(self, el):
        def inside(parent, wanted):
            for child in parent:
                if name(child) == wanted:
                    yield child
                elif name(child) in ("sdt", "sdtContent", "ins", "customXml", "moveTo"):
                    yield from inside(child, wanted)

        rows = []
        for tr in inside(el, "tr"):
            row, column = [], number(value(at(tr, "trPr/gridBefore")))
            for tc in inside(tr, "tc"):
                cell, goes_on = made("td"), at(tc, "tcPr/vMerge")
                if goes_on is None or value(goes_on) == "restart":
                    self.blocks(tc, cell)
                row.append((column, cell))
                column += max(1, number(value(at(tc, "tcPr/gridSpan")), 1))
            rows.append(row)
        return grid(rows)


class Slides(Office):
    def __init__(self, body):
        super().__init__(body, "ppt/presentation.xml")
        show = self.go_to(self.main)
        self.slides, self.shapes = [self.links[link_of(el)][1] for el in show.iter("{*}sldId") if link_of(el) in self.links], {}

    def __len__(self):
        return len(self.slides)

    def parts(self, wanted=None):
        behind = {}
        for n, part in enumerate(self.slides, 1):
            if wanted and n not in wanted:
                continue
            slide = self.go_to(part)
            if slide is None:
                continue
            page, notes = made("div"), self.of_kind("notesSlide")
            layout = next(iter(self.of_kind("slideLayout")), None)
            master = next((to for kind, to in self.relations(layout).values() if kind == "slideMaster"), None) if layout else None
            self.fill(slide, page, [layout, master])
            said = [to for to in self.links.values() if to[0] in ("comments", "comment")]
            for source, label in [*((note, "notes") for note in notes), *((to, "comments") for _, to in said)]:
                found, box = self.xml(source), made("div")
                for el in found.iter("{*}sp" if label == "notes" else "{*}cm") if found is not None else ():
                    if label == "comments":
                        text = " ".join(part.text or "" for part in el.iter("{*}text", "{*}t"))
                        box.append(made("p", text))
                    elif value(at(el, "nvSpPr/nvPr/ph"), "type") == "body" and at(el, "txBody") is not None:
                        self.lines(at(el, "txBody"), box)
                if has_words(box):
                    page.append(made("p", f"[{label}]"))
                    page.append(box)
            yield f"slide {n}{', hidden' if value(slide, 'show') in ('0', 'false') else ''}", page
            for source in (layout, master):
                if source:
                    behind.setdefault(source)
        seen, page = set(), made("div")
        for part in behind:
            box = made("div")
            self.fill(self.go_to(part), box, [], fixed=True)
            for el in list(box):
                key = " ".join("".join(el.itertext()).split()) or el.get("name")
                if key not in seen:
                    seen.add(key)
                    page.append(el)
        yield "behind the slides", page

    def placed(self, part):
        """The places for text that a layout sets up, by their number and by their kind."""
        if part not in self.shapes:
            found, places = self.xml(part), {}
            for el in found.iter("{*}sp") if found is not None else ():
                if (ph := at(el, "nvSpPr/nvPr/ph")) is not None:
                    places.setdefault(("idx", value(ph, "idx")), el)
                    places.setdefault(("type", value(ph, "type", "body")), el)
            self.shapes[part] = places, found
        return self.shapes[part]

    def fill(self, slide, page, above, fixed=False):
        """Puts what is on a slide on a page in the order one reads it. Of a layout only what is `fixed` shows on slides, not the places for text."""
        boxes, unseen, pictures, sources = [], [], made("div"), [self.placed(part) for part in above if part]

        def go(parent, move, hidden=False):
            for el in parent if parent is not None else ():
                kind, is_hidden = name(el), hidden or value(at(el, "*/cNvPr"), "hidden") in ("1", "true")
                if kind == "AlternateContent":
                    go(chosen(el), move, hidden)
                elif kind == "grpSp":
                    place = at(el, "grpSpPr/xfrm")
                    go(el, self.within(place, move) if place is not None else move, is_hidden)
                elif kind in ("sp", "graphicFrame", "pic", "cxnSp", "contentPart"):
                    ph = at(el, "nvSpPr/nvPr/ph")
                    if fixed and ph is not None:
                        continue
                    chain = [el, *self.likes(ph, sources)]
                    place = next((found for shape in chain for found in (at(shape, "spPr/xfrm"), at(shape, "xfrm")) if found is not None), None)
                    box = made("div")
                    self.shape(el, box, chain, ph, sources)
                    for picture in box.findall(f".//{PICTURE}"):
                        pictures.append(picture)
                    if has_words(box):
                        (unseen if is_hidden else boxes).append((*self.edges(place, move), box))

        go(at(slide, "cSld/spTree"), (1, 1, 0, 0))
        text = " ".join("".join(box.itertext()) for *_, box in boxes)
        for *_, box in in_order(boxes, is_from_right(text)):
            page.append(box)
        page.extend(list(pictures))
        if unseen:
            page.append(made("p", "[hidden on the slide]"))
            page.extend(box for *_, box in unseen)

    def likes(self, ph, sources):
        """The shapes that one takes after, nearest first."""
        if ph is None:
            return []
        kind = {"ctrTitle": "title", "subTitle": "body", "obj": "body"}.get(value(ph, "type", "body"), value(ph, "type", "body"))
        found = [places.get(("idx", value(ph, "idx"))) if value(ph, "idx") else None for places, _ in sources[:1]]
        found += [places.get(("type", value(ph, "type", "body")), places.get(("type", kind))) for places, _ in sources]
        return [el for el in found if el is not None]

    def edges(self, place, move):
        across, down, right, below = move
        off, size = at(place, "off"), at(place, "ext")
        left, top = number(value(off, "x")) * across + right, number(value(off, "y")) * down + below
        return left, top, left + number(value(size, "cx")) * across, top + number(value(size, "cy")) * down

    def within(self, place, move):
        """How far and how much larger things in a group are drawn than they say."""
        across, down, right, below = move
        off, size, inner, own = (at(place, part) for part in ("off", "ext", "chOff", "chExt"))
        wide = number(value(size, "cx")) / (number(value(own, "cx")) or 1) if own is not None else 1
        high = number(value(size, "cy")) / (number(value(own, "cy")) or 1) if own is not None else 1
        left = number(value(off, "x")) - number(value(inner, "x")) * wide
        top = number(value(off, "y")) - number(value(inner, "y")) * high
        return across * wide, down * high, right + left * across, below + top * down

    def shape(self, el, into, chain, ph, sources):
        kind = value(ph, "type", "body") if ph is not None else None
        if kind == "sldNum":
            return
        if (table := next(el.iter("{*}tbl"), None)) is not None:
            into.append(self.table(table))
            return
        if name(el) != "sp":
            self.drawn(el, into)
            return
        if at(el, "txBody") is not None:
            styles = {"title": "titleStyle", "ctrTitle": "titleStyle"}.get(kind, "bodyStyle" if kind in ("body", "obj", "subTitle") else "otherStyle")
            master = at(sources[-1][1], f"txStyles/{styles}") if sources and kind else None

            def bullet(p, depth):
                own = f"lvl{depth + 1}pPr"
                for about in (at(p, "pPr"), *(at(shape, f"txBody/lstStyle/{own}") for shape in chain), at(master, own)):
                    for sign in about if about is not None else ():
                        if name(sign) in BULLETS:
                            return sign
                return None

            self.lines(at(el, "txBody"), into, bullet)
            if kind in ("title", "ctrTitle") and has_words(into):
                words = words_of(into)
                for line in list(into):
                    into.remove(line)
                into.append(made("h2", words))
        if at(el, "spPr") is not None:
            self.drawn(at(el, "spPr"), into)


class Sheets(Office):
    def __init__(self, body):
        super().__init__(body, "xl/workbook.xml")
        self.book = self.go_to(self.main)
        self.sheets = [(value(el, "name", ""), self.links.get(link_of(el), ("", ""))[1], value(el, "state", "visible")) for el in self.book.iter("{*}sheet")]
        # Files from old Macs count their days from 1904.
        self.late = 1462 if value(at(self.book, "workbookPr"), "date1904") in ("1", "true") else 0
        links = {kind: to for kind, to in self.links.values()}
        self.strings, self.codes = [], []
        strings, styles = self.xml(links.get("sharedStrings")), self.xml(links.get("styles"))
        for el in strings.iterfind("{*}si") if strings is not None else ():
            self.strings.append(self.said(el))
        if styles is not None:
            own = {value(el, "numFmtId"): value(el, "formatCode") for el in styles.iter("{*}numFmt")}
            for el in styles.iterfind("{*}cellXfs/{*}xf"):
                code = value(el, "numFmtId", "0")
                self.codes.append(own.get(code) or FORMATS.get(code))

    def __len__(self):
        return len(self.sheets)

    def said(self, el):
        """The words of a cell, without how to pronounce them."""
        said = ""
        for part in el.iter("{*}t"):
            if name(around := part.getparent()) != "rPh":
                said += raised(BESIDE.get(value(at(around, "rPr/vertAlign"))), part.text or "", said)
        return said

    def parts(self, wanted=None):
        for n, (called, part, state) in enumerate(self.sheets, 1):
            if wanted and n not in wanted:
                continue
            root = self.go_to(part)
            if root is None:
                continue
            page = made("div")
            for el in root.iter("{*}drawing", "{*}legacyDrawing"):
                source = self.links.get(link_of(el), ("", ""))[1]
                if source.lower().endswith(".xml"):
                    here, box, known = (self.here, self.links), made("div"), set()
                    self.drawn(self.go_to(source), box)
                    self.here, self.links = here
                    # The same box can lie there hundreds of times, each copied over the last.
                    for one in list(box):
                        words = words_of(one) or one.get("name")
                        if words not in known:
                            page.append(one)
                        known.add(words)
            for source in [*self.of_kind("comments"), *self.of_kind("threadedComment")]:
                found = self.xml(source)
                for el in found.iter("{*}comment", "{*}threadedComment") if found is not None else ():
                    page.append(made("p", f"[comment at {value(el, 'ref')}] {self.said(el) or getattr(at(el, 'text'), 'text', '')}"))
            # Their words are in the cells already.
            links = etree.SubElement(page, "head")
            for el in root.iter("{*}hyperlink"):
                if to := self.address(link_of(el)):
                    links.append(made("a", value(el, "display") or value(el, "ref"), href=to))
            hidden = "" if state == "visible" else ", hidden"
            yield f"sheet {n}: {called}{hidden}" if len(self.sheets) > 1 or hidden or not UNNAMED.fullmatch(called) else None, [self.rows(root), page]

    def rows(self, root):
        """The cells of a sheet, line by line."""
        rows = []
        for row in root.iter("{*}row"):
            cells, column = {}, 0
            for cell in row:
                if place := re.match("[A-Z]+", value(cell, "r", "")):
                    column = 0
                    for letter in place[0]:
                        column = 26 * column + ord(letter) - 64
                else:
                    column += 1
                if text := self.cell(cell):
                    cells[column] = text
            rows.append(cells)
        return in_columns(rows)

    def cell(self, cell):
        kind, said = cell.get("t"), None
        for el in cell:
            if name(el) == "v":
                said = el.text
            elif name(el) == "is":
                return " ".join(self.said(el).split())
        if said is None:
            return ""
        if kind == "s":
            return " ".join(self.strings[int(said)].split()) if number(said, -1) in range(len(self.strings)) else ""
        if kind == "b":
            return "TRUE" if said == "1" else "FALSE"
        if kind in ("str", "e", "d"):
            return " ".join(said.split())
        style = number(cell.get("s"))
        try:
            return counted(said, self.codes[style] if style < len(self.codes) else None, self.late)
        except (ValueError, OverflowError):
            return said


class Open(Parts):
    """The files of LibreOffice and other programs with open formats."""

    def __init__(self, body):
        super().__init__(body)
        about = self.xml("meta.xml")
        self.title = (next((el.text for el in about.iter("{*}title") if el.text), "") if about is not None else "").strip() or None
        self.body, self.styles, self.beside = self.xml("content.xml"), {}, {}
        for source in (self.xml("styles.xml"), self.body):
            for el in source.iter("{*}style") if source is not None else ():
                if height := re.match(r"(super|sub)|(-?)[1-9][\d.]*%", value(at(el, "text-properties"), "text-position", "")):
                    self.beside[value(el, "name")] = "sub" if height[1] == "sub" or height[2] else "sup"
            for el in source.iter("{*}list-style") if source is not None else ():
                self.styles[value(el, "name")] = {number(value(level, "level")): level for level in el}
        self.pages = [el for el in self.body.iter("{*}page", "{*}table") if name(el.getparent()) in ("presentation", "spreadsheet")]
        self.notes, self.comments, self.counts, self.hidden = [], [], {}, []

    def __len__(self):
        return len(self.pages)

    def parts(self, wanted=None):
        for n, el in enumerate(self.pages, 1):
            if wanted and n not in wanted:
                continue
            page = made("div")
            if name(el) == "table":
                page.append(self.table(el))
                called = value(el, "name", "")
                yield f"sheet {n}: {called}" if len(self.pages) > 1 or not UNNAMED.fullmatch(called) else None, page
            else:
                self.slide(el, page)
                yield f"slide {n}", page
        if not self.pages:
            around = {"header": [], "footer": []}
            styles = self.xml("styles.xml")
            for kind, found in around.items():
                for el in styles.iter(f"{{*}}{kind}", f"{{*}}{kind}-first") if styles is not None else ():
                    box = made("div")
                    self.blocks(el, box)
                    if has_words(box):
                        found.append(box)
            page = made("div")
            self.blocks(next(self.body.iter("{*}text"), None), page)
            yield from ((None, box) for box in around["header"])
            yield None, page
            yield from (("at the bottom of its pages", box) for box in around["footer"])
        deleted = [made("p", " ".join("".join(p.itertext()).split())) for el in self.body.iter("{*}deletion") for p in el.iterfind("{*}p")]
        for label, lines in (("footnotes", self.notes), ("comments", self.comments), ("deleted while changes were tracked", deleted), ("hidden", self.hidden)):
            page = made("div")
            page.extend(lines)
            yield label, page

    def slide(self, el, page):
        def length(said):
            found = re.match(r"(-?[\d.]+)(cm|mm|in|pt|pc|px)?", said or "")
            return float(found[1]) * {"cm": 28.35, "mm": 2.835, "in": 72, "pc": 12}.get(found[2], 1) if found else 0

        boxes = []
        for frame in el:
            box, kind = made("div"), name(frame)
            if kind == "notes":
                continue
            self.blocks([frame], box)
            if has_words(box):
                left, top = length(value(frame, "x")), length(value(frame, "y"))
                boxes.append((left, top, left + length(value(frame, "width")), top + length(value(frame, "height")), box))
                if value(frame, "class") == "title":
                    boxes[-1] = (*boxes[-1][:4], made("h2", words_of(box)))
        text = " ".join("".join(box.itertext()) for *_, box in boxes)
        for *_, box in in_order(boxes, is_from_right(text)):
            page.append(box)
        for notes in el.iterfind("{*}notes"):
            box = made("div")
            self.blocks(notes, box)
            if has_words(box):
                page.append(made("p", "[notes]"))
                page.append(box)

    def blocks(self, parent, into, depth=0, style=None):
        for el in parent if parent is not None else ():
            kind = name(el)
            if kind in ("p", "h"):
                line, later = made(f"h{min(number(value(el, 'outline-level'), 1), 6)}" if kind == "h" else "p"), made("div")
                self.inline(el, line, later)
                if has_words(line):
                    into.append(line)
                into.extend(list(later))
            elif kind == "list":
                self.list(el, into, depth, value(el, "style-name", style))
            elif kind == "table":
                into.append(self.table(el))
            elif kind in ("frame", "custom-shape", "text-box", "g", "a", "section", "index-body", "index-title", "rect", "ellipse", "line", "connector", "caption", "polygon", "path") or kind.endswith(("-index", "-of-content", "bibliography")):
                self.blocks(el, into, depth, style)
                # A frame can have a table or a chart and a picture of it.
                if kind == "frame" and at(el, "table") is not None:
                    for picture in into.findall(PICTURE):
                        into.remove(picture)
            elif kind == "image" and (to := value(el, "href")) and to.lower().removeprefix("./") in self.names:
                into.append(made(PICTURE, name=self.names[to.lower().removeprefix("./")]))
            elif kind == "object" and (chart := self.xml(f"{value(el, 'href', '').removeprefix('./')}/content.xml")) is not None:
                into.append(made("p", " ".join(["[chart]", *(" ".join("".join(title.itertext()).split()) for title in chart.iter("{*}title"))])))
                into.extend(self.table(table) for table in chart.iter("{*}table"))

    def formula(self, el):
        """The formula in a frame, if that is what it has."""
        source = self.raw(f"{value(at(el, 'object'), 'href', '').removeprefix('./')}/content.xml").decode("utf-8", "replace") if at(el, "object") is not None else ""
        found = re.search(r"(?s)<((?:\w+:)?math)\b.*</\1>", source)
        return html.fragment_fromstring(re.sub(r"(</?)\w+:", r"\1", found[0])) if found else None

    def list(self, el, into, depth, style):
        level = self.styles.get(style, {}).get(depth + 1)
        counted = level is not None and name(level).endswith("number") and value(level, "num-format")
        key = style, depth
        if value(el, "continue-numbering") != "true" and not value(el, "continue-list"):
            self.counts[key] = number(value(level, "start-value"), 1) - 1
        for item in el:
            if name(item) not in ("list-item", "list-header"):
                continue
            box = made("div")
            self.blocks(item, box, depth + 1, style)
            lines, self.counts[key] = list(box), self.counts.get(key, 0) + (name(item) == "list-item")
            if lines and lines[0].tag in ("p", "h1", "h2", "h3", "h4", "h5", "h6") and name(item) == "list-item":
                first = lines[0]
                if counted:
                    deeper = number(value(level, "display-levels"), 1)
                    numbers = [written(self.counts.get((style, place), 1), value(self.styles[style].get(place + 1), "num-format", "1")) for place in range(depth + 1 - deeper, depth + 1)]
                    first.text = f"{value(level, 'num-prefix', '')}{'.'.join(numbers)}{value(level, 'num-suffix', '')} {first.text or ''}"
                elif first.tag == "p":
                    first.tag = "li"
                    for _ in range(depth + 1):
                        around = made("ul")
                        around.append(first)
                        first = around
                    lines[0] = first
            into.extend(lines)

    def inline(self, el, line, later, link=None, beside=None):
        say(line, el.text or "", link, beside)
        for child in el:
            kind = name(child)
            if kind == "s":
                say(line, " " * number(value(child, "c"), 1), link)
            elif kind == "tab":
                say(line, " ", link)
            elif kind == "line-break":
                etree.SubElement(line, "br")
            elif kind == "note":
                box = made("div")
                self.notes.append(box)
                sign = f"[{''.join(at(child, 'note-citation').itertext()) if at(child, 'note-citation') is not None else len(self.notes)}]"
                self.blocks(at(child, "note-body"), box)
                if len(box):
                    box[0].text = f"{sign} {box[0].text or ''}"
                say(line, sign, link)
            elif kind == "annotation":
                box = made("div")
                self.blocks(child, box)
                who = at(child, "creator")
                self.comments.append(made("p", f"{who.text if who is not None and who.text else 'someone'}: {' '.join(''.join(box.itertext()).split())}"))
            elif kind == "frame" and (formula := self.formula(child)) is not None:
                line.append(formula)
            elif kind == "hidden-text":
                self.hidden.append(made("p", value(child, "string-value", "")))
            elif kind in ("frame", "custom-shape", "g", "rect", "image", "text-box"):
                self.blocks([child], later)
            elif kind == "a":
                to = value(child, "href", "")
                self.inline(child, line, later, to if re.match("(?i)https?:|mailto:", to) else link, beside)
            elif kind not in ("annotation-end", "bookmark", "bookmark-start", "bookmark-end", "tracked-changes", "change", "ruby-text"):
                self.inline(child, line, later, link, self.beside.get(value(child, "style-name"), beside) if kind == "span" else beside)
            say(line, child.tail or "", link, beside)

    def table(self, el):
        rows = []

        def go(parent):
            for child in parent:
                kind = name(child)
                if kind == "table-row":
                    row, column = [], 0
                    for tc in child:
                        times = number(value(tc, "number-columns-repeated"), 1)
                        if name(tc) == "table-cell" and len(tc):
                            for n in range(min(times, 1000)):
                                cell = made("td")
                                self.blocks(tc, cell)
                                for note in tc.iterfind("{*}annotation"):
                                    self.comments += [made("p", " ".join("".join(note.itertext()).split()))] if n == 0 else []
                                row.append((column + n, cell))
                        column += times
                    times = min(number(value(child, "number-rows-repeated"), 1), 1000) if row else 0
                    rows.extend([[(place, deepcopy(cell)) for place, cell in row] for _ in range(times - 1)] + [row] * bool(row))
                elif kind in ("table-header-rows", "table-rows", "table-row-group"):
                    go(child)
                elif kind == "shapes":
                    box = made("div")
                    self.blocks(child, box)
                    rows.append([(0, box)] if has_words(box) else [])

        go(el)
        return grid(rows)


class Book(Parts):
    """An e-book in the open format."""

    def __init__(self, body):
        super().__init__(body)
        # A book can come in several forms, and one of them can be a PDF.
        self.main = next(value(el, "full-path") for el in self.xml("META-INF/container.xml").iter("{*}rootfile") if value(el, "media-type") == "application/oebps-package+xml")
        self.about = self.xml(self.main)
        names = [" ".join((el.text or "").split()) for kind in ("title", "creator") for el in self.about.iter(f"{{*}}{kind}")]
        self.title = " - ".join(filter(None, names[:2])) or None
        files = {value(el, "id"): value(el, "href", "") for el in self.about.iter("{*}item")}
        self.chapters = [posixpath.normpath(posixpath.join(posixpath.dirname(self.main), unquote(files[value(el, "idref")]))) for el in self.about.iter("{*}itemref") if value(el, "idref") in files]

    def __len__(self):
        return len(self.chapters)

    def parts(self, wanted=None):
        for n, part in enumerate(self.chapters, 1):
            raw = self.raw(part)
            if (wanted and n not in wanted) or not raw.strip():
                continue
            page = markup.tree(raw)
            for el in list(page.iter("img", "{*}image")):
                to = posixpath.normpath(posixpath.join(posixpath.dirname(part), unquote(value(el, "src") or value(el, "href") or "")))
                if to.lower() in self.names:
                    el.getparent().insert(el.getparent().index(el) + 1, made(PICTURE, name=self.names[to.lower()], about=value(el, "alt") or ""))
            yield f"part {n}", page


class Tale:
    """A book in the format of FictionBook, which is one page of XML with its pictures in it."""

    def __init__(self, body):
        self.book = etree.fromstring(body, XML)
        about = self.about = at(self.book, "description/title-info")
        who = [" ".join(" ".join(el.itertext()).split()) for el in (about.iterfind("{*}author") if about is not None else ())]
        self.title = " - ".join(filter(None, [" ".join("".join(el.itertext()).split()) if (el := at(about, "book-title")) is not None else "", ", ".join(who)])) or None
        self.pictures = {value(el, "id", ""): el for el in self.book.iter("{*}binary")}

    def raw(self, called):
        return b64decode(self.pictures[called].text or "") if called in self.pictures else b""

    def files(self):
        return ((called, self.raw(called)) for called in self.pictures)

    def parts(self):
        for source in (at(self.about, "annotation"), *self.book.iterfind("{*}body")):
            page = made("div")
            self.blocks(source, page)
            yield "footnotes" if value(source, "name") == "notes" else None, page

    def blocks(self, parent, into, depth=1):
        for el in parent if parent is not None else ():
            kind = name(el)
            if kind in ("title", "subtitle"):
                box = made("div")
                self.blocks(el, box) if kind == "title" else self.inline(el, box)
                into.append(made(f"h{min(depth, 6)}", words_of(box)))
            elif kind in ("p", "v", "text-author", "date"):
                line = made("p")
                self.inline(el, line)
                into.append(line)
            elif kind == "image":
                self.inline([el], into)
            elif kind == "table":
                rows = []
                for tr in el.iter("{*}tr"):
                    rows.append([])
                    for place, tc in enumerate(tr):
                        self.inline(tc, cell := made("td"))
                        rows[-1].append((place, cell))
                into.append(grid(rows))
            else:
                self.blocks(el, into, depth + (kind == "section"))

    def inline(self, el, line, link=None, beside=None):
        say(line, getattr(el, "text", "") or "", link, beside)
        for child in el:
            to = value(child, "href", "")
            if name(child) == "image":
                if to.lstrip("#") in self.pictures:
                    line.append(made(PICTURE, name=to.lstrip("#"), about=value(child, "alt") or ""))
            else:
                self.inline(child, line, to if name(child) == "a" and to.startswith("http") else link, name(child) if name(child) in ("sup", "sub") else beside)
            say(line, child.tail or "", link, beside)


class Archive(Parts):
    """An archive of just any files."""

    def parts(self):
        entries = [entry for entry in self.zip.infolist() if not entry.is_dir()]
        sizes = "\n".join(f"{entry.filename} | {entry.file_size:,} bytes" for entry in entries)
        yield None, f"[a zip archive with {len(entries)} file{'' if len(entries) == 1 else 's'} in it]\n{sizes}"

    def files(self):
        return iter(())


class Mail:
    """A saved mail, or a web page that was saved with all that belongs to it."""

    def __init__(self, body):
        from email import message_from_bytes

        self.mail = old.as_mail(body) if body.startswith(old.START) else message_from_bytes(body.lstrip(), policy=old.mail_policy())
        self.title = str(self.mail["subject"] or "") or None

    def raw(self, name):
        return dict(self.files()).get(name, b"")

    def parts(self):
        from_page = self.mail["snapshot-content-location"]
        if not from_page:
            yield None, "\n".join(f"{key}: {self.mail[key]}" for key in ("From", "To", "Cc", "Date", "Subject") if self.mail[key])
        body = self.mail.get_body(("html", "plain"))
        if body is not None:
            try:
                text = body.get_content()
            except (LookupError, UnicodeError):
                text = body.get_payload(decode=True).decode("utf-8", "replace")
            page = markup.tree(text) if body.get_content_subtype() == "html" and text.strip() else text.strip()
            if not isinstance(page, str):
                # The pictures on it go by a number of their own or by their address.
                names = {}
                for name, part in self.pictures():
                    names |= {f"cid:{(part['content-id'] or '').strip(' <>')}": name, part["content-location"] or "": name}
                for el in list(page.iter("img")):
                    if found := names.get(el.get("src") or ""):
                        el.addnext(made(PICTURE, name=found, about=el.get("alt") or ""))
            yield None, page
        attached = [f"{part.get_filename() or part.get_content_type()} | {len(part.get_payload(decode=True) or b''):,} bytes" for part in self.mail.iter_attachments()]
        yield "attached", "" if from_page else "\n".join(attached)

    def pictures(self):
        """The parts that are pictures, by name."""
        for n, part in enumerate(self.mail.walk()):
            if part.get_content_maintype() == "image":
                yield part.get_filename() or (part["content-location"] or "").rpartition("/")[2] or f"picture-{n}.{part.get_content_subtype()}", part

    def files(self):
        return ((name, part.get_payload(decode=True) or b"") for name, part in self.pictures())


class Notebook:
    """A Jupyter notebook: its text, its code and what came out of that."""

    def __init__(self, body):
        self.book, self.title, self.pictures = json.loads(body), None, {}
        self.cells = self.book.get("cells") or [cell for sheet in self.book.get("worksheets") or () for cell in sheet.get("cells") or ()]
        self.language = ((self.book.get("metadata") or {}).get("kernelspec") or {}).get("language") or "python"
        self.pages = [part for cell in self.cells for part in self.cell(cell)]

    def raw(self, called):
        return self.pictures.get(called, b"")

    def files(self):
        return iter(self.pictures.items())

    def parts(self):
        yield None, self.pages

    def cell(self, cell):
        """What one cell has to say, with a page for each picture."""
        said = "".join(cell.get("source", cell.get("input")) or "")
        if cell.get("cell_type") == "heading":
            said = f"{'#' * cell.get('level', 1)} {said}"
        yield f"```{self.language}\n{said}\n```" if cell.get("cell_type") == "code" and said.strip() else said
        for name, kinds in (cell.get("attachments") or {}).items():
            yield from self.picture(kinds, name)
        for output in cell.get("outputs") or ():
            kinds = output.get("data") or {long: output[short] for long, short in (("text/plain", "text"), ("image/png", "png"), ("image/jpeg", "jpeg"), ("image/svg+xml", "svg")) if short in output}
            if output.get("output_type") in ("error", "pyerr"):
                yield f"[error] {output.get('ename')}: {output.get('evalue')}"
            elif shown := [*self.picture(kinds)]:
                yield from shown
            elif text := "".join(kinds.get("text/plain") or kinds.get("text/markdown") or kinds.get("text/latex") or output.get("text") or "").strip():
                yield f"[output]\n{re.sub(chr(27) + r'.[0-9;]*m', '', text)}"

    def picture(self, kinds, name=None):
        for kind, data in kinds.items():
            if kind.startswith("image/"):
                called = name or f"output-{len(self.pictures) + 1}.{kind[6:].partition('+')[0]}"
                self.pictures[called], page = "".join(data).encode() if "svg" in kind else b64decode("".join(data)), made("div")
                page.append(made(PICTURE, name=called))
                yield page
                return


class View:
    """What the viewer of Google Drive gets of a file: the words of all pages with their places, and some pages as pictures. See page-files.mjs."""

    def __init__(self, body):
        self.view = json.loads(body)
        self.title = unescape(self.view.get("name") or "") or None

    def __len__(self):
        return self.view["pages"]

    def raw(self, called):
        return b64decode(self.view["pictures"].get(called.partition("-")[2].partition(".")[0], ""))

    def files(self):
        return ((name, self.raw(name)) for name in (f"page-{number}.webp" for number in self.view["pictures"]))

    def parts(self, wanted=None):
        import sight

        pages = etree.fromstring(self.view["text"].encode(), XML)
        for number, page in enumerate(pages.iter("page"), 1):
            if wanted and number not in wanted:
                continue
            width, height, lines = float(page.get("w")), float(page.get("h")), []
            for el in page.iter("text"):
                left, top, wide, high = (float(el.get(side)) for side in "ltwh")
                # Rows of dots only lead to a number or leave room for an answer.
                if (said := " ".join(re.sub(r"(?:\s?\.){5,}", " ... ", el.text or "").split())) not in ("", "..."):
                    lines.append([said, left / width, top / height, (left + wide) / width, (top + high) / height, 1, 0, 0])
            shown = made("div")
            if str(number) in self.view["pictures"]:
                shown.append(made(PICTURE, name=f"page-{number}.webp", about=f"page {number}"))
            yield f"page {number}", ["\n".join(sight.in_rows(lines)), shown]


class OldSheets:
    """A workbook from before 2007. Its pictures and links come from what macOS makes of it for a preview."""

    def __init__(self, body):
        self.title = None
        self.book = old.Workbook(old.book_in(body), lambda amount, code, n, late: counted(amount, code or FORMATS.get(str(n)), late))
        found = preview(body, "xls")
        self.preview_missing = not found.get("Preview.html")
        tabs = html.document_fromstring(found["Preview.html"]).xpath("//*[@class='TabHeader']") if found.get("Preview.html") else []
        self.pages = {tab.text_content(): page_from(found.get(link)) for tab in tabs for link in tab.xpath("following-sibling::a/@href")[:1] if found.get(link)}
        if not tabs and found.get("Preview.html"):
            self.pages = {sheet.name: page_from(found["Preview.html"]) for sheet in self.book.sheets[:1]}
        self.pictures = {src: found[src] for page in self.pages.values() for src in page.xpath("//img/@src") if src in found}
        self.raw = self.pictures.get

    def __len__(self):
        return len(self.book.sheets)

    def files(self):
        return iter(self.pictures.items())

    def parts(self, wanted=None):
        for n, sheet in enumerate(self.book.sheets, 1):
            if wanted and n not in wanted:
                continue
            rows, page, about = {}, made("div"), self.pages.get(sheet.name)
            for (row, column), text in sheet.cells.items():
                if text := " ".join(text.split()):
                    rows.setdefault(row, {})[column] = text
            links = etree.SubElement(page, "head")
            for el in about.iter("a", "img") if about is not None else ():
                if el.tag == "a" and el.get("href"):
                    links.append(made("a", words_of(el), href=el.get("href")))
                elif el.get("src") in self.pictures:
                    page.append(made(PICTURE, name=el.get("src")))
            for titles in sheet.charts:
                page.append(made("p", f"[chart] {', '.join(dict.fromkeys(filter(None, (' '.join(title.split()) for title in titles))))}"))
            page.extend(made("p", text) for text in dict.fromkeys(sheet.boxes.values()) if text.strip())
            for row, column, text in sheet.comments:
                page.append(made("p", f"[comment at {column_name(column)}{row + 1}] {' '.join(text.split())}"))
            hidden = "" if sheet.state == "visible" else ", hidden"
            yield f"sheet {n}: {sheet.name}{hidden}" if len(self) > 1 or hidden or not UNNAMED.fullmatch(sheet.name) else None, [in_columns([rows[row] for row in sorted(rows)]), page]


def unsaid(text, said):
    """The lines and cells of a text that another one does not have. Only their letters and digits count."""
    said = re.sub(r"\W", "", said)
    lines = (" | ".join(cell for cell in line.split(" | ") if re.sub(r"\W", "", cell) not in said) for line in text.split("\n"))
    return "\n".join(filter(None, lines))


def column_name(n):
    return (column_name(n // 26 - 1) if n > 25 else "") + chr(65 + n % 26)


def page_from(source):
    """A page that macOS made. What only changes how letters look is taken out, as it often stands in the middle of a word."""
    # Word has signs of its own for a hyphen that never ends a line and one that is only seen where it does.
    page = markup.tree(source.replace(b"\x1e", b"-").replace(b"\x1f", b""))
    beside = dict(re.findall(r"\.(\w+)[.\w]*\s*\{[^}]*vertical-align:\s*(super|sub)\b", "".join(el.text or "" for el in page.iter("style"))))
    for el in page.iter("span"):
        if kind := beside.get(el.get("class")):
            el.tag = "sup" if kind == "super" else kind
            continue
        # A tab has only its width there.
        if "padding-left" in (el.get("style") or "") and not (el.text or "").strip("\u200b "):
            el.text = " "
        elif el.getprevious() is None and el.getnext() is not None and re.fullmatch(r"[^\w\s\"'“‘«(\[{¿¡$£€-]|\(?(?:\d+|\w)[.)]", el.text or ""):
            # The sign or number before a line of a list.
            el.text += " "
    etree.strip_tags(page, "span", "font", "b", "i", "u")
    return page


class Old:
    """A text or a presentation from before 2007. macOS turns them into web pages for a preview, and what it leaves out is added."""

    def __init__(self, body, kind):
        self.title, self.more, self.raised, found, whole = None, None, {}, None, ""
        try:
            if kind == "doc":
                writing = old.Writing(body)
                found = self.with_marks(*writing.marked()) if writing.notes else None
                self.more, whole = writing.more(), writing.whole()
                tops, bottoms = writing.edges()
                self.more = {"at the top of its pages": tops, "at the bottom of its pages": bottoms, **self.more}
            else:
                show = old.Show(body)
                self.more, self.raised = show.slides, show.raised
        except (struct.error, LookupError, ValueError, RecursionError, StopIteration):
            self.more = self.more or ([] if kind == "ppt" else {})
        found = found or preview(body, kind)
        self.preview_missing = not found.get("Preview.html")
        found["Preview.html"] = found.get("Preview.html") or self.plain(body, kind)
        self.pictures = {name: said for name, said in found.items() if re.search(r"\.(?:png|jpe?g|gif|tiff|pdf|bmp)$", name)}
        self.raw, self.page = self.pictures.get, page_from(found["Preview.html"])
        self.shown = self.page.xpath("//div[@class='slide']")
        self.more = self.more if self.shown or kind == "doc" else {}
        words = whole.replace("|", " ").split()
        if (Counter(words) - Counter(re.sub(r"\[\d+\]", "", words_of(self.page)).split())).total() > 10 + 0.05 * len(words):
            # Where a table is not as it should be the preview ends.
            pictures, self.page = [*self.page.iter("img")], made("div")
            self.page.extend(made("p", line) for line in whole.split("\n"))
            self.page.extend(pictures)

    def with_marks(self, body, sign, meant):
        """The preview of a text with the number of each note where that belongs, unless a sign for one of them was lost."""
        found, meant = preview(body, "doc"), iter(meant)
        page = re.sub(sign, lambda _: escape(next(meant, "")), found.get("Preview.html", b"").decode("utf-8", "replace")) if sign else ""
        return found | {"Preview.html": page.encode()} if page and next(meant, None) is None else None

    def plain(self, body, kind):
        """The text of files that have no preview, as those from before 1997."""
        if LOCKED.search(body):
            raise RuntimeError("it is locked with a password")
        page = b""
        if self.more and kind == "ppt":
            # What is on them comes in later.
            page = b"<div class='slide'></div>" * len(self.more)
        elif kind == "doc":
            page = subprocess.run(["textutil", "-convert", "html", "-stdin", "-stdout"], input=body, capture_output=True, timeout=60).stdout
        elif words := old.words_of_slides(body):
            page = "".join(f"<p>{escape(line)}</p>" for line in words.split("\n")).encode()
        if not page:
            raise RuntimeError("macOS could not open it")
        return page

    def __len__(self):
        return len(self.shown)

    def files(self):
        return iter(self.pictures.items())

    def parts(self, wanted=None):
        for el in list(self.page.iter("img")):
            if el.get("src") in self.pictures:
                el.addnext(made(PICTURE, name=el.get("src")))
        if self.shown:
            yield from self.slides(wanted)
            return
        for table in self.page.iter("table"):
            table.getparent().replace(table, self.table(table))
        yield None, self.page
        said = words_of(self.page)
        for label, texts in self.more.items():
            if label in ("boxes", "at the top of its pages", "at the bottom of its pages"):
                # Most of these are in the preview.
                texts = filter(None, (unsaid(text, said) for text in texts))
            yield None if label == "boxes" else label, "\n".join(texts)

    def slides(self, wanted):
        # The preview has a 0 in the place of the number of each.
        numbered = sum(any(words_of(el) == "0" for el in slide) for slide in self.shown) > 0.5 * len(self.shown)
        for n, slide in enumerate(self.shown, 1):
            boxes, page = [], made("div")
            if wanted and n not in wanted:
                continue
            more = self.more[n - 1] if len(self.more) == len(self.shown) else {"groups": [], "hidden": False, "notes": "", "comments": []}
            for el in slide:
                place = {key: float(said) for key, said in re.findall(r"(top|left|width|height):\s*(-?[\d.]+)", el.get("style") or "")}
                pictures = el.findall(f".//{PICTURE}") if el.tag != PICTURE else [el]
                page.extend(pictures)
                for table in el.xpath("descendant-or-self::table"):
                    table.getparent().replace(table, self.table(table))
                if el.tag == "div" and has_words(el) and not (numbered and words_of(el) == "0"):
                    left, top = place.get("left", 0), place.get("top", 0)
                    boxes.append((left, top, left + place.get("width", 0), top + place.get("height", 0), el))
            for group in more["groups"]:
                # A slide has 576 points to the inch there, and the preview 72.
                left, top, right, bottom = (edge / 8 for edge in group["place"] or (0, 0, 0, 0))
                cells = group["cells"]
                if group["table"]:
                    # The preview has each cell of a table by itself.
                    known = [" ".join(cell[4].split()) for cell in cells]
                    for box in list(boxes):
                        if left - 9 < box[0] < right and top - 9 < box[1] < bottom and words_of(box[4]) in known:
                            known.remove(words_of(box[4]))
                            boxes.remove(box)
                else:
                    text = " ".join(words_of(el) for *_, el in boxes)
                    cells = [cell for *place, lines in cells if (cell := (*place, unsaid(lines, text)))[4]]
                if cells:
                    boxes.append((left, top, right, bottom, self.group(cells, group["table"])))
            text = " ".join(el.text_content() for *_, el in boxes)
            for at_place, (*_, el) in enumerate(in_order(boxes, is_from_right(text))):
                page.insert(at_place, el)
            for label, said in (("notes", more["notes"]), ("comments", "\n".join(more["comments"]))):
                if said:
                    page.append(made("p", f"[{label}]"))
                    page.extend(made("p", line) for line in said.split("\n"))
            for el in page.iter() if self.raised else ():
                if len(el) == 0 and el.text:
                    el.text = self.raised.get(" ".join(el.text.split()), el.text)
            yield f"slide {n}{', hidden' if more['hidden'] else ''}", page

    def group(self, cells, is_table):
        """What is written in shapes that belong together: a table, or one after the other."""
        if not is_table:
            box = made("div")
            for *_, text in in_order(cells, is_from_right(" ".join(cell[4] for cell in cells))):
                box.extend(made("p", line) for line in text.split("\n"))
            return box
        columns, rows = sorted({cell[0] for cell in cells}), {}
        for left, top, _, _, text in cells:
            rows.setdefault(top, []).append((columns.index(left), made("td", " ".join(text.split()))))
        return grid([sorted(rows[top], key=lambda cell: cell[0]) for top in sorted(rows)])

    def table(self, el):
        """A table with each cell in its column, whatever is merged."""
        rows, taken = [], {}
        for n, tr in enumerate(el.iter("tr")):
            row, column = [], 0
            for td in tr.iterchildren("td", "th"):
                while (n, column) in taken:
                    column += 1
                wide, high = number(td.get("colspan"), 1), number(td.get("rowspan"), 1)
                taken |= {(n + down, column + across): True for down in range(high) for across in range(wide)} if high > 1 else {}
                row.append((column, td))
                column += wide
            rows.append(row)
        return grid(rows)
