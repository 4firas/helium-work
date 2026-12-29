"""Turns the bytes of a page into its letters, however they are stored."""
import re
import unicodedata
from collections import Counter
from functools import lru_cache
from math import exp, log

# Names for ways to store letters that every browser takes for a larger set, and some that Python has under another name.
ENCODINGS = {
    **dict.fromkeys(("iso-8859-1", "iso8859-1", "latin1", "latin-1", "us-ascii", "ascii"), "cp1252"), "iso-8859-9": "cp1254", "x-mac-roman": "mac_roman",
    **dict.fromkeys(("iso-8859-11", "tis-620", "windows-874"), "cp874"), **dict.fromkeys(("gb2312", "gb_2312-80", "gbk", "x-gbk"), "gb18030"), "big5": "big5hkscs",
    **dict.fromkeys(("shift_jis", "shift-jis", "sjis", "x-sjis", "windows-31j"), "cp932"), **dict.fromkeys(("euc-kr", "ks_c_5601-1987"), "cp949"),
}
# The ways letters were stored before there was one for all, the most usual first, each with the languages it was used for: their letters, the most frequent ones first.
# Of those that are written in Latin letters it is all of them, and of the others only their own.
LANGUAGES = """
cp1252 mac_roman
etainosrlhcdumpfgywbvkxzqjéñüöçáóèíäãâêàôúøåëßïæ
enirtsadhulgocmbwfkzpväüöjßyx–„“q
esianltroudcpmév’ghfqbèyxàjkz«»êœçâwîôûùï…
eaosnirldtcumpgbfvóyhqáízéxjúñkw«»¿¡ü
aeosirdntmculpvgfbãçéhqzáíxõóêjúàôkâyw
eiaonltrscdumpgvfzh’bàqèùkyòwéìx
enatroidslgvmhkuczwbpjfyëéïöxüq
enratslidomgkväufåhpböcyjxwzéq
ernstoiladgmkfvupbhæyåøjcwzxéq
aintesukloämrpvyjhgdöbfc–wåxq
rainseltugmðfkovhójíbáþdyöæpúéý„“cwx
cp1251 koi8_r koi8_u iso8859_5 cp866
оениатсрлвмкдпягыузчьйбхцжюэф—щшё«»ъ№
онаітсиервмлкудпяьзбхгчйюцїжшєф—щ«»№
аоеитнрсвлдкпзмъягчубцжщйхфш–ю„“№
аоеинрстувкдјмлпгзцчбњшхљфћжђ„”“–—
gb18030
，的。中国、在为（）是一太阳有于和大年“”之水文以地人时代：学成内子不存上化原分星度民《》始主发市日了而等方容其生用城后史期目条来家自出个
cp932 euc_jp
の、るにはと。がたいてなでをしれ市都ーこすよあも陽ら太ンさっかり・おスうまルリ地的ア年やくトイ中ロ人（）えラ化部め大き星世コ度業一生心フニそけせちつわどべょゅァィゥェォッャュョ
cp1250 iso8859_2
eaoinzrswctykdmpujlłghbęąóśżfńć–xvź„”q
oenatsvlirkmuídcphzáějybéřčžýšůfgxúňó–wťďq
oeanisrtvklmpdhjuczáybéčíýžúšgfťľóôďäňx–ĺwŕq
ealtsnkirozgéámybvfdphöóőujcíüűú–„”xwq
eairtnuloscdmpăfvîţşgzbâhxkjyw–„”q
aeionsjrutvlkmpdzgčcbšhćfžđwyxq
eaoinstrljvmkdpubzgčhcšžfywüxq
cp1256 iso8859_6
اليمنورتةسبعدفكقهشأحجطضىخ،غثصإذزًءظئَآُؤِّْ؛؟
اردهنومتبشسک‌زلخگجف،عآپحطقصچژغثَذضظئ«»ًِ؛ُّْأ؟
ارکومہےتنسدںلبعشجقف،پھصزطخآگحثئڑٹذچظڈًغض؟
cp1254
aeilrnkıdtmysuoşbüvgzöhçğpcfjâwxq
cp949
이다는에의로도지양태하가시서은기을한으고대구성있자나를수어적인부라중상주면되사전보해과리일정계만그동들며된소것게여광거문스아층때원심장분와화
big5hkscs
，的。中國、在為（）是太一陽有於和大年「」之水文以地人時代：學成內不存上子化原星分度民《》始主發市日了而方容其生用等史後期目城條來家自出個
cp1253 iso8859_7
ατοιενρησπκυμςλόίάέήγωδφύθχώβξζψ΄–«»
cp1255
יוהרמלשתבאנעםפקכדחסטגןצזךץ־ף–
cp874
ารนกงอม่เัะบทยคลวปีหืิ้สจแดตขชศพใำุ์ษ็ูึไถฐธโณญซฒภ“”ผ
cp1257
iasetorunkmldpvjėgyžbšcųūhį–fąčęzxwq
asieturonāklmpvdzjēīgbcšūfļžņhģ—ķčwxyq
aeislntukdomrvpgäjhõbüöfcyšžwxzq
"""
# Signs that every language has, the most frequent first, and where those are that Chinese, Japanese and Korean really use.
SIGNS = {sign: 0.06 * exp(-4 * n / 32) for n, sign in enumerate("’\u00a0–“”—…‘•·©®×°»™€£«›§½²³´„±¼\u00ad¿¡№")}
IN_USE = {
    "gb18030": rb"[\xa1-\xa3\xb0-\xd7][\xa1-\xfe]", "big5hkscs": rb"[\xa1-\xc6].", "cp932": rb"[\x81-\x97].", "euc_jp": rb"[\xa1-\xa5\xb0-\xcf].",
    "cp949": rb"[\xa1-\xa3\xb0-\xc8][\xa1-\xfe]",
}
LATIN = ("cp1252", "cp1250", "cp1254", "cp1257")


