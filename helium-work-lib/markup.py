"""Turns the source of a page into a tree that has all of it, and says in plain letters what stands there raised, lowered or counted."""
import re
from collections import Counter

from lxml import html

# Tags that hold others and stay open until they are closed, which people forget to do.
OPEN = re.compile(r"""(?ix)<(/?)(?!(?:area|base|br|col|embed|hr|img|input|link|meta|param|source|track|wbr|p|li|td|th|tr|dt|dd|option|optgroup|thead|tbody|tfoot
    |colgroup|html|head|body|script|style|title|textarea)\b)([a-z][\w:-]*)\b[^>]*>""")
# What stands raised behind a number to say which one of a row it is: in English and French, and in languages where that is a single letter.
WHICH, WHICH_SHORT = re.compile("st|nd|rd|th|er|re|\u00e8re|\u00e8me|eme|nde"), re.compile("[aeo]s?|[dmntv][aeo]|ste")
SHORTER = ("fr", "es", "pt", "it", "ca", "gl", "nl")
# How Mr, Dr and the like were once written, and letters that are raised already or never are.
TITLE, NOT_RAISED = re.compile(r"(?:rs?|mes?|lles?|gr|ie|ssrs|essrs)\.?"), re.compile("[\u00b9\u00b2\u00b3\u0620-\u064a\u2070-\u209f]")


def flatter(source):
    """A source without the tags that are nested so deep that the parser would stop there. Browsers do much the same."""
    depth, left_out = 0, Counter()

    def kept(tag):
        nonlocal depth
        name = tag[2].lower()
        if tag[1]:
            if left_out[name]:
                left_out[name] -= 1
                return ""
            depth = max(0, depth - 1)
        elif depth < 500:
            depth += 1
        else:
            left_out[name] += 1
            return ""
        return tag[0]

    return OPEN.sub(kept, source)


def tree(source):
    """The tree of a page. The parser on its own drops what comes after the page has ended, though browsers show it, and stops without a word at long texts
    and where tags are nested deep."""
    source = source.decode("utf-8", "replace") if isinstance(source, bytes) else source
    source = re.sub(r"(?i)^\s*<\?xml[^>]*>|</(?:body|html)\s*>", "", source)
    parser = html.HTMLParser(encoding="utf-8", huge_tree=True)
    page = html.document_fromstring(source.encode("utf-8", "replace"), parser)
    if any(error.type_name == "ERR_RESOURCE_LIMIT" for error in parser.error_log):
        page = html.document_fromstring(flatter(source).encode("utf-8", "replace"), html.HTMLParser(encoding="utf-8", huge_tree=True))
    return page


def raised(kind, part, before, after="", noted=False, tongue=""):
    """How a part of a line that is raised or lowered (`kind` is sup or sub) reads as plain text, or 10\u00b2\u00b3 would turn into 1023. Around it stand `before`
    and `after`, and if it only leads to a note it is `noted`."""
    said = part.strip()
    if not kind or not said or re.search(r"[\r\n\v]", said):
        return part
    first, _, last = part.partition(said)
    return first + with_sign(kind, said, before + first, last or after, noted, tongue) + last


def with_sign(kind, said, before, after, noted, tongue):
    """What `raised` makes of the words in such a part."""
    if not re.search(r"[\w+\u2212-]", said) or said[0] in "[(" or before.endswith("[") or NOT_RAISED.search(said) or (TITLE.fullmatch(said) and re.search(r"\b[MD]$", before)):
        return said
    if len(re.findall(r"[^\W\d_]{2,}", said)) > 2:
        # Small print.
        return f" {said}" if before[-1:].strip() else said
    if said.isdigit() and (after.lstrip()[:1] == "\u2044" if kind == "sup" else re.search(r"\d\s?[/\u2044]\s?$", before)):
        # A fraction.
        return f" {said}" if kind == "sup" and before[-1:].isdigit() else said
    if not before[-1:].strip() and not (after[:1].isalnum() and len(said) <= 5):
        return said
    if kind == "sup":
        if noted:
            return f"[{said}]"
        if before[-1:].isdigit() and (WHICH.fullmatch(said.lower()) or (tongue[:2].lower() in SHORTER and WHICH_SHORT.fullmatch(said.lower()))):
            return said
        if re.fullmatch(r"\d\d", said) and re.search(r"[$\u20ac\u00a3\u00a5]\s?\d[\d,]*$", before):
            return f".{said}"
        if said in ("TM", "SM"):
            return "\u2122" if said == "TM" else "\u2120"
    elif re.fullmatch(r"\d[\d.,]*[a-z]?", said) and re.search(r"[^\W\d_]$|[)\]]$", before) and not after[:1].isdigit():
        # CO\u2082 is written like this everywhere.
        return said
    return f"{'^' if kind == 'sup' else '_'}{f'{{{said}}}' if len(said) > 1 or after[:1].isdigit() else said}"


def written(n, kind):
    """A number in a list the way it is counted there."""
    def letters(alphabet):
        return alphabet[(n - 1) % len(alphabet)] * ((n - 1) // len(alphabet) + 1) if n > 0 else str(n)

    if kind in ("lower-alpha", "upper-alpha"):
        # On web pages ab follows aa.
        text = ""
        while n > 0:
            n, left = divmod(n - 1, 26)
            text = chr(97 + left) + text
        return text if kind == "lower-alpha" else text.upper()
    if kind in ("lowerLetter", "upperLetter", "a", "A"):
        return letters("abcdefghijklmnopqrstuvwxyz" if kind in ("lowerLetter", "a") else "ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    if kind in ("lowerRoman", "upperRoman", "i", "I"):
        roman, left = "", n
        for size, sign in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
            roman += sign * (left // size)
            left %= size
        return roman if kind in ("lowerRoman", "i") else roman.upper()
    if kind == "arabicAlpha":
        return letters("أبتثجحخدذرزسشصضطظعغفقكلمنهوي")
    if kind == "arabicAbjad":
        return letters("أبجدهوزحطيكلمنسعفصقرشتثخذضظغ")
    if kind == "hindiNumbers":
        return str(n).translate({48 + digit: 0x660 + digit for digit in range(10)})
    return "" if kind == "none" else f"{n:02}" if kind == "decimalZero" else str(n)
