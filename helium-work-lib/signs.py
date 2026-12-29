"""The signs that some fonts draw in the places of letters, such as a tick for \u00fc. A PDF then often only has the letter. And the sign of the Omani
rial, which many files have as a mere shape."""
import re
from functools import lru_cache
from itertools import pairwise

from pymupdf import mupdf


# What each font has in the places from the blank on.
FONTS = {
    "wingdings": (
        " 🖉✂✁👓🕭🕮🕯🕿✆🖂🖃📪📫📬📭📁📂📄🗏🗐🗄⌛🖮🖰🖲🖳🖴🖫🖬✇✍🖎✌👌👍👎☜☞☝☟🖐☺😐☹💣☠🏳🏱✈☼💧❄🕆✞🕈✠✡☪☯ॐ☸♈♉♊♋♌♍♎♏♐♑♒♓🙰🙵●🔾■□🞐❑❒⬧⧫◆❖⬥⌧⮹⌘🏵🏶🙶🙷 ⓪①②③④⑤⑥⑦⑧⑨⑩⓿❶❷❸❹"
        "❺❻❼❽❾❿🙢🙠🙡🙣🙞🙜🙝🙟·•▪⚪🞆🞈◉◎🔿▪☐🟂✦★✶✴✹✵⯐⌖⟡⌑⯑✪✰🕐🕑🕒🕓🕔🕕🕖🕗🕘🕙🕚🕛⮰⮱⮲⮳⮴⮵⮶⮷🙪🙫🙕🙔🙗🙖🙐🙑🙒🙓⌫⌦⮘➢⮙⮛⮈⮊⮉⮋🡨🡪🡩🡫🡬🡭🡯🡮🡸🡺🡹🡻🡼🡽🡿🡾⇦⇨⇧⇩⬄⇳⬀⬁⬃⬂🢬🢭✗✔☒☑ "
    ),
    "wingdings2": (
        " 🖊🖋🖌🖍✄✀🕾🕽🗅🗆🗇🗈🗉🗊🗋🗌🗍📋🗑🗔🖵🖶🖷🖸🖭🖯🖱🖒🖓🖘🖙🖚🖛👈👉🖜🖝🖞🖟🖠🖡👆👇🖢🖣🖑✗✓☒☑☒☒⮾⮿⦸⦸🙱🙴🙲🙳‽🙹🙺🙻🙦🙤🙥🙧🙚🙘🙙🙛⓪①②③④⑤⑥⑦⑧⑨⑩⓿❶❷❸❹❺❻❼❽❾❿ ☉🌕☽☾⸿✝🕇🕜🕝🕞🕟🕠🕡🕢🕣🕤"
        "🕥🕦🕧🙨🙩•●⚫⬤🞅🞆🞇🞈🞊⦿◾■◼⬛⬜🞑🞒🞓🞔▣🞕🞖🞗⬩⬥◆◇🞚◈🞛🞜🞝⬪⬧⧫◊🞠◖◗⯊⯋◼⬥⬟⯂⬣⬢⯃⯄🞡🞢🞣🞤🞥🞦🞧🞨🞩🞪🞫🞬🞭🞮🞯🞰🞱🞲🞳🞴🞵🞶🞷🞸🞹🞺🞻🞼🞽🞾🞿🟀🟂🟄✦🟉★✶🟋✷🟏🟒✹🟃🟇✯🟍🟔⯌⯍※⁂      "
    ),
    "wingdings3": (
        " ⭠⭢⭡⭣⭦⭧⭩⭨⭰⭲⭱⭳⭶⭸⭻⭽⭤⭥⭪⭬⭫⭭⭍⮠⮡⮢⮣⮤⮥⮦⮧⮐⮑⮒⮓⮀⮃⭾⭿⮄⮆⮅⮇⮏⮍⮎⮌⭮⭯⎋⌤⌃⌥⎵⍽⇪⮸🢠🢡🢢🢣🢤🢥🢦🢧🢨🢩🢪🢫←→↑↓↖↗↙↘🡘🡙▲▼△▽◄►◁▷◣◢◤◥🞀🞂🞁 🞃▲▼◀▶⮜⮞⮝⮟🠐🠒🠑🠓🠔🠖🠕"
        "🠗🠘🠚🠙🠛🠜🠞🠝🠟🠀🠂🠁🠃🠄🠆🠅🠇🠈🠊🠉🠋🠠🠢🠤🠦🠨🠪🠬🢜🢝🢞🢟🠮🠰🠲🠴🠶🠸🠺🠹🠻🢘🢚🢙🢛🠼🠾🠽🠿🡀🡂🡁🡃🡄🡆🡅🡇⮨⮩⮪⮫⮬⮭⮮⮯🡠🡢🡡🡣🡤🡥🡧🡦🡰🡲🡱🡳🡴🡵🡷🡶🢀🢂🢁🢃🢄🢅🢇🢆🢐🢒🢑🢓🢔🢖🢕🢗               "
    ),
    "webdings": (
        " 🕷🕸🕲🕶🏆🎖🖇🗨🗩🗰🗱🌶🎗🙾🙼🗕🗖🗗⏴⏵⏶⏷⏪⏩⏮⏭⏸⏹⏺🗚🗳🛠🏗🏘🏙🏚🏜🏭🏛🏠🏖🏝🛣🔍🏔👁👂🏞🏕🛤🏟🛳🕬🕫🕨🔈🎔🎕🗬🙽🗭🗪🗫⮔✔🚲□🛡📦🛱■🚑🛈🛩🛰🟈🕴⚫🛥🚔🗘🗙❓🛲🚇🚍⛳🛇⊖🚭🗮|🗯🗲 🚹🚺🛉🛊🚼👽🏋⛷🏂🏌🏊🏄🏍🏎🚘🗠"
        "🛢💰🏷💳👪🗡🗢🗣✯🖄🖅🖃🖆🖹🖺🖻🕵🕰🖽🖾📋🗒🗓📖📚🗞🗟🗃🗂🖼🎭🎜🎘🎙🎧💿🎞📷🎟🎬📽📹📾📻🎚🎛📺💻🖥🖦🖧🕹🎮🕻🕼📟🖁🖀🖨🖩🖿🖪🗜🔒🔓🗝📥📤🕳🌣🌤🌥🌦☁🌧🌨🌩🌪🌬🌫🌜🌡🛋🛏🍽🍸🛎🛍Ⓟ♿🛆🖈🎓🗤🗥🗦🗧🛪🐿🐦🐟🐕🐈🙬🙮🙭🙯🗺🌍🌏🌎🕊"
    ),
    "symbol": (
        " !∀#∃%&∋()∗+,−./0123456789:;<=>?≅ΑΒΧΔΕΦΓΗΙϑΚΛΜΝΟΠΘΡΣΤΥςΩΞΨΖ[∴]⊥_‾αβχδεφγηιϕκλμνοπθρστυϖωξψζ{|}∼                 "
        "                €ϒ′≤⁄∞ƒ♣♦♥♠↔←↑→↓°±″≥×∝∂•÷≠≡≈…⏐⎯↵ℵℑℜ℘⊗⊕∅∩∪⊃⊇⊄⊂⊆∈∉∠∇®©™∏√⋅¬∧∨⇔⇐⇑⇒⇓◊⟨®©™∑⎛⎜⎝⎡⎢⎣⎧⎨⎩⎪ ⟩∫⌠⎮⌡⎞⎟⎠⎤⎥⎦⎫⎬⎭ "
    ),
    "dingbats": (
        " ✁✂✃✄☎✆✇✈✉☛☞✌✍✎✏✐✑✒✓✔✕✖✗✘✙✚✛✜✝✞✟✠✡✢✣✤✥✦✧★✩✪✫✬✭✮✯✰✱✲✳✴✵✶✷✸✹✺✻✼✽✾✿❀❁❂❃❄❅❆❇❈❉❊❋●❍■❏❐❑❒▲▼◆❖◗❘❙❚❛❜❝❞                 "
        "                 ❡❢❣❤❥❦❧♣♦♥♠①②③④⑤⑥⑦⑧⑨⑩❶❷❸❹❺❻❼❽❾❿➀➁➂➃➄➅➆➇➈➉➊➋➌➍➎➏➐➑➒➓➔→↔↕➘➙➚➛➜➝➞➟➠➡➢➣➤➥➦➧➨➩➪➫➬➭➮➯ ➱➲➳➴➵➶➷➸➹➺➻➼➽➾ "
    ),
    "mtextra": "   `^~˙ ⌣⌢       ⎪⎪⎪⎪⎪⎪⎪⎪ ∼≃⊲≪⊳≫≜≙≐∐ƛ⎪⎪⎪⎪∩℧…⋯⋮⋰⋱∥∵∡∢ ∪△□▭▱↗↙�↘↖�‵↦↕⇕○⊙≻ ℏ   ℓ∓ ∘≺�→←↔�⇀↼�  ⎪⎪⎪⎪ ⇄��⇌��⇀↽                         ℝℤℂℚℕ 〚〛",
}
# The same fonts by other names.
ALSO = {"monotypesorts": "dingbats"}
# Pieces of tall brackets and the like have no public letters, but in all fonts the same ones. Marks for a typesetting program are drawn as blanks, and
# what is a hyphen for the end of a line elsewhere is drawn like any other.
# What stands for the ends of a brace over a formula and the like, which say nothing by themselves but have their place in its lines. It goes in the end.
NOTHING = "\u200b"
# What is no letter by itself, or only one of a private kind. Then the name in the font can still tell.
ODD = {chr(code) for code in (*range(0x20), *range(0x7F, 0xA0), *range(0xF6BE, 0xF800), 0xFFFD)}
PIECES = {0xF8E5 + n: sign for n, sign in enumerate("‾⏐⎯®©™⎛⎜⎝⎡⎢⎣⎧⎨⎩⎪⎮⎞⎟⎠⎤⎥⎦⎫⎬⎭")} | {0xF0B7: "•", 0xAD: "-"} | dict.fromkeys(range(1, 9), " ")
# A line with nothing else in it says nothing.
MERE_PIECES = "".join(sign for code, sign in PIECES.items() if code > 0xF8EA) + "\ufffd| "
NAMES = re.compile(r"(?:itc|euclid ?)?(?:zapf)?(symbol(?=$|mt|ps|,|-)|wingdings ?[23]?|webdings|dingbats|monotype ?sorts|(?:mt[ -]?|(?<=euclid)|(?<=euclid ))extra)")
# Fonts that have only numbers for names, and what these stand for: Zapf's Dingbats in the order of their places, and those of TeX that are for the lines and
# arrowheads of diagrams, or for a few signs that others lack.
NUMBERED = [(re.compile(kind), signs) for kind, signs in {
    "(?:itc)?(?:zapf)?dingbats": dict(zip((
        "1 2 202 3 4 5 119 118 117 11 12 13 14 15 16 105 17 18 19 20 21 22 23 24 25 26 27 28 6 7 8 9 10 29 30 31 32 33 34 35 36 37 38 39 40 41 42 43 44 45 46 47 48 "
        "49 50 51 52 53 54 55 56 57 58 59 60 61 62 63 64 65 66 67 68 69 70 71 72 73 74 203 75 204 76 77 78 79 81 82 83 84 97 98 99 100 101 102 103 104 106 107 108 112 "
        "111 110 109 120 121 122 123 124 125 126 127 128 129 130 131 132 133 134 135 136 137 138 139 140 141 142 143 144 145 146 147 148 149 150 151 152 153 154 155 "
        "156 157 158 159 160 161 163 164 196 165 192 166 167 168 169 170 171 172 173 162 174 175 176 177 178 179 193 180 199 181 200 182 201 183 184 197 185 194 198 "
        "186 195 187 188 189 190 191").split(), FONTS["dingbats"].replace(" ", ""))),
    r"linew?\d": {"45": "\u2192", "27": "\u2190", "54": "\u2191", "63": "\u2193", "18": "\u2197", "82": "\u2198", "9": "\u2196", "73": "\u2199"},
    r"xy[a-z]{4}\d|lcirclew?\d": {},
    r"lasyb?\d": {
        "1": "\u25c1", "2": "\u22b4", "3": "\u25b7", "4": "\u22b5", "48": "\u2127", "49": "\u22c8", "50": "\u25a1", "51": "\u25c7", "59": "\u21dd", "60": "\u228f", "61": "\u2290"
    },
}.items()]
# What the fonts of TeX call signs that have no name in the file itself. For each size of a bracket or a sum they have another.
CALLED = dict(pair.split() for pair in """
    summation \u2211, product \u220f, coproduct \u2210, integral \u222b, contintegral \u222e, radical \u221a, union \u22c3, intersection \u22c2, unionmulti \u2a04,
    unionsq \u2a06, logicaland \u22c0, logicalor \u22c1, circleplus \u2a01, circlemultiply \u2a02, circledot \u2a00, hat ^, tilde ~, parenleft (, parenright ),
    bracketleft [, bracketright ], braceleft {, braceright }, floorleft \u230a, floorright \u230b, ceilingleft \u2308, ceilingright \u2309, angbracketleft \u27e8,
    angbracketright \u27e9, vextendsingle |, vextenddouble \u2016, arrowvert |, arrowvertdbl \u2016, slash /, backslash \\, mapsto \u21a6, element \u2208, owner \u220b,
    universal \u2200, existential \u2203, logicalnot \u00ac, emptyset \u2205, similarequal \u2243, equivasymptotic \u224d, precedes \u227a, precedesequal \u2aaf,
    follows \u227b, followsequal \u2ab0, lessmuch \u226a, greatermuch \u226b, latticetop \u22a4, perpendicular \u22a5, turnstileleft \u22a2, turnstileright \u22a3,
    subsetsqequal \u2291, supersetsqequal \u2292, intersectionsq \u2293, wreathproduct \u2240, openbullet \u25e6, diamondmath \u22c4, circleminus \u2296,
    circledivide \u2298, circlecopyrt \u25cb, star \u22c6, triangleright \u25b7, triangleleft \u25c1, triangle \u25b3, triangleinv \u25bd, lscript \u2113, weierstrass \u2118,
    Rfractur \u211c, Ifractur \u2111, aleph \u2135, nabla \u2207, prime \u2032, infinity \u221e, arrownortheast \u2197, arrowsoutheast \u2198, arrownorthwest \u2196,
    arrowsouthwest \u2199, arrowdblboth \u21d4, arrowboth \u2194, section \u00a7, square \u25a1, squaresolid \u25a0, ff ff, fi fi, fl fl, ffi ffi, ffl ffl,
    nequal \u2260, nelement \u2209, simequal \u2243, Minus \u2212, solidmultimap \u22b8, radicalbt \u221a
""".split(",")) | dict.fromkeys(
    "radicaltp radicalvertex arrowhookleft arrowhookright bracehext bracehtipupleft bracehtipupright bracehtipdownleft bracehtipdownright".split(), NOTHING
)
SIZES = re.compile(r"(?:text|display|[bB]igg?|wide(?:r|st)?)$")
# Fonts with small capitals, old figures and the like name them after the usual ones.
KINDS = re.compile(r"(\w+?)(small|oldstyle|superior|inferior|fitted)")
# The Omani rial got this sign in 2025. Few programs know it yet, so a text has its letters instead: see `spell`.
RIAL = "\u20c4"
# The usual drawings of it: which spots of a grid over it are filled, the first one being the lowest bit.
ACROSS, DOWN = 20, 12
RIALS = (
    0x1ffff03c0000600003007fff8000c0000c00004000040030000390000e00,
    0x1ffff00c000060000100ffff800080000000004000000020000300000e00,
    0x0ffff1fffe00f00007807fff8ffff8000c0000c0010000388001f0000e00,
    0x3ffff3fffe007807fffcffffc000c0030000388003f8003f0001e0000000,
    0x1ffff1fffe03e0000f007fff8ffff8000800188001d8001f0001f0000600,
    0x3ffff3fffe00f007fffcffffc00180010800188001f8003f0001e0000000,
)