@lru_cache(1)
def languages():
    """How often each letter comes in each language, by the ways that is stored."""
    known, names = [], ()
    for line in LANGUAGES.strip().split("\n"):
        if re.match(r"[a-z]+\d", line):
            names = line.split()
            continue
        shares = {letter: exp(-4.5 * n / len(line)) for n, letter in enumerate(line)}
        # Plain letters are counted by themselves. In English most others are signs, and of those of Chinese, Japanese and Korean these are only half.
        plain, own = (sum(share for letter, share in shares.items() if (letter < "\x7f") == is_plain) for is_plain in (True, False))
        own /= 0.2 if not known else 0.5 if names[0] in IN_USE else 0.97
        known.append((names, {letter: share / (plain if letter < "\x7f" else own) for letter, share in shares.items()}))
    # Names and foreign words bring in the letters of its neighbours.
    return [(names, dict.fromkeys((letter for others, often in known if others == names for letter in often), 2e-3) | often) for names, often in known]


def likely(body):
    """How a text is most likely stored, going by its letters: each way makes other ones of it, and only one makes those that a language often has."""
    texts, best = {}, (float("-inf"), "cp1252")
    plain = Counter(letter for letter in body.decode("ascii", "ignore").lower() if letter.isalpha())
    # How well the plain letters fit each language that is written in them.
    fits = {n: sum(count * log(often.get(letter, 2e-4)) for letter, count in plain.items()) for n, (names, often) in enumerate(languages()) if names[0] in LATIN}
    closest = max(fits.values())
    for n, (names, often) in enumerate(languages()):
        for name in names:
            if name not in texts:
                text = body.decode(name, "replace")
                counts = Counter(letter for letter in text if letter > "\x7f")
                # 1 stands for a letter of its own and 2 for a sign, as neither number is in any text.
                kinds = {letter: "\1" if unicodedata.category(letter)[0] in "LM" else " " if letter == "\u00a0" else "\2" for letter in counts}
                shape = re.sub("[A-Za-z]", "a", text).translate({ord(letter): kind for letter, kind in kinds.items()})
                odd = sum(count for letter, count in counts.items() if kinds[letter] == "\1")
                texts[name] = counts, odd, *(len(re.findall(look, shape)) for look in ("(?=a\1|\1a)", "(?=[\1\2]{2})", "(?<![a\1])\1(?![a\1])"))
            counts, odd, mixed, together, alone = texts[name]
            score = -4 * (name != names[0]) - 0.1 * n - 3 * alone
            for letter, count in counts.items():
                share = max(often.get(letter, 0), SIGNS.get(letter, 0)) or 0.3 * often.get(letter.lower(), 0)
                if not share and name in IN_USE:
                    share = 1.2e-4 if re.fullmatch(IN_USE[name], letter.encode(name, "replace"), re.S) else 1e-7
                score += count * log(share or (1e-7 if letter == "\ufffd" or letter < "\xa0" else 2e-4))
            if n in fits:
                # Letters beyond the plain ones stand by themselves in a word there, and in the others among their own kind.
                score += max(fits[n] - closest, -4 * odd) - 3 * together
            else:
                score -= min(0.35 * plain.total(), 2 * odd) + (4 * mixed if name not in IN_USE else -3 * alone)
            best = max(best, (score, name), key=lambda one: one[0])
    return best[1]