@lru_cache(500)
def meant_by(font):
    """What the letters of a font stand for, as a table for `translate`. One without a public name, from 0xF000 on, always gives a place in the font.
    Others do unless the font has a sign that goes by that letter, as then the file seems to have the right names."""
    if font.startswith("Omr"):
        return dict.fromkeys((*range(0x21, 0x700), *range(0xE000, 0xF900)), RIAL)
    name = NAMES.match(font.lower())
    kind = re.sub("[ -]", "", name[1]) if name else ""
    kind = "mtextra" if kind.endswith("extra") else ALSO.get(kind, kind)
    signs = dict(enumerate(FONTS[kind], 0x20)) if kind else {}
    letters, own = {}, {"\u00b5", *signs.values()}
    for place, sign in signs.items():
        letter = bytes([place]).decode("cp1252", "ignore")
        if sign != " " and letter not in ("", *own) and (letter.isalpha() or not 0x7F < place < 0xA0):
            letters[ord(letter)] = sign
    return PIECES | {0xF000 + place: sign for place, sign in signs.items() if sign != " " or place == 0x20} | letters


@lru_cache(500)
def numbered(font):
    """What the numbers stand for that a font has for names, or nothing if it is not one of those."""
    return next((signs for kind, signs in NUMBERED if kind.match(font.lower())), None)