def around(body):
    """What stands around the letters beyond the plain ones, as the rest is the same however it is stored."""
    parts, last = [], 0
    for part in re.finditer(rb"[\x80-\xff][^<>\n]{0,40}", body):
        parts += [b"\n", re.split(rb"[<>\n]", body[max(last, part.start() - 40):part.start()])[-1]] if part.start() > last else []
        parts.append(part[0])
        last = part.end()
        if len(parts) > 1500:
            break
    return b"".join(parts)


def misfits(body):
    """How many bytes of a text are not UTF-8."""
    return body.decode("utf-8", "replace").count("\ufffd") - body.count("\ufffd".encode())


def mixed(body):
    """A page in UTF-8 with a few bytes that are not: either parts put in from elsewhere that are stored in another way, or letters that were cut in the middle."""
    parts = re.split(rb"(?<=[>\n])", body)
    odd = {part for part in set(parts) if not part.isascii() and misfits(part) > 0.2 * len(re.findall(rb"[\x80-\xff]", part))}
    # A text that was shortened may end in the middle of a letter.
    cut = rb"(?:[\xc2-\xdf]|[\xe0-\xef][\x80-\xbf]?|[\xf0-\xf4][\x80-\xbf]{0,2})(?![\x80-\xffA-Za-z])"
    way = likely(around(b"\n".join(odd))) if any(misfits(re.sub(cut, b"", part)) for part in odd) else "utf-8"
    return "".join(part.decode(way if part in odd else "utf-8", "replace") for part in parts)


def read(body, said=""):
    """What a site sent as text, with what it `said` about it. Many tell only in the page itself how its letters are stored, and some nowhere or wrongly."""
    for start, name in ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
        if body.startswith(start):
            return body[len(start):].decode(name, "replace")
    # Where every other byte is empty a letter takes two.
    first, second = (body[n:20_000:2].count(0) for n in (0, 1))
    if max(first, second) > max(10 * min(first, second), 0.02 * len(body[:20_000])):
        return body.decode("utf-16-be" if first > second else "utf-16-le", "replace")
    inside = re.search(rb"(?i)<meta[^>]+charset\s*=\s*[\"']?\s*([\w.:-]+)|<\?xml[^>]+encoding=[\"']([\w.:-]+)", body[:5000])
    said = [*re.findall(r"(?i)charset=\s*[\"']?([\w.:-]+)", said), *((inside[1] or inside[2]).decode() for inside in [inside] if inside)]
    names = [ENCODINGS.get(name.lower(), name.lower()) for name in said]
    if re.search(rb"\x1b\$[@B]", body):
        return body.decode("iso2022_jp", "replace")
    seven = next((name for name in names if name.startswith("iso-2022") and b"\x1b" in body), None)
    text = body.decode(seven or "utf-8", "replace")
    # Other ways to store letters hardly ever look like UTF-8, so that is certain whatever the site says.
    foreign = len(body) - len(body.translate(None, bytes(range(128, 256))))
    wrong = misfits(body)
    if wrong <= 0.2 * foreign:
        return mixed(body) if wrong else text
    for name in names:
        try:
            if not name.startswith(("utf", "iso-2022")):
                return body.decode(name, "replace")
        except LookupError:
            continue
    return body.decode(likely(around(body)), "replace")