def usual(name):
    """What all programs call by a name."""
    code = mupdf.fz_unicode_from_glyph_name(name)
    return PIECES.get(code) or (chr(code) if code not in (0, 0xFFFD) else "")


def called(name, font=""):
    """The sign by a name from a font, or nothing."""
    signs = numbered(font)
    if signs is not None:
        number = re.fullmatch(r"[a-z](\d+)", name)
        # The lines of a diagram are mere blanks.
        return signs.get(number[1], "" if "dingbats" in font.lower() else " ") if number else ""
    name = name.partition(".")[0]
    if kind := KINDS.fullmatch(name):
        letter = usual(kind[1])
        return letter.lower() if kind[2] == "small" else letter
    # Some have another drawing of a sign by its name with an A or a number.
    return CALLED.get(name) or CALLED.get(SIZES.sub("", name)) or (usual(name[:-1]) if re.fullmatch("[A-Za-z]{2,}[A1]", name) else "")


def spell(text, name):
    """A text with the rial's letters, `name`, in the place of its sign."""
    return re.sub(rf"(\w?){RIAL}(?=(\w?))", lambda found: f"{found[1]}{' ' * bool(found[1])}{name}{' ' * bool(found[2])}", text)


def sides_of(drawing):
    """The edges of a filled shape as straight lines, in shares of its box."""
    (left, top, right, bottom), parts = drawing["rect"], []
    for kind, *points in drawing["items"]:
        if kind == "c":
            steps = [((1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t ** 3) for t in (0, 0.2, 0.4, 0.6, 0.8, 1)]
            points = [[sum(share * point[n] for share, point in zip(step, points)) for n in (0, 1)] for step in steps]
        elif kind != "l":
            return []
        points = [((x - left) / (right - left), (y - top) / (bottom - top)) for x, y, *_ in points]
        if parts and max(abs(a - b) for a, b in zip(parts[-1][-1], points[0])) < 0.001:
            parts[-1] += points[1:]
        else:
            parts.append(points)
    return [side for points in parts for side in pairwise([*points, points[0]])]


def spots_of(drawing):
    """Which spots of a grid over a shape are filled."""
    sides, spots = sides_of(drawing), 0
    for row in range(DOWN):
        y, turns = (row + 0.5) / DOWN, 0
        crossings = sorted(((b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0], 1 if b[1] > a[1] else -1) for a, b in sides if (a[1] > y) != (b[1] > y))
        for (start, turn), (end, _) in pairwise(crossings):
            turns += turn
            for column in range(max(0, round(start * ACROSS)), min(ACROSS, round(end * ACROSS)) if turns else 0):
                spots |= 1 << (row * ACROSS + column)
    return spots


def rials_in(drawn):
    """Where a page has the rial's sign as a shape. All others tried had less than 0.7 in common with it, and different hands at drawing it over 0.9."""
    found = []
    for drawing in drawn:
        left, top, right, bottom = drawing["rect"]
        if "f" in drawing["type"] and bottom - top > 2 and 1.2 < (right - left) / (bottom - top) < 2.6 and 15 <= len(drawing["items"]) <= 140:
            spots = spots_of(drawing)
            if any((spots & known).bit_count() > 0.8 * (spots | known).bit_count() for known in RIALS):
                found.append(drawing["rect"])
    return found
