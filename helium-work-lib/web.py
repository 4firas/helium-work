"""Fetching, text extraction and search for `helium-work read` and `find`.

Reads one JSON request on stdin and writes one JSON object per result on stdout.
"""
import hashlib
import html as entities
import json
import math
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from datetime import date, timedelta
from itertools import islice
from queue import Empty, LifoQueue
from threading import BoundedSemaphore, Lock, Timer
from urllib.parse import parse_qs, parse_qsl, quote, unquote, urlencode, urljoin, urlsplit, urlunsplit

import certifi
from curl_cffi import CurlOpt
from curl_cffi import requests as creq

import letters
import threads
from markup import raised, written

HERE = os.path.dirname(os.path.abspath(__file__))
MOST_PAGES = 60
MOST_LOOKS = 200
WHOLE = (0, 0, 1, 1)
ONE_PDF_AT_A_TIME = Lock()
# Files that can be read may be this large, and others only this large before it is clear that nobody wants to wait for them.
MAX_BYTES, MAX_UNREADABLE = 1_000_000_000, 40_000_000
# How long a file may take, in seconds, and how many bytes have to come each second.
LONGEST, SLOWEST = 600, 2000
# How long the Internet Archive may take to send a copy that nobody asked for by its own address, as many who run this stop waiting after two minutes.
LONGEST_COPY = 60
# How the files of office programs begin, and what the first file in an archive is called if it comes from one or is a book.
LIKE_PDF = ("xps", "cbz", "mobi")
SOURCE_FILES = (".md", ".markdown", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".py", ".css", ".sh")
OFFICE = (b"PK\x03\x04", b"\xd0\xcf\x11\xe0", b"{\\rtf", b"\x09\x08\x08\0", b"\x09\x08\x10\0", b"\x09\x04\x06\0", b"\x09\x02\x06\0", b"\x09\0\x04\0", b"\x09\0\x06\0")
IN_OFFICE = (b"[Content_Types].xml", b"mimetype", b"_rels/", b"docProps/", b"word/", b"xl/", b"ppt/", b"META-INF/", b"customXml/")
READABLE = (b"%PDF-", b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"II*\0", b"MM\0*", b"II+\0", b"8BPS")
THIN = 500
ARCHIVE = "web.archive.org"

WALLS = (
    "just a moment...", "cf-chl", "captcha-delivery.com", "px-captcha", "_incapsula_",
    "pardon our interruption", "unusual traffic", "verify you are human", "are you a robot",
    "blocked by network security", "access denied", "/cmd/anubis/", "pow_challenge",
)
# What pages say when they will not work without a browser. Amazon's bot check, for one, is a 157 character page.
NEEDS_BROWSER = re.compile(
    r"(?:enable|turn on|activate|allow|requires?|without|need) (?:javascript|cookies)\b|(?:javascript|cookies) (?:is|are|has been|must be) (?:currently )?(?:not |disabled|blocked|required|enabled|off)", re.I
)
LOGIN_PATH = re.compile(r"/(log-?in|sign-?in|sign_in|auth|sso|identifier|session/new)\b", re.I)
YOUTUBE = re.compile(r"^https?://(?:(?:www|m)\.)?(?:youtube\.com/(?:watch\?|shorts/|live/)|youtu\.be/)", re.I)
DECORATION = re.compile(r"avatar|favicon|sprite|spacer|pixel|blank|placeholder|\bicons?\b|emoji|logo|badge|/flags?/", re.I)
PERSON_OR_SITE = re.compile(r"/avatars?/|/profile_images/|favicon|(?:avatar|profile (?:picture|photo|image)) *$", re.I)
PICTURE_FILE = re.compile(r"^(?!.*/wiki/).*\.(?:jpe?g|png|webp|avif|gif)$", re.I)
CHART = re.compile(
    r"<canvas\b|<(?:div|section|figure|iframe|script)\b[^>]*(?:recharts|highcharts|echarts|apexcharts|amcharts|plotly|chart\.?js|"
    r"lightweight-charts|datawrapper|flourish|infogram|tableau|gstatic\.com/charts|/d3(?:\.v\d)?(?:\.min)?\.js)", re.I
)
BLOCKS = {
    "p", "div", "br", "hr", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "header", "hgroup", "ul", "ol", "dl", "menu",
    "table", "caption", "blockquote", "pre", "dt", "dd", "figure", "figcaption", "main", "aside", "form", "fieldset", "legend", "details", "summary",
    "option", "address", "center", "dialog", "search", "body",
}
NOT_TEXT = {"script", "style", "template", "head", "noscript", "iframe", "object", "audio", "canvas", "datalist"}
MENUS = {"nav", "footer", "details-menu", "reactions-menu"}
MENU_ROLES = {"navigation", "menu", "menubar", "contentinfo"}
MAIN_PARTS = {"article", "main"}
# Wikipedia keeps its language list and edit links inside the article, KaTeX draws every formula twice, and GitHub has a form behind every comment to hide it.
CLUTTER = re.compile(r"\b(?:vector-dropdown|mw-editsection|mw-jump-link|mw-cite-backlink|katex-html|js-minimize-comment)\b")
# Tags that change how a word looks, or where it leads, and an address or name that says that this is a note.
INLINE = {"a", "abbr", "b", "bdi", "bdo", "big", "cite", "code", "em", "font", "i", "ins", "mark", "q", "s", "small", "span", "strong", "sub", "sup", "time", "tt", "u", "var"}
NOTE = re.compile(r"(?i)doc-noteref|foot-?note|end-?note|note-?ref|#fn|\bfn-?ref|#cite|#ref\b|citation")
# How lists are counted, by the names that HTML and CSS have for that.
COUNTED = {
    "1": "decimal", "a": "lower-alpha", "A": "upper-alpha", "i": "i", "I": "I", "decimal": "decimal", "decimal-leading-zero": "decimalZero", "lower-alpha": "lower-alpha",
    "lower-latin": "lower-alpha", "upper-alpha": "upper-alpha", "upper-latin": "upper-alpha", "lower-roman": "i", "upper-roman": "I", "arabic-indic": "hindiNumbers",
}
# Stands for how deep in a list something is, until the text is whole.
DEEPER = "\ue0f2"
OWN_NUMBER = re.compile(r"[(\[]?(?:\d{1,3}(?:\.\d+)*|[a-z]|[ivx]{1,4})[.)\]](?:\s|$)")
# Empty boxes with these names are filled by JavaScript.
WAITING_BOX = re.compile(r"(?i)(?:^|[-_ ])(?:data|results?|listings?|table|products?|items|feed|cards|rows|grid|rankings?)(?:$|[-_ ])")
OTHER_BOX = re.compile(r"(?i)skip|modal|hover|taboola|radix|search|filter|legend|related|\bads?\b")
CAROUSEL = re.compile(r"(?i)swiper-wrapper|slick-track|splide__list|carousel-inner|owl-stage|glide__slides|embla__container")
VALUE = re.compile(r"(?i)(?:^|[-_ ])(?:price|rate|value|status|version|amount|balance|score|percent|change|temp(?:erature)?|speed)s?(?:$|[-_ ])")
NO_VALUE = re.compile(r"(?i)copy|icon|star|sr-only|line|syntax|rating|separator|token|badge|\bdot\b|bar\b")
# What pages say before their scripts have found anything.
SAYS_NOTHING = re.compile(
    r"(?im)^(?!no results$)(?:no|0) (?:[\w-]+ ){0,3}(?:data|results?|items|records|listings?|products?|matches|entries|jobs|prices|rates|events|offers|flights|properties)"
    r"(?: (?:found|available|yet|to (?:show|display)))*[.!]?$|^(?:nothing|none) (?:found|to (?:show|display))[.!]?$|"
    "^(?:\u0644\u0627 \u062a\u0648\u062c\u062f|\u0644\u0627 \u064a\u0648\u062c\u062f|\u0644\u0645 \u064a\u062a\u0645 \u0627\u0644\u0639\u062b\u0648\u0631 \u0639\u0644\u0649)"
    " (?:\\w+ ){0,2}(?:\u0628\u064a\u0627\u0646\u0627\u062a|\u0646\u062a\u0627\u0626\u062c|\u0639\u0646\u0627\u0635\u0631|\u0645\u0646\u062a\u062c\u0627\u062a|\u0623\u0633\u0639\u0627\u0631|\u0625\u0639\u0644\u0627\u0646\u0627\u062a|\u0648\u0638\u0627\u0626\u0641).{0,20}$"
)
# Notices about JavaScript that are not about what the page is there for.
SIDE_ISSUE = re.compile(r"(?i)sign up|subscri|comment|video|shar(?:e|ing)|newsletter|e-?mail|\bform\b|disqus|player")
COMMENTS = re.compile(r"(?i)(?:^|[-_ ])(?:comments(?!-(?:form|count|sort|link|title|button))|disqus|coral|spotim|conversations|giscus|utterances|hyvor)(?:$|[-_ ])")
FORMULA_CLASS = re.compile(r"latex|equation|formula|\bmath|\btex\b", re.I)
FORMULA_FILE = re.compile(r"latex\.php|codecogs|/(?:equations?|math)/", re.I)
CODE_LINE = re.compile(r"(?i)(?:^|[-_ ])line(?:$| )")
CODE_NUMBER = re.compile(r"(?i)line-?n|gutter|select-none|hidden=true")
ARABIC = re.compile("[\u0620-\u063f\u0641-\u064a\u0671-\u06d3]")
# What is written before a word without a blank: and, so, in, like, to, the.
PREFIXES = {"\u0648", "\u0641", "\u0628", "\u0643", "\u0644", "\u0627\u0644", "\u0648\u0627\u0644", "\u0628\u0627\u0644", "\u0641\u0627\u0644", "\u0643\u0627\u0644", "\u0644\u0644", "\u0648\u0644\u0644"}
# Arrows, stars, ticks, bullets, emoji and the letters of icon fonts.
SYMBOL = re.compile("[\u00b7\u2022\u2190-\u21ff\u2300-\u27bf\u2b00-\u2bff\ue000-\uf8ff\ufe0f\U0001f000-\U0001faff]")
OPENING, CLOSING = "([{<\u00ab\u201c\u2018$\u20ac\u00a3#@~_*\"'\\", ",.;:!?)]}>\u00bb\u201d\u2019%\u2026_*\"'\u060c\u061b\u061f\u3001\u3002"
# What stands on a page but is not about what it is there for, going by its name.
ASIDE = re.compile(
    r"(?i)cookie|consent|gdpr|modal|pop-?up|dialog|overlay|off-?canvas|drawer|newsletter|subscri|sidebar|widget|related|recommend|promo|advert|(?:^|[-_ ])ads?(?:$|[-_ ])|sponsor|"
    r"shar(?:e|ing)|social|log-?in|sign-?(?:in|up)|search|menu|(?:^|[-_ ])nav|skip|adblock|paywall|toolbar|install|pwa|usa-banner|language|locale|ticker|sr-only|"
    r"visually-?hidden|screen-reader|testimonial|review|carousel|marquee|announcement|cart|footer|site-?(?:header|title|description|branding)"
)
SKELETON = re.compile(r"(?i)skeleton|shimmer|placeholder-(?:glow|wave)|animate-pulse|\bload(?:ing|er)\b|\bspinner\b")
# A day as machines write it, and one as people do.
DAY = re.compile(r"((?:19|20)\d\d-\d\d-\d\d)(?:[T ](\d\d:\d\d)(?::\d\d(?:\.\d+)?)?(Z|[+-]\d\d:?\d\d)?)?")
SPELT_DAY = re.compile(r"(?i)^(?=.{6,60}$)(?=.*\b(?:19|20)\d\d\b).*(?:\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b|\d{1,2}[./-]\d{1,2}[./-])")
YEAR = re.compile("(?:19|20)\\d\\d|[\u0661\u0662][\u0660-\u0669]{3}")
# "3 days ago" in some languages, and what of that is about hours.
SINCE = re.compile(
    r"(?i)^\W*(?:about |over |almost |updated |posted |edited )*(?:\d+|an?|one|last|just|yesterday|today|now)\s?(?:s|sec|m|min|mo|h|hr|d|w|wk|y|yr|now|seconds?|minutes?|hours?|days?|weeks?|months?|years?|mins?|hrs?|yesterday|today)?s?\b(?: ago)?\W*$|"
    "\\bago\\b|\u0645\u0646\u0630|\u0642\u0628\u0644|\\bhace\\b|\\bil y a\\b|\\bvor \\d|\\bgeleden\\b|\u043d\u0430\u0437\u0430\u0434|\u524d$"
)
CLOCK, BARE = re.compile(r"(?i)\W*\d{1,2}[:.]\d\d(?:[:.]\d\d)?\s?(?:[ap]\.?m\.?)?(?:\s(?:gmt|utc|[a-z]{2,4}))?\W*$"), re.compile(r"(?i)(?:\W*\d+\W*|new|live)$")
HOURS = re.compile(r"(?i)\d\s?(?:s|sec|m|min|h|hr)s?\b|second|minute|hour|\bnow\b|\u0633\u0627\u0639|\u062f\u0642(?:\u064a|\u0627\u0626)\u0642|\u062b(?:\u0627\u0646\u064a|\u0648\u0627\u0646)")
# How a site says that a page is not free, for search engines.
PAID = re.compile(r'"isAccessibleForFree"\s*:\s*"?false', re.I)
# Attributes in which pages keep the address of a document that they show in themselves, the documents, and sites that are asked to show some.
VIDEO = re.compile(r"(?i)youtube(?:-nocookie)?\.com/(?:embed/|watch\?v=)(?!videoseries|live_stream)([\w-]{11})|youtu\.be/([\w-]{11})|player\.vimeo\.com/video/(\d+)")
DOCUMENT_AT = re.compile(r"(?i)^(?:data-)?(?:pdf|src|source|url|file|document|doc|book)(?:-?(?:pdf|url|src|source|file|link))?$")
DOCUMENT = re.compile(r"(?i)\.(?:pdf|docx?|pptx?|xlsx?|epub)(?:$|[?#])")
SHOWN_FOR = re.compile(r"(?i)[?&#](?:file|url|src|pdf|document|pdfurl)=([^&#]+)")
SHELVES = re.compile(r"(?i)^https://(?:docs\.google\.com/(?!forms|gview|viewer)|drive\.google\.com/file/|(?:e\.|www\.)?issuu\.com/|www\.scribd\.com/embeds/|(?:www\.)?slideshare\.net/|(?:[\w-]+\.)?calameo\.com/|www\.canva\.com/design/)")


def is_onion(url):
    return (urlsplit(url).hostname or "").rstrip(".").endswith(".onion")


def ca_bundle():
    """certifi rather than curl_cffi's default, which picks macOS's older /etc/ssl/cert.pem and misses newer CAs."""
    behind_proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    return (behind_proxy and os.environ.get("SSL_CERT_FILE")) or certifi.where()


class NotText(Exception):
    """A large file that has no text to read."""


def is_text(body):
    return not re.search(rb"[\0-\x08\x0e-\x1a\x1c-\x1f]", body[:5000])


def can_be_read(start):
    """Whether a file that begins this way has anything to read."""
    if start.startswith(b"PK\x03\x04"):
        return start[30:].startswith(IN_OFFICE)
    return start.startswith((*READABLE, *OFFICE)) or is_text(start)


class Body:
    """What a site sends, taken in piece by piece. A page has to be there in time, as a browser may do better, unless it is so long that a browser would
    only have to start over: then it has `most` seconds. A file may go on as long as it keeps coming. Those are in `files` meanwhile."""

    def __init__(self, patience, most, keep, files):
        self.began, self.patience, self.most, self.keep, self.files = time.time(), patience, most, keep, files
        self.pieces, self.size, self.start = [], 0, b""

    def take(self, piece):
        self.pieces.append(piece)
        self.size += len(piece)
        if len(self.start) < 1000:
            self.start += piece[:1000]
            if self.start.lstrip(b"\xef\xbb\xbf \t\r\n")[:1] not in (b"<", b""):
                self.files.append(self)
        spent = time.time() - self.began
        if self not in self.files and spent > (self.most if self.size > 20_000 * spent else self.patience):
            raise TimeoutError("it took too long")
        if self.size > MAX_UNREADABLE and not self.keep and not can_be_read(self.start):
            raise NotText
        if self.size > MAX_BYTES:
            raise RuntimeError(f"it is larger than {MAX_BYTES // 1_000_000} MB")
        return len(piece)


def forwarded(r):
    """Where a small page leads by itself, as some sites only put one before another. None for all others."""
    if r.status_code != 200 or len(r.content) > 5000:
        return None
    page = r.content.decode("utf8", "replace")
    if urlsplit(r.url).hostname != "t.co":
        # What only counts without JavaScript is mostly a page that says so.
        page = re.sub(r"(?is)<noscript.*?</noscript>", "", page)
    for tag in re.findall(r"(?i)<meta\b[^>]*>", page):
        to = re.search(r"""(?i)content\s*=\s*["']?\s*([0-4])(?:\.\d+)?\s*[;,]\s*(?:url\s*=\s*)?["']?([^"'>]+)""", tag)
        if to and re.search(r"""(?i)http-equiv\s*=\s*["']?refresh""", tag):
            address = urljoin(r.url, entities.unescape(to[2]).strip())
            if address != r.url and address.startswith(("http://", "https://")):
                return address
    return None


def request(url, tor=None, login=None, timeout=12, method="GET", keep=False, files=None, page=False, longest=LONGEST, **kw):
    """One answer from the web, or over `tor`. A file that is only wanted to `keep` does not need to have any text. With `page` it follows small pages that
    only lead to another."""
    if is_onion(url) and not tor:
        raise RuntimeError(".onion addresses only load over tor")
    if urlsplit(url).hostname == ARCHIVE and method == "GET" and not tor:
        # It turns away whatever only passes for a browser.
        return request_by_macos(url, min(8, timeout), math.ceil(timeout + 8), kw.get("headers") or {}, longest)
    args = {"impersonate": "chrome", "verify": ca_bundle()}
    if tor:
        proxy = f"socks5h://{login}:x@127.0.0.1:{tor['port']}"
        # An onion address is its own key, so self-signed certificates there are normal.
        args = {"impersonate": "tor145", "proxies": {"http": proxy, "https": proxy}, "verify": not is_onion(url) and certifi.where()}
    connecting = timeout if tor else min(8, timeout)
    patience = timeout + (0 if tor else connecting)
    files = [] if files is None else files
    limits = {CurlOpt.TIMEOUT_MS: LONGEST * 1000, CurlOpt.LOW_SPEED_LIMIT: SLOWEST, CurlOpt.LOW_SPEED_TIME: math.ceil(patience)}
    with creq.Session(curl_options=limits, **args) as s:
        def ask(address, method="GET", **kw):
            body = Body(patience, patience if tor else 90, keep, files)
            try:
                r = s.request(method, address, timeout=(connecting, timeout), content_callback=body.take, **kw)
            finally:
                if body in files:
                    files.remove(body)
            r.content = b"".join(body.pieces)
            return r

        try:
            r = ask(url, method, **kw)
        except creq.exceptions.CertificateVerifyError as e:
            if tor or method != "GET" or "local issuer" not in str(e):
                raise
            return request_by_macos(url, connecting, math.ceil(patience), kw.get("headers") or {})
        for _ in range(5 if page and not tor and not keep else 0):
            address = forwarded(r)
            if address is None:
                break
            try:
                r = ask(address)
            except creq.exceptions.RequestException:
                break
        return r


def request_by_macos(url, connecting, patience, headers, longest=LONGEST):
    """For sites that send only part of their certificate. macOS's own curl finds the rest, as browsers do, and still refuses false ones."""
    chrome = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/154.0.0.0 Safari/537.36"
    with tempfile.NamedTemporaryFile() as f:
        named = [part for name, value in {"User-Agent": chrome, **headers}.items() for part in ("-H", f"{name}: {value}")]
        limits = ["--connect-timeout", str(connecting), "--max-time", str(longest), "--speed-limit", str(SLOWEST), "--speed-time", str(patience), "--max-filesize", str(MAX_BYTES)]
        done = subprocess.run(["/usr/bin/curl", "-sSL", "--compressed", *named, *limits, "-o", f.name, "-w", "%{json}", "--", url], capture_output=True, text=True)
        if done.returncode:
            raise RuntimeError(done.stderr.split("\n")[0])
        about, r = json.loads(done.stdout), creq.Response()
        r.status_code, r.url, r.content = about["http_code"], about["url_effective"], f.read()
        r.headers["content-type"] = about["content_type"] or ""
    return r


def request_file(url):
    """A file on this Mac, as if a site had sent it."""
    path, r = unquote(urlsplit(url).path), creq.Response()
    with open(path, "rb") as f:
        r.status_code, r.url, r.content = 200, url, f.read()
    # `file` can label a whole Markdown guide or test script as HTML because of one example.
    if path.lower().endswith(SOURCE_FILES) and is_text(r.content):
        r.headers["content-type"] = "text/plain"
    else:
        r.headers["content-type"] = subprocess.run(["/usr/bin/file", "-b", "--mime-type", "--", path], capture_output=True, text=True).stdout.strip()
    return r


def request_fetched(about):
    """A file that a browser has fetched, as if the site had sent it here."""
    r = request_file("file://" + quote(about["path"]))
    r.status_code, r.url = about["status"], about["final"]
    r.headers["content-type"], r.headers["content-disposition"] = about["type"] or r.headers["content-type"], about["about"]
    return r


def name_of(r):
    """What a site calls a file it sends."""
    about = r.headers.get("content-disposition") or ""
    name = re.search(r"(?i)filename\*\s*=\s*utf-8''([^;]+)", about) or re.search(r'(?i)filename\s*=\s*"?([^";]+)', about)
    return unquote(name[1]).strip() if name else None


def in_words(error):
    """What went wrong, without the parts of curl's messages that only a programmer needs."""
    text = re.sub(r"Failed to perform, curl: \(\d+\) |^curl: \(\d+\) |\. See https://curl\S+.*", "", str(error)).strip()
    silent = re.match(r"Operation too slow.*?(\d+) seconds", text)
    return f"the site sent next to nothing for {silent[1]} s" if silent else text


def tor_login(url, tor):
    return hashlib.sha256(f"{tor['identity']}:{urlsplit(url).hostname}".encode()).hexdigest()[:16]


def request_tor(url, tor, timeout=60, hedge_after=7, attempts=4, keep=False):
    """Circuits stall at random, so race fresh ones and keep the first answer."""
    deadline, running, error, target, files = time.time() + timeout, {}, None, url, []
    pool = ThreadPoolExecutor(attempts)
    for attempt in range(attempts):
        login = tor_login(url, tor) if attempt == 0 else secrets.token_hex(8)
        left = deadline - time.time()
        if left <= 0:
            break
        running[pool.submit(request, target, tor, login, left, keep=keep, files=files)] = target
        until = deadline if attempt == attempts - 1 else min(deadline, time.time() + hedge_after)
        while running and (files or time.time() < until):
            done, _ = wait(running, timeout=max(0.5 if files else 0, until - time.time()), return_when=FIRST_COMPLETED)
            for f in done:
                tried = running.pop(f)
                if not f.exception():
                    return f.result()
                error = f.exception()
                if is_onion(url):
                    scheme, rest = tried.split("://", 1)
                    target = ("http" if scheme == "https" else "https") + "://" + rest
            if done and attempt < attempts - 1:
                break
    raise error or TimeoutError("no answer over tor")


def tidy(text):
    text = re.sub(r"[ \t\xa0\u200b]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", re.sub(r" ?\n ?", "\n", text)).strip()


def in_menu(el):
    return any(p.tag in ("nav", "footer") for p in el.iterancestors())


def leads_to(base, address):
    """The whole address of something on a page, the way a browser takes it."""
    return re.sub(r"[\t\r\n]", "", urljoin(base, address.strip())).replace(" ", "%20")


def versions(url):
    """The same picture in a size worth looking at, where its address shows how to ask for one, then as the page has it."""
    larger = re.sub(r"(wikimedia\.org/.*/)(\d+)px-", lambda m: f"{m[1]}{max(1280, int(m[2]))}px-", url)
    larger = re.sub(r"(pbs\.twimg\.com/media/.*[?&]name=)\w+", r"\1large", larger)
    larger = re.sub(r"(i\.ytimg\.com/vi/[\w-]+/)\w+", r"\1maxresdefault", larger)
    larger = re.sub(r"-\d{2,3}x\d{2,3}(\.(?:jpe?g|png|webp))$", r"\1", larger)
    original = re.sub(r"thumb(\.wikimedia\.org/.*?)/thumb(/.+)/[^/]+$", r"upload\1\2", url)
    return list(dict.fromkeys([larger, original, url]))


def sharpest(srcset):
    """Address and width of the version nearest 2000 pixels wide, about the most that agents can see. An original can be 10 MB."""
    sizes = [(address, float(n), unit) for address, n, unit in re.findall(r"([^\s,]\S*)\s+([\d.]+)([wx])", srcset or "") if float(n)]
    if not sizes:
        return (srcset or "").strip().split(" ")[0].rstrip(","), 0
    address, n, unit = min(sizes, key=lambda s: abs(math.log(s[1] / 2000)))
    return address, n if unit == "w" else 0


def pictures(doc, base):
    """Pictures that carry content, each in its largest version. Icons, logos, avatars and tracking pixels are left out."""
    found, seen = [], set()
    for img in sorted(doc.iter("img"), key=in_menu):
        width, height = (int(m.group()) if (m := re.match(r"\d+", img.get(side) or "")) else 0 for side in ("width", "height"))
        full = next((a.get("href") or "" for a in img.iterancestors("a")), "")
        source = img.getparent().find("source") if img.getparent() is not None and img.getparent().tag == "picture" else None
        # Pictures that load late keep their address in an attribute such as data-lazy-srcset.
        best, best_width = sharpest(", ".join(value for name, value in img.items() if name.endswith("srcset")))
        addresses = [
            full if max(width, best_width) < 1000 and PICTURE_FILE.search(urlsplit(full).path) else "", best,
            *(value for name, value in img.items() if re.search(r"^data-.*(?:src|original)$", name)), img.get("src"),
            sharpest(source.get("srcset"))[0] if source is not None else "",
        ]
        url = leads_to(base, next((a for a in addresses if a and not a.startswith("data:")), ""))
        small = 0 < min(width or 9999, height or 9999) < 80
        icon = PERSON_OR_SITE.search(f"{urlsplit(url).path} {img.get('alt') or ''}") or (
            max(width, height) < 200 and DECORATION.search(f"{urlsplit(url).path} {img.get('class') or ''}"))
        if not url.startswith(("http", "file:") if base.startswith("file:") else "http") or url == base or versions(url)[0] in seen or small or icon:
            continue
        seen.add(versions(url)[0])
        figure = next(img.iterancestors("figure"), None)
        caption = figure.find(".//figcaption") if figure is not None else None
        label = img.get("alt") or (caption.text_content() if caption is not None else "") or img.get("title") or ""
        found.append({"text": tidy(label).replace("\n", " ")[:200], "url": url, **({"width": width, "height": height} if width and height else {})})
    main = doc.xpath("//meta[@property='og:image']/@content")
    if len(found) < 3 and main and versions(leads_to(base, main[0]))[0] not in seen:
        found.append({"text": "main picture", "url": leads_to(base, main[0])})
    return found


def place_late_parts(doc, html):
    """React sends slow parts at the end of the page, for a script to move to where they belong. This does the same."""
    holes = {el.get("id"): el for el in doc.xpath("//template[starts-with(@id, 'B:') or starts-with(@id, 'P:')]")}
    moves = {part: hole for hole, part in re.findall(r'\("(B:\w+)","(S:\w+)"', html)} | dict(re.findall(r'\("(S:\w+)","(P:\w+)"', html))
    for part in doc.xpath("//div[@hidden and starts-with(@id, 'S:')]"):
        hole = holes.get(moves.get(part.get("id"), "B" + part.get("id")[1:]))
        if hole is None or hole.getparent() is None or any(el is part for el in hole.iterancestors()):
            continue
        for waiting in list(hole.itersiblings()) if hole.get("id").startswith("B:") else []:
            if not isinstance(waiting.tag, str) and (waiting.text or "").strip() == "/$":
                break
            waiting.getparent().remove(waiting)
        hole.getparent().replace(hole, part)


def when(said, exact):
    """What a time on a page, such as "3 days ago", leaves out, going by the time that is there for machines. If the day is named, that is only the year,
    since the day can be another one where the site is."""
    if not SINCE.search(said):
        day, numbers = date.fromisoformat(exact[1]), {int(n) for n in re.findall(r"\d+", re.sub(r"\d+[:.]\d\d", "", said))}
        for near in (day, day - timedelta(1), day + timedelta(1)):
            if near.day in numbers:
                return str(near.year)
    if not exact[2] or not HOURS.search(said):
        return exact[1]
    return f"{exact[1]} {exact[2]} {'UTC' if re.fullmatch('Z|[+-]00:?00', exact[3] or '') else exact[3] or ''}".strip()


def date_exactly(doc):
    """Adds the date to words such as "3 days ago" if the page has it for machines, as such words say nothing once the page has been put aside. Some
    dates are only there for machines until a script has run. Gives how many letters that adds."""
    added = 0
    names = {"time": ("datetime", "title"), "span": ("title",), "abbr": ("title",), "a": ("title",)}
    dated = [el for el in doc.iter() if isinstance(el.tag, str) and any(el.get(name) is not None for name in names.get(el.tag, ("datetime", "ts") if "-" in el.tag else ()))]
    found = [(el, " ".join(el.text_content().split())) for el in dated]
    # In a table of times the date is clear without this.
    table = sum(bool(CLOCK.match(said)) for _, said in found) > 3
    for el, said in found:
        if len(said) > 60 or YEAR.search(said) or BARE.match(said) or (table and CLOCK.match(said)) or in_menu(el) or any(part.get("datetime") for part in el.iterdescendants("time")):
            continue
        exact, told = DAY.match(el.get("datetime") or el.get("ts") or ""), (el.get("title") or "").strip()
        if not exact and not SINCE.search(said):
            continue
        try:
            exact = exact or DAY.match(told)
            missing = when(said, exact) if exact else told if SPELT_DAY.search(told) else ""
        except ValueError:
            continue
        added += len(missing) + 3 if missing else 0
        if missing and said:
            if len(el):
                el[-1].tail = f"{el[-1].tail or ''} ({missing})"
            else:
                el.text = f"{el.text} ({missing})"
        elif missing:
            el.text = missing
    return added


def name_videos(doc):
    """Puts the address of a video where a page shows it, since nothing else would tell that there is one. Of YouTube's this program can give the words."""
    known = set()
    for el in doc.xpath("//body//*[@*[contains(., 'youtu') or contains(., 'vimeo')] or @videoid or @data-videoid]"):
        if not isinstance(el.tag, str) or el.tag in ("a", "area", "link", "meta", "script", "img", "source", "button", "input", "form"):
            continue
        short = (el.get("videoid") or el.get("data-videoid") or el.get("data-youtube-id") or "") if "youtube" in f"{el.tag} {el.attrib}" else ""
        found = VIDEO.search(" ".join(el.attrib.values()).replace("\\/", "/")) or re.fullmatch(r"([\w-]{11})()()", short)
        if not found or found.group(found.lastindex) in known:
            continue
        known.add(found.group(found.lastindex))
        address = f"https://vimeo.com/{found[3]}" if found[3] else f"https://www.youtube.com/watch?v={found[1] or found[2]}"
        about = " ".join((el.get("title") or el.get("aria-label") or el.get("playlabel") or "").split())[:150]
        line = doc.makeelement("p")
        line.text = f"[video: {'' if not about or re.fullmatch('(?i)(?:youtube |vimeo )?(?:video )?player', about) else f'{about}, '}{address}]"
        if el.tag in ("iframe", "embed", "object"):
            line.tail = el.tail
            el.getparent().replace(el, line)
        else:
            line.tail, el.text = el.text, None
            el.insert(0, line)


def documents_in(doc, base):
    """The addresses of documents that a page shows in itself, as many ministries do with laws. Their text is not on the page."""
    found = {}
    for el in doc.iter():
        if not el.attrib or not isinstance(el.tag, str) or el.tag in ("a", "area", "link", "meta", "script", "button", "input", "option", "source", "img", "form", "video", "audio"):
            continue
        framed = el.tag in ("iframe", "embed", "object")
        for name, value in el.items():
            if not (name in ("src", "data", "data-src", "data-lazy-src") if framed else DOCUMENT_AT.match(name)):
                continue
            inner = SHOWN_FOR.search(value)
            address = unquote(inner[1]) if inner and DOCUMENT.search(unquote(inner[1])) else value.strip()
            if DOCUMENT.search(address) or el.get("type") == "application/pdf" or (framed and SHELVES.match(address)):
                found.setdefault(leads_to(base, address))
    return [url for url in found if url.startswith(("http", "file:") if base.startswith("file:") else "http")][:20]


def frames_in(root, base, documents):
    """An iframe can carry its own HTML. For a separate page keep its address, without visiting it."""
    from lxml import etree
    import markup

    for el in root.iter("iframe", "frame"):
        if any(a.get("hidden") is not None or a.get("aria-hidden") == "true" or a.tag in ("nav", "footer", "template", "noscript") for a in (el, *el.iterancestors())):
            continue
        if re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", el.get("style") or "", re.I):
            continue
        if any((n := re.fullmatch(r"(\d{1,8})(?:px)?", el.get(axis) or "")) and int(n[1]) < low for axis, low in (("width", 120), ("height", 80))):
            continue
        title = " ".join((el.get("title") or el.get("aria-label") or "").split())[:160]
        src = el.get("src") or el.get("data-src") or ""
        if re.search(r"(?i)\b(?:ads?|advertising|sponsored|doubleclick|googlesyndication|recaptcha|captcha)\b", f"{title} {src} {el.get('id', '')}"):
            continue
        if el.get("srcdoc") is not None:
            try:
                frame = markup.tree(el.get("srcdoc"))
                if any((field.get("type") or "").lower() == "password" for field in frame.iter("input")):
                    continue
                words = render(main_part(frame))
            except (ValueError, TypeError, SyntaxError, etree.Error):
                continue
            if words:
                yield {"title": title or " ".join((frame.findtext(".//title") or "").split())[:160], "text": words}
        elif src.strip():
            try:
                url = leads_to(base, src)
                at = urlsplit(url)
                if at.scheme in ("http", "https") and at.hostname and not at.username and not at.password and url not in documents and not DOCUMENT.search(url) and not SHOWN_FOR.search(url):
                    yield {"title": title or at.hostname, "url": url}
            except ValueError:
                continue


def partial_tables(root):
    """Some grids report how many rows there are but supply only the rows in view."""
    for table in root.iterfind(".//*[@aria-rowcount]"):
        raw = table.get("aria-rowcount", "").strip()
        if not re.fullmatch(r"[0-9]{1,12}", raw) or table.get("aria-hidden") == "true" or table.get("hidden") is not None:
            continue
        shown = sum(1 for row in table.xpath(".//tr|.//*[@role='row']") if row.get("hidden") is None and row.get("aria-hidden") != "true")
        if 0 < shown < int(raw):
            label = " ".join((table.get("aria-label") or table.findtext("caption") or "").split())[:100]
            yield {"label": label, "shown": shown, "total": int(raw)}


def in_main(el):
    return any(a.tag in MAIN_PARTS or a.get("role") == "main" for a in el.iterancestors())


def in_links(el):
    return sum(len(link.text_content().strip()) for link in el.iter("a", "button"))


def is_menu(el):
    if el.tag == "footer":
        # The foot of an article can hold its notes, sources or date, and that of a book its licence.
        own, linked = own_text(el), in_links(el)
        return (own <= linked and el.find(".//time") is None) if in_main(el) else own < 1500 or own < 10 * linked
    if el.get("hidden") is not None and any("error" in name for name in (*el.keys(), el.get("class") or "")):
        # What a page would say if something went wrong.
        return True
    return el.tag in MENUS or el.get("role") in MENU_ROLES or bool(CLUTTER.search(el.get("class") or ""))


def spell(el):
    """MathML as TeX, because as plain text it loses its fractions, powers and indices."""
    name = el.tag.split(":")[-1] if isinstance(el.tag, str) else ""
    parts = [spell(child) for child in el]
    if name in ("", "annotation", "annotation-xml", "mphantom"):
        return ""
    if not parts:
        text = re.sub(r"[\u2061-\u2064]", "", el.text or "").strip()
        return f"{text} " if name == "mi" and len(text) > 1 else text
    a, b, c = [*parts, "", "", ""][:3]
    return {
        "mfrac": f"\\frac{{{a}}}{{{b}}}", "mroot": f"\\sqrt[{b}]{{{a}}}", "msqrt": f"\\sqrt{{{''.join(parts)}}}",
        "msub": f"{a}_{{{b}}}", "munder": f"{a}_{{{b}}}", "msup": f"{a}^{{{b}}}", "mover": f"{a}^{{{b}}}",
        "msubsup": f"{a}_{{{b}}}^{{{c}}}", "munderover": f"{a}_{{{b}}}^{{{c}}}",
        "mtr": " & ".join(parts) + r" \\ ", "mfenced": f"({', '.join(parts)})",
    }.get(name, "".join(parts))


def formula_in(el):
    """The TeX of a formula, however the page holds it, or nothing if this is no formula."""
    if el.tag in ("math", "mml:math"):
        source = el.get("alttext") or el.findtext(".//annotation[@encoding='application/x-tex']")
        wiki = re.search(r'"extsrc":("(?:[^"\\]|\\.)*")', el.get("data-mw") or "")
        return source or (json.loads(wiki.group(1)) if wiki else spell(el))
    if el.tag == "script" and (el.get("type") or "").startswith("math/tex"):
        return el.text
    if el.tag == "img" and (FORMULA_CLASS.search(el.get("class") or "") or FORMULA_FILE.search(el.get("src") or "")):
        twin = el.getprevious()
        return el.get("alt") if twin is None or twin.find(".//math") is None else None
    return None


def apart(before, after, beside):
    """Whether two pieces of text with only tags between them are words of their own. Pages often keep them apart by their style alone, so that as plain
    text a price would run into its date. Two elements `beside` each other hardly ever hold parts of one word, but text next to an element can."""
    a, b, last, first = before[-1], after[0], before.split()[-1], after.split()[0]
    if a in OPENING or b in CLOSING:
        return False
    if SYMBOL.match(a) or SYMBOL.match(b):
        return a.isalnum() or b.isalnum()
    if a.isdigit() and re.match(r"[-+][\d.]+%", first):
        return True
    if beside:
        # Letters with an effect each, and phonetic spelling with a hint for each sound.
        if (len(before.strip()) == len(after.strip()) == 1 and a.isalnum() and b.isalnum()) or "\u0250" <= a <= "\u02ff" or "\u0250" <= b <= "\u02ff":
            return False
        if "-" in (a, b):
            return "-" in (last, first)
        if "+" in (a, b):
            return not (b if a == "+" else a).isdigit()
        return not a > "\u2e80" < b and (a != "." or b.isupper() or b.isdigit() or b > "\u0600")
    if a in ".:;!?)":
        return b.isupper() or ARABIC.match(b) is not None or (b.isdigit() and a in ")!?")
    if ARABIC.match(a) and last in PREFIXES:
        return False
    if ARABIC.match(a) or ARABIC.match(b):
        return a.isalnum() and b.isalnum()
    if a.isdigit():
        return b.isdigit() or b in "$\u20ac\u00a3" or (b.isupper() and first[1:2].islower())
    if a.isalpha() and a < "\u2e80":
        return (b.isdigit() and len(last) > 1) or (a.islower() and b.isupper()) or b in "$\u20ac\u00a3"
    return False


def words_in(element):
    """The words of a drawing that is part of a page, in rows, unless they are no more than the letters of an icon."""
    texts = ["".join(text.itertext()).strip() for text in element.iter("text", "foreignobject")]
    if max(map(len, texts), default=0) < 2 or sum(map(len, texts)) < 5:
        return ""
    import svg

    try:
        return svg.words_of(svg.Drawing.in_page(element))
    except Exception:
        return "\n".join(texts)


def text_after(el):
    """The first letters right behind an element, in the same line."""
    while not el.tail:
        near = el.getnext()
        if near is None and el.getparent() is not None and el.getparent().tag in INLINE:
            el = el.getparent()
        elif near is None or isinstance(near.tag, str):
            return near.text_content()[:5] if near is not None and near.tag in INLINE - {"sup", "sub"} else ""
        else:
            # A comment.
            el = near
    near = el.getnext()
    return "\u2044" if el.tail.strip() == "/" and near is not None and near.tag == "sub" else el.tail[:5]


def beside_line(el, before, tongue):
    """What stands raised or lowered in a line as plain text, or None if that is more than a few words."""
    if any(isinstance(part.tag, str) and part.tag not in INLINE for part in el.iter()):
        return None

    def inside(part):
        said = part.text or ""
        for child in part:
            if isinstance(child.tag, str) and child.get("hidden") is None and not re.search(r"display:\s*none", child.get("style") or ""):
                said += raised(child.tag, inside(child), said, child.tail or "") if child.tag in ("sup", "sub") else inside(child)
            said += child.tail or ""
        return re.sub(r"\s+", " ", said)

    said, links = inside(el), [link for link in (*el.iter("a"), *islice(el.iterancestors("a"), 1)) if link.get("href")]
    noted = bool(links) and re.sub(r"\W", "", "".join(link.text_content() for link in links)) == re.sub(r"\W", "", el.text_content())
    return raised(el.tag, said, before, text_after(el), noted, tongue) if said.strip() else None


def signs_of(group):
    """What stands before each item of a list whose order matters, as far as its source tells. One inside of another is often counted in letters, but that
    only the style of the site says, so it gets no numbers."""
    style = re.search(r"list-style(?:-type)?:\s*([\w-]+)", group.get("style") or "")
    named = re.search(r"(?:lower|upper)-(?:alpha|latin|roman)", " ".join(f"{el.get('class')} {el.get('data-mw-group')}" for el in (group, *islice(group.iterancestors(), 2))))
    kind = group.get("type") or (style and style[1]) or (named and named[0]) or ("none" if any(True for _ in group.iterancestors("ol")) else "decimal")
    items, back = group.findall("li"), group.get("reversed") is not None

    def number(said, usual):
        return int(said) if re.fullmatch(r"\s*-?\d{1,6}\s*", said or "") else usual

    signs, n = {}, number(group.get("start"), len(items) if back else 1)
    for item in items:
        n = number(item.get("value"), n)
        signs[item] = f"{written(n, COUNTED[kind])}. " if kind in COUNTED else "- "
        n += -1 if back else 1
    return signs


def render(root, noscript=False):
    """Everything there is to read, in order, with headings, lists, table rows, code and formulas kept recognisable."""
    from lxml import etree

    out, pre, skip, cell = [], 0, None, None
    # Which tags have come since the last piece of text, how many elements with code in them are open, and the words of each drawing so far.
    crossed, code, drawn = set(), 0, []
    # What stands before the next words, as they begin an item of a list, and what does before each item of those with an order.
    signs, counted = [], {}
    tongue = next((a.get("lang") for a in (root, *root.iterancestors()) if a.get("lang")), "")

    def add(text):
        if not text:
            return
        if signs and not text.strip():
            return
        if signs:
            own = OWN_NUMBER.match(text.lstrip()) or text.strip() == signs[-1].strip(f" .{DEEPER}")
            # An item that begins with a list of its own needs no sign besides those of that list.
            first, *others = [*(sign for sign in signs[:-1] if not sign.endswith("- ")), re.sub(r"\w+\. $", "- ", signs[-1]) if own else signs[-1]]
            out.append(first + "".join(sign.lstrip(DEEPER) for sign in others))
            signs.clear()
            text = text.lstrip()
        if out and crossed and not (pre or code or "glue" in crossed or out[-1][-1:].isspace() or text[0].isspace()):
            if apart(out[-1], text, len(crossed) > 1):
                out.append(" ")
        crossed.clear()
        out.append(text if pre else re.sub(r"\s+", " ", text))

    def newline():
        # A table row stays on one line, unless its cells hold whole paragraphs.
        if out and not out[-1].endswith("\n"):
            out.append("\n" if cell is None else " ")

    for event, el in etree.iterwalk(root, events=("start", "end", "comment", "pi")):
        tag = el.tag if isinstance(el.tag, str) else None
        if tag and skip is None:
            crossed |= {event, *(["glue"] if tag in ("sup", "sub", "wbr") else [])}
            if tag in ("code", "kbd", "samp") or (tag == "dt" and "sig" in (el.get("class") or "").split()):
                code += 1 if event == "start" else -1
        if event == "start" and skip is None:
            if tag in ("math", "mml:math", "script", "img") and (formula := (formula_in(el) or "").strip()):
                add(f" ${formula}$ ")
                skip = el
                continue
            if el is not root and (tag in NOT_TEXT or is_menu(el)) and not (noscript and tag == "noscript"):
                skip = el
                continue
            if tag == "select" and len(el) > 30:
                skip = el
                continue
            if tag in ("sup", "sub") and not pre and (text := beside_line(el, "".join(out[-4:])[-20:], tongue)) is not None:
                add(text)
                skip = el
                continue
            if tag == "a" and out and re.match(r"[^\s(\[]", out[-1][-1:]) and re.fullmatch(r"\s*(?:\d{1,3}|[*\u2020\u2021\u00a7])\s*", el.text_content()) and NOTE.search(f"{el.get('role')} {el.get('class')} {el.get('id')} {el.get('href')}"):
                add(f"[{el.text_content().strip()}]")
                skip = el
                continue
            if tag == "a" and (el.text or "").strip() in ("#", "\u00b6", "\u00a7") and (el.get("href") or "").startswith("#"):
                # A heading's link to itself.
                skip = el
                continue
            if tag in ("svg", "img"):
                # In tables a tick or a cross is often a picture, and its label is all there is to read.
                label = el.get("aria-label") or el.get("alt") or (tag == "svg" and el.findtext(".//{*}title")) or ""
                if 0 < len(label) <= 40 and any(a.tag in ("td", "th") for a in el.iterancestors()):
                    add(f" {label} ")
                elif tag == "svg" and (words := words_in(el)):
                    # Many pages have a drawing twice, once for phones.
                    known = {word.lower() for word in words.split()}
                    if not any(known <= other for other in drawn):
                        newline()
                        out.append(f"[in a drawing]\n{words}\n" if "\n" in words else f"{words}\n")
                        drawn.append(known)
                skip = el if tag == "svg" else None
                continue
            if tag in BLOCKS:
                newline()
            if tag == "pre":
                out.extend(f"{sign.strip(f' {DEEPER}')}\n" for sign in signs if not sign.endswith("- "))
                signs.clear()
                out.extend([] if pre else ["```\n"])
                pre += 1
            elif not pre:
                if re.fullmatch("h[1-6]", tag):
                    out.append("#" * int(tag[1]) + " ")
                    # Such lists are mostly rows of boxes, which show no numbers.
                    signs.clear()
                elif tag == "li":
                    group = el.getparent()
                    if group is not None and group.tag == "ol" and el not in counted:
                        counted |= signs_of(group)
                    signs.append(DEEPER * (sum(a.tag in ("ul", "ol") for a in el.iterancestors()) - 1 if cell is None else 0) + counted.get(el, "- "))
                elif tag in ("td", "th"):
                    out.extend([" | "] if el.getprevious() is not None else [])
                    if cell is None and el.find(".//pre") is None and len(re.sub(r"\s+", " ", el.text_content())) <= 200:
                        cell = el
            add(el.text)
        elif event == "end":
            if skip is not None:
                if el is not skip:
                    continue
                skip = None
            elif tag in BLOCKS:
                newline()
                if tag == "li" and signs:
                    signs.pop()
                if tag == "pre":
                    pre -= 1
                    out.extend([] if pre else ["```\n"])
            elif pre and CODE_LINE.search(el.get("class") or "") and not (el.tail or "").startswith("\n"):
                newline()
            elif pre and el.text and el.text.isdigit() and CODE_NUMBER.search(f"{el.get('class')} hidden={el.get('aria-hidden')}"):
                out.append(" ")
            cell = None if el is cell else cell
            if el is not root:
                add(el.tail)
        elif event in ("comment", "pi") and skip is None:
            add(el.tail)

    lines, code = [], False
    for line in "".join(out).replace("\xa0", " ").replace("\u200b", "").split("\n"):
        if line == "```":
            code = not code
        elif not code:
            deep, written_as = line.count(DEEPER), line.rstrip("\r")
            line = re.sub(r" +", " ", line.replace(DEEPER, "")).strip()
            # A dash can be all there is, as in laws for a part that was taken out, but not one that stands for an item.
            if re.fullmatch(r"-?|#+|[| ]+", line) and written_as != "-":
                continue
            if line.startswith("#") and lines:
                lines.append("")
            line = "  " * deep + line
        lines.append(line.rstrip())
    return re.sub(r"```\n\s*```\n?", "", "\n".join(lines)).strip()


def own_text(root):
    """How much of the text is not a link, a button or a menu."""
    from lxml import etree

    size, skip = 0, None
    for event, el in etree.iterwalk(root, events=("start", "end")):
        if event == "start":
            if skip is None and el is not root and (el.tag in NOT_TEXT or el.tag in ("a", "button", "select", "svg") or is_menu(el)):
                skip = el
            size += len((el.text or "").strip()) if skip is None else 0
        else:
            skip = None if el is skip else skip
            size += len((el.tail or "").strip()) if skip is None and el is not root else 0
    return size


def keep_contents(doc):
    """Takes what is marked as a menu but is what the page is there for, such as the index of a law or a row of dates, for a part like any other. So too
    what only visitors without JavaScript are shown, if the page does not say it otherwise. Tells how long such indexes are."""
    indexes = 0
    for menu in doc.xpath("//nav[not(ancestor::aside)]"):
        part = next((a for a in menu.iterancestors() if a.tag in MAIN_PARTS or a.get("role") == "main"), None)
        if part is None:
            continue
        whole = len(re.sub(r"\s+", " ", menu.text_content()))
        index = whole > max(1000, 3 * len(render(part)))
        if index or own_text(menu) >= max(200, whole / 3):
            menu.tag = "section"
            menu.attrib.pop("role", None)
            indexes += whole if index else 0
    for spare in doc.xpath("//body//noscript"):
        text = "" if any(a.tag == "header" or is_menu(a) for a in spare.iterancestors()) else render(spare)
        if len(text) >= (600 if re.search(r"(?i)javascript|\bjs\b", text) else 200):
            words = set(re.findall(r"\w{3,}", text))
            if len(words - set(re.findall(r"\w{3,}", render(spare.getparent())))) > 0.3 * len(words):
                spare.tag = "section"
                spare.set("data-spare", "")
    return indexes


def main_part(doc):
    """What the page marks as its main content, unless most of the text turns out to be elsewhere."""
    marked = doc.xpath("//main | //*[@role='main']") or (doc.xpath("//article") if len(doc.xpath("//article")) == 1 else [])
    return marked[0] if marked and own_text(marked[0]) >= 0.4 * own_text(doc) else doc


def above(root, text):
    """What stands above the main part and belongs to it: the headline with its date and summary, or a notice that the page is out of date."""
    known, parts = re.sub(r"\W+", "", text), []

    def look(el):
        if not isinstance(el.tag, str) or el.tag in NOT_TEXT or el.tag in ("aside", "dialog", "form", "button", "select") or is_menu(el):
            return
        if el.get("aria-hidden") == "true" or el.get("hidden") is not None or ASIDE.search(f"{el.get('id')} {el.get('class')} {el.get('role')} {el.get('aria-label')}"):
            return
        own = " ".join(f"{el.text or ''} {' '.join(part.tail or '' for part in el)}".split())
        whole = " ".join(el.text_content().split())
        sentence = len(whole.split()) >= 10 or len(re.findall("[\u3040-\u9fff\uac00-\ud7af]", whole)) >= 25
        headline = el.find("h1") is not None and el.find(".//nav") is None and len(whole) < 1500
        if headline or (sentence and len(own) > 0.5 * len(whole)):
            parts.append(render(el))
        else:
            for part in el:
                look(part)

    for at in [*root.iterancestors()][::-1][1:] + [root]:
        for before in [*at.itersiblings(preceding=True)][::-1]:
            look(before)
    return "\n".join(part for part in dict.fromkeys(parts) if re.sub(r"\W+", "", part) not in known)


def comments_below(doc, root):
    found = [el for el in doc.xpath("//*[@id='comments']") if el is not root and all(a is not root for a in el.iterancestors()) and all(a is not el for a in root.iterancestors())]
    text = render(found[0]) if found else ""
    return f"[comments]\n{text}" if len(text) > 200 else ""


def is_blank(el):
    """Whether an element is there but has nothing in it to read or look at."""
    return not any(part.strip() for part in el.itertext()) and not any(el.find(f".//{tag}") is not None for tag in ("img", "svg", "input", "iframe", "video", "canvas"))


def waits_for_scripts(root, text, base, besides):
    """Signs that part of the page only appears once its JavaScript has run."""
    said = re.sub(r"(?s)```.*?```", "", text)
    values = [
        el for el in root.iter("span", "b", "strong", "em", "td", "p", "output", "data")
        if not len(el) and not (el.text or "").strip() and (name := f"{el.get('class') or ''} {el.get('id') or ''}") and VALUE.search(name) and not NO_VALUE.search(name)
    ]
    signs = {
        "short": len(text) - besides < 2500,
        "spare": root.find(".//section[@data-spare]") is not None,
        # One cell alone is a coloured line.
        "table": any(not any(map(render, cells)) and (len(cells) != 1 or t.find(".//th") is not None) for t in root.iter("table") for cells in [[*t.iter("td")]]),
        "loading": len(re.findall(r"(?im)^\W*(?:loading|please wait)\b.{0,40}$", text)) >= 3,
        "skeleton": sum(bool(SKELETON.search(el.get("class") or "")) and not render(el) for el in root.iter("div", "span", "section", "li", "tr", "p")) >= 20,
        "hole": bool(root.xpath(".//template[starts-with(@id, 'B:')]")),
        "box": any(
            not len(el) and not (el.text or "").strip() and WAITING_BOX.search(el.get("id") or "") and not OTHER_BOX.search(el.get("id"))
            for el in root.iter("div", "section", "ul", "ol", "tbody")
        ),
        "nothing": bool(SAYS_NOTHING.search(said)),
        "notice": any(NEEDS_BROWSER.search(about := " ".join(el.text_content().split())) and not SIDE_ISSUE.search(about) for el in root.iter("noscript")),
        "carousel": any(CAROUSEL.search(el.get("class") or "") and is_blank(el) for el in root.iter("div", "ul", "ol")),
        "values": len(values) > 2,
        # Of a long thread only the first hundred messages are sent.
        "thread": urlsplit(base).hostname == "groups.google.com" and len(root.xpath(".//section[@data-doc-id]")) >= 100,
    }
    return [name for name, found in signs.items() if found]


def everything_in(doc):
    """All words in a page's HTML, menus, hidden parts and labels included, so that it can be told what only its scripts add."""
    parts = []
    for el in doc.iter():
        if isinstance(el.tag, str) and el.tag not in ("script", "style"):
            parts += [el.text, *(el.get(name) for name in ("alt", "title", "placeholder", "aria-label", "value", "label"))]
        parts.append(el.tail)
    return "\n".join(part.strip() for part in parts if part and part.strip())


def label_of(a):
    """What an icon or a picture is a link to."""
    inside = a.xpath(".//img/@alt | .//@aria-label | .//*[local-name() = 'svg']//*[local-name() = 'title']/text()")
    return next((" ".join(text.split())[:120] for text in (a.get("aria-label"), a.get("title"), " ".join(inside)) if text and text.strip()), "")


def web_page(html, base):
    """A page's text, links and pictures, and whether it looks unfinished without JavaScript."""
    import markup

    try:
        doc = markup.tree(html)
    except Exception:
        return {"text": "", "links": [], "images": [], "waiting": [], "comments": False, "known": "", "documents": []}
    place_late_parts(doc, html)
    name_videos(doc)
    thread = threads.hacker_news(doc, base, render)
    # What is not worth telling a long page from a short one by.
    besides = date_exactly(doc) + keep_contents(doc)
    root = main_part(doc)
    text = render(root)
    if len(text) < THIN:
        root, text = doc, render(doc)
    elif root is not doc:
        text = "\n\n".join(filter(None, [above(root, text), text, comments_below(doc, root)]))
    text = f"{text}\n\n{thread}" if thread else text
    waiting = waits_for_scripts(root, text, base, besides) if "<script" in html else []
    # Some apps carry their whole text for visitors without JavaScript.
    if len(text) < THIN and len(spare := render(doc, noscript=True)) > 1000:
        text, waiting = spare, []
    # Told rather than waited for, as few look for them.
    comments = any(COMMENTS.search(f"{el.get('id') or ''} {el.get('class') or ''} {el.tag}") and is_blank(el) for el in doc.iter() if isinstance(el.tag, str) and (el.tag in ("div", "section", "ul", "ol", "aside") or "-" in el.tag))
    known = everything_in(doc) if waiting else ""
    labels, documents = {a: label_of(a) for a in doc.iter("a")}, documents_in(doc, base)
    frames = list(frames_in(root, base, documents))
    for el in doc.xpath("//script|//style|//svg|//template|//iframe"):
        el.drop_tree()
    images = pictures(doc, base)
    page = {"text": text, "links": links_in(doc, base, labels), "images": images, "waiting": waiting, "comments": comments, "known": known, "documents": documents}
    if "aria-rowcount" in html and (tables := list(partial_tables(root))):
        page["partialTables"] = tables
    if frames:
        page["frames"] = frames
    if urlsplit(base).hostname == "github.com" and threads.FOLDED.search(text):
        # Rendered comments have their own anchors. Some timeline events have just a permalink.
        page["threadAnchors"] = set(doc.xpath("//@id"))
        page["threadAnchors"].update(link["url"].rsplit("#", 1)[-1] for link in page["links"] if "#event-" in link["url"])
    return page


def links_in(doc, base, labels):
    """Where a page leads to, each with its words or else its label."""
    links, named = {}, set()
    # Content before menus and footers, which would otherwise use up the whole list.
    for a in sorted(doc.iter("a"), key=in_menu):
        to = a.get("href") or ""
        if not to or re.match(r"#(?!/)", to):
            continue
        href, words = leads_to(base, to), tidy(a.text_content()).replace("\n", " ")[:120]
        # Often a picture comes first, and then a heading with the same address.
        if href.startswith(("http", "file:") if base.startswith("file:") else "http") and (href not in links or (words and href not in named)):
            links[href] = words or labels.get(a, "")
            named |= {href} if words else set()
    return [{"text": label, "url": href} for href, label in links.items()]


class Crew:
    """Processes that stay open and each do one job at a time. Jobs and answers are lines of JSON."""

    def __init__(self, command, size=8):
        self.command, self.places, self.free, self.started = command, BoundedSemaphore(size), LifoQueue(), False

    def do(self, job):
        """The answer to a job, or nothing if a process broke down over it."""
        self.started = True
        with self.places:
            try:
                worker = self.free.get_nowait()
            except Empty:
                worker = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8")
            watch = Timer(120, worker.kill)
            watch.start()
            try:
                worker.stdin.write(json.dumps(job) + "\n")
                worker.stdin.flush()
                answer = worker.stdout.readline()
            except BrokenPipeError:
                answer = ""
            watch.cancel()
            if answer:
                self.free.put(worker)
        return json.loads(answer) if answer else None

    def leave(self):
        while not self.free.empty():
            self.free.get().stdin.close()


EYES = Crew(["osascript", "-l", "JavaScript", os.path.join(HERE, "read-pictures.js")])


def seen_lines(file, languages="", own=0):
    """The lines of text in a picture, read by sight, each with its place. `own` is how many pixels high the picture was before it was enlarged."""
    import sight

    lines = EYES.do({"file": file, "languages": languages, "own": own}) or []
    from_right = sight.goes_from_right(lines)
    return lines if from_right is None else sight.numbers_in_order(lines, from_right)


def put_together(levels, size, usual=""):
    """The lines from all looks at a picture or page, given level by level, each as it was seen best. `usual` has the languages to expect there."""
    import looks
    import scales
    import sight

    ordered = iter(sight.rest_in_order([lines for level in levels for _, lines in level], usual.startswith("ar")))
    return scales.mend(looks.all_seen([[(place, next(ordered)) for place, _ in level] for level in levels], *size))


def with_numbers(file, lines):
    """The lines seen in a picture with the numbers in it that sight overlooks or mixes up."""
    import lone
    import scales
    import sight
    from PIL import Image

    if lone.has_many(lines):
        def look(sheet, languages):
            with tempfile.NamedTemporaryFile(suffix=".ppm") as file:
                sheet.save(file)
                file.flush()
                return EYES.do({"file": file.name, "languages": languages, "once": True}) or []

        with Image.open(file) as picture:
            lines = scales.mend(lone.with_lone(picture, lines, look))
    return sight.mend_numbers(lines)


def lines_in(views, as_it_is=False):
    """The lines seen in a picture, given in one or more ways to look at it, and if it takes that also in its parts. One that lies on its side or
    stands on its head is put upright first, unless it is wanted `as_it_is`."""
    import looks

    def look(job):
        frame, place, languages = job
        with tempfile.NamedTemporaryFile(suffix=".ppm") as file:
            looks.part_of(frame, place).save(file)
            file.flush()
            own = round((place[3] - place[1]) * frame.height)
            return place, [looks.in_whole(line, place) for line in with_numbers(file.name, seen_lines(file.name, languages, own))]

    width, height = views[0].size
    levels, places = [], dict.fromkeys(looks.first_parts(WHOLE, looks.slices_of(views[0]), height >= width, math.ceil(max(width, height) / 800)), "")
    with ThreadPoolExecutor(8) as pool:
        while places:
            levels.append([*pool.map(look, [(view, place, languages) for view in views for place, languages in places.items()])])
            turn = 0 if as_it_is or len(levels) > 1 else looks.usual_turn([line for _, lines in levels[0] for line in lines])
            if turn:
                return lines_in([view.rotate(-turn, expand=True) for view in views], as_it_is=True)
            places = {}
            for place, lines in looks.innermost(levels[-1]):
                size = looks.length_of(place, width, height)
                if size > 700:
                    places |= {piece: looks.languages_in(piece, lines) for piece in looks.closer(place, lines, width, height, size > 2400)}
    return put_together(levels, (width, height))


def picture_text(body):
    """The words in a picture, read by sight, and in a moving one those that come up later."""
    import arabic
    import looks
    import sight

    texts = []
    for views in looks.frames(body):
        lines = lines_in(views)
        texts += sight.in_rows(sight.only_in(lines, "\n".join(texts)) if texts else lines)
    return arabic.as_written("\n".join(texts))


def drawing_text(body):
    """The title and the words of an SVG drawing: those it has as text, those that only its shapes show, and those that come up when one points at it."""
    import looks
    import sight
    import svg

    drawing = svg.Drawing(body)
    own, shapes, more = " ".join(line[0] for line in drawing.lines), drawing.picture(), []
    for views in looks.frames(shapes) if shapes else ():
        more += sight.only_in(sight.trusted(lines_in(views, as_it_is=True), own), own)
    return drawing.title(), svg.words_of(drawing, more)


def as_pdf(body, kind=None):
    """A PDF as it is, and as one what is much like it."""
    if (kind or inner_kind(body)) not in LIKE_PDF:
        return body
    import pymupdf

    with pymupdf.open(stream=body, filetype=kind or inner_kind(body)) as doc:
        return doc.convert_to_pdf()


def inner_kind(body):
    """What kind of office file, e-book or saved mail this is, if any."""
    if not body.startswith(OFFICE) and body[60:68] != b"BOOKMOBI" and b"<FictionBook" not in body[:1000] and not re.match(rb"(?i)\s*(?:from |[\w-]+: )|\s*\{", body[:200]):
        return None
    import office

    return office.kind_of(body)


def words_inside(body, own):
    """What a picture in a file says. `own` has the words of the file itself."""
    import looks
    import sight

    if b"<svg" in body[:5000]:
        return drawing_text(body)[1].splitlines()
    lines = []
    for views in looks.frames(body):
        if min(views[0].size) > 11 and math.prod(views[0].size) > 1500:
            lines += sight.in_rows(sight.trusted(lines_in(views), own))
    return lines


def office_text(body, kind, wanted, base):
    """The text of an office file, an e-book or a saved mail. What its pictures say comes where they stand."""
    import arabic
    import office

    if kind in LIKE_PDF:
        return pdf_text(as_pdf(body, kind), wanted)
    file = office.opened(body, kind)
    count = len(file) if hasattr(file, "__len__") else 0
    if wanted and count:
        from pdf import page_numbers

        parts = [*file.parts(page_numbers(wanted, count))]
    else:
        parts = [*file.parts()]
    # Each part has pages and texts, and most only one of them.
    parts = [(label, found if isinstance(found, list) else [found]) for label, found in parts]
    pages = [page for _, found in parts for page in found if not isinstance(page, str)]
    marks = [mark for page in pages for mark in page.iter("x-picture")]
    own, names = "\n".join(map(render, pages)), [*dict.fromkeys(mark.get("name") for mark in marks)]
    old = [name for name in names[:MOST_LOOKS] if office.OLD_DRAWING.search(name)]
    drawn = office.old_drawings({name: file.raw(name) for name in old}) if old else {}

    def look(name):
        try:
            return words_inside(drawn.get(name) or file.raw(name), own)
        except Exception:
            return []

    with ThreadPoolExecutor(8) as pool:
        said = dict(zip(names, pool.map(look, names[:MOST_LOOKS])))
    seen = sum(map(bool, said.values()))
    for mark in marks:
        before = mark.getprevious()
        if lines := said.pop(mark.get("name"), None):
            for line in [*([] if before is not None and before.get("seen") else ["[in pictures]"]), *arabic.as_written("\n".join(lines)).splitlines()]:
                mark.addprevious(office.made("p", line, seen="yes"))
        # What comes after it stays.
        mark.drop_tree()
    locked, damaged = getattr(file, "locked", False), getattr(file, "damaged", False)
    if (locked or damaged) and not own.strip():
        raise RuntimeError("it is locked with a password" if locked else "it is damaged, or not all of it came")
    texts = []
    for label, found in parts:
        text = "\n\n".join(filter(None, (page.strip() if isinstance(page, str) else render(page) for page in found)))
        if text or (label and re.match("slide|sheet", label)):
            texts.append(f"[{label}]\n{text}" if label else text)
    links = {}
    for page in pages:
        for link in links_in(page, base, {}):
            links.setdefault(link["url"], link)
    labels = {mark.get("name"): " ".join((mark.get("about") or "").split())[:200] for mark in marks}
    pictures = [{"text": labels.get(name) or name.rpartition("/")[2], "url": f"{base}#{name}"} for name, _ in file.files()]
    missing = [f"parts of it are {state} and missing here" for state, true in (("damaged", damaged), ("locked", locked)) if true]
    if getattr(file, "preview_missing", False):
        missing.append("macOS preview unavailable; pictures, links or formatting may be missing")
    if any(name not in drawn for name in old):
        missing.append("some embedded drawings could not be previewed")
    note = "; ".join((["all of it, as this kind of file has no numbered pages"] if wanted and not count else []) + missing) or None
    return {"title": file.title, "text": "\n\n".join(texts), "note": note, "format": kind, "count": count, "picturesRead": seen, "unseenPictures": max(0, len(names) - MOST_LOOKS),
            "linkCount": len(links), "links": [*links.values()], "imageCount": len(pictures), "images": pictures}


class PDF:
    """An open PDF. The work on many pages is shared among several processes."""

    def __init__(self, body, folder):
        import pdf

        self.doc, self.folder, self.tools, self.words = pdf.open_pdf(body), folder, pdf, Counter()
        # By page: what was seen in each look at it, how far it was turned for that, and the languages to expect there.
        self.looks, self.turns, self.languages = {}, {}, {}
        # Pages that were only looked at for their letters so far.
        self.glanced = set()
        with open(f"{folder}/a.pdf", "wb") as f:
            f.write(body)
        self.crew, self.alone, self.known = Crew([sys.executable, "-EsB", os.path.join(HERE, "pdf.py"), f"{folder}/a.pdf"]), Lock(), ""

    def do(self, work, number, **job):
        """The answer to a job for one page, or nothing if that broke down."""
        if number in self.turns:
            job["turn"] = self.turns[number]
        if self.crew.started:
            return self.crew.do({"work": work, "number": number, **job})
        with self.alone:
            try:
                return self.tools.do(self.doc, work, number, **job)
            except Exception:
                return None

    def plain(self, number):
        """What a page has at least if it cannot be read as it should."""
        return {"text": self.doc[number - 1].get_text(flags=self.tools.AS_DRAWN), "places": [], "pictures": [], "links": [], "words": [], "mended": False}

    def share(self, work, jobs, few):
        """The answers to a job for each page, given by its number. Starting processes takes longer than a `few` jobs."""
        self.crew.started |= len(jobs) > few
        with ThreadPoolExecutor(8) as pool:
            return dict(zip(jobs, pool.map(lambda job: self.do(work, job[0], **job[1]), jobs.items())))

    def remember(self, known):
        """Leaves what the file has taught where all processes find it."""
        self.known = f"{self.folder}/known-{len(os.listdir(self.folder))}.json"
        with open(self.known, "w") as f:
            json.dump(known, f, default=sorted)

    def read(self, numbers, looks=None):
        """Pages with their text. What was seen on them, if anything, mends it."""
        jobs = {number: {"known": self.known, **({"looks": looks[number]} if looks else {})} for number in numbers}
        return {number: page or self.plain(number) for number, page in self.share("read", jobs, 20).items()}

    def look_at(self, parts, closely=True):
        """The lines seen in parts of pages, with their edges as shares of the page. Each part is given as page number, place, how many pixels long the
        whole page is to be, and if that is known the languages to expect and the lines already seen there. What stands in numbers is only made sure of
        if it is to be done `closely`."""
        import looks
        import sight

        def look(n):
            (number, place, longest, *known), file = parts[n], f"{self.folder}/look-{n}.ppm"
            drawn = self.do("draw", number, longest=longest, place=place, file=file)
            if not drawn:
                return known[1] if len(known) > 1 else []
            if len(known) > 1:
                lines = [looks.in_whole(line, looks.outside(place)) for line in known[1]]
            else:
                lines = seen_lines(file, known[0] if known else self.languages.get(number, ""), drawn["own"])
            lines = with_numbers(file, lines) if closely else sight.mend_numbers(lines)
            os.remove(file)
            return [looks.in_whole(line, place) for line in lines]

        self.crew.started |= len(parts) > 3
        # A few pages can be drawn while others are being looked at.
        with ThreadPoolExecutor(12) as pool:
            return [*pool.map(look, range(len(parts)))]

    def look(self, places, closely=True):
        """The lines seen on pages, given with the part of each to look at. Where letters are too small for that, more looks follow if it is to be done
        `closely`."""
        import looks

        def begin(numbers):
            """Looks at pages for the first time, and gives those that have much text of their own."""
            jobs = {number: looks.turned(places[number], self.turns.get(number, 0)) for number in numbers}
            with ThreadPoolExecutor(8) as pool:
                cut = [*pool.map(lambda number: self.do("cut", number, place=jobs[number]) or [[1, 1], [jobs[number]], True], numbers)]
            self.looks |= {number: (size, []) for number, (size, *_) in zip(numbers, cut)}
            go_on([(number, tuple(place), self.languages.get(number, "")) for number, (_, found, _) in zip(numbers, cut) for place in found])
            return {number for number, (*_, much) in zip(numbers, cut) if much}

        def go_on(parts):
            """Looks at parts of pages, on each page one level deeper than before."""
            for number in dict.fromkeys(number for number, *_ in parts):
                self.looks[number][1].append([])
            seen = self.look_at([(number, place, looks.page_length(place, *self.looks[number][0]), languages) for number, place, languages in parts], closely)
            for (number, place, _), lines in zip(parts, seen):
                self.looks[number][1][-1].append((place, lines))

        new = [number for number in places if number not in self.looks]
        self.crew.started |= len(new) > 3
        settled = begin(new)
        # A scan can lie on its side. A page with text of its own stands as that does, but not the pictures on it.
        turns = {number: looks.usual_turn([line for _, lines in self.looks[number][1][0] for line in lines]) for number in new if number not in settled or places[number] != WHOLE}
        self.turns |= {number: turn for number, turn in turns.items() if turn}
        begin([number for number in new if number in self.turns])
        if closely:
            glanced = [number for number in places if number in self.glanced]
            parts = [(number, place, looks.page_length(place, *self.looks[number][0]), "", lines) for number in glanced for place, lines in self.looks[number][1][0]]
            for number in glanced:
                self.looks[number][1][0] = []
            for (number, place, *_), lines in zip(parts, self.look_at(parts)):
                self.looks[number][1][0].append((place, lines))
            self.glanced -= {*glanced}
        else:
            self.glanced |= {*new}
        while closely:
            parts = []
            for number in places:
                size, levels = self.looks[number]
                for place, lines in looks.innermost(levels[-1]):
                    if looks.page_length(place, *size) < 9600:
                        parts += [(number, piece, looks.languages_in(piece, lines, self.languages.get(number, ""))) for piece in looks.closer(place, lines, *size)]
            if not parts:
                break
            go_on(parts)
        return {number: put_together(levels, size, self.languages.get(number, "")) for number in places for size, levels in [self.looks[number]]}

    def telling(self, counts, most):
        """Pages that show each drawing several times where the file has it so often. `counts` has how often each page uses which. Leaving out those
        that add little costs rare letters."""
        needed, chosen = Counter(), []
        for count in counts.values():
            needed.update(count)
        needed = Counter({key: min(6, times) for key, times in needed.items()})
        while len(chosen) < min(most, len(counts)):
            gain = {number: sum(min(times, needed[key]) for key, times in count.items()) for number, count in counts.items() if number not in chosen}
            best = max(gain, key=gain.get)
            if gain[best] == 0:
                break
            chosen.append(best)
            needed -= counts[best]
        return chosen

    def learn(self, surveys):
        """Finds out what the drawings in the file's fonts stand for where it names them wrongly or not at all, and gives the pages for which that makes
        a difference. Some files give no sign of that, so a few pages with Arabic are always looked at, and as many as it takes if the file has more
        than a few such letters."""
        import looks

        usual = looks.expected(sum(page["arabic"] for page in surveys.values()) / max(1, sum(page["letters"] for page in surveys.values())), "")
        self.languages = {number: looks.expected(page["share"], usual) for number, page in surveys.items()}
        drawn = {}
        for page in surveys.values():
            for key, (times, name, width, gap) in page["drawings"].items():
                longest, widest, gaps = drawn.get(key, ("", 0, []))
                drawn[key] = max(name, longest, key=len), max(width, widest), gaps + [gap] * min(times, 20)
        counts = {number: Counter({key: times for key, (times, *_) in page["drawings"].items()}) for number, page in surveys.items()}
        odd = {number: Counter({key: n for key, n in count.items() if self.tools.drawings.is_odd(key, drawn[key][0])}) for number, count in counts.items()}
        sample = {
            *self.telling({number: count for number, count in counts.items() if surveys[number]["arabic"] > 100}, 3),
            *self.telling({number: count for number, count in odd.items() if surveys[number]["misnamed"]}, MOST_LOOKS),
        }
        if not sample:
            return []
        many = sum(count.total() for count in odd.values()) > 0.01 * sum(page["letters"] for page in surveys.values())
        known = None if many else self.tools.learn(self.doc, self.look(dict.fromkeys(sorted(sample), WHOLE), closely=False), drawn)
        if many or known["misnamed"]:
            known = self.tools.learn(self.doc, self.look(dict.fromkeys(self.telling(counts, MOST_LOOKS), WHOLE), closely=False), drawn)
        self.remember(known)
        return [number for number, page in surveys.items() if known["misnamed"] or page["arabic"] or page["drawings"].keys() & known["letters"].keys()]

    def read_all(self, numbers):
        """Each page with its text, as far as that goes without looking at it. Most Arabic files have something to teach before they can be read, and
        most others do not."""
        if self.tools.has_arabic(self.doc, numbers):
            self.learn({number: page for number, page in self.share("survey", dict.fromkeys(numbers, {}), 20).items() if page})
            return self.read(numbers)
        pages = self.read(numbers)
        return pages | self.read(self.learn({number: page["survey"] for number, page in pages.items() if "survey" in page}))

    def read_by_sight(self, numbers):
        import sight

        if not numbers:
            return {}
        first = self.look(dict.fromkeys(numbers, WHOLE))
        pages = self.read(numbers, {number: [lines] for number, lines in first.items()})
        # Sight can miss a letter as well, so what counts for a word is how it is seen in the whole file.
        self.words.update((word, same) for page in pages.values() for word, same in page["words"])
        self.remember(self.tools.lessons(self.known) | {"sure": [word for word, same in self.words if same and self.words[word, True] > 0.25 * self.words[word, False]]})
        # Some lines are only seen close up, and then a slightly different picture can still make the difference.
        missed = [(number, place) for number, page in pages.items() for place in page["places"]]
        closer = {number: [first[number], [], []] for number in numbers}
        for n, (more, longest) in enumerate(((0, 3400), (0.02, 2800)), 1):
            parts = [(number, (left - more, top, right + more, bottom), longest) for number, (left, top, right, bottom) in missed]
            for (number, *_), lines in zip(parts, self.look_at(parts)):
                closer[number][n] += lines
        again = [number for number, page in pages.items() if page["mended"]]
        return pages | self.read(again, {number: sight.rest_in_order(closer[number], self.languages.get(number, "").startswith("ar")) for number in again})

    def read_pictures(self, places, pages):
        """Pages whose text is fine, with the words that only stand in their pictures. `places` has where to look on which page."""
        import looks

        def around(boxes):
            """The part of a page that has them all in it."""
            left, top, right, bottom = zip(*boxes)
            return max(0, min(left) - 0.01), max(0, min(top) - 0.01), min(1, max(right) + 0.01), min(1, max(bottom) + 0.01)

        seen = self.look({number: around(boxes) for number, boxes in places.items()})
        jobs = {
            number: {"text": pages[number]["text"], "places": [looks.turned(box, self.turns.get(number, 0)) for box in boxes], "seen": seen[number]}
            for number, boxes in places.items()
        }
        return {number: {**pages[number], "text": text or pages[number]["text"]} for number, text in self.share("add", jobs, 10).items()}


def pdf_text(body, wanted):
    """A PDF's text, page by page. Pages whose text may lack words or have them wrong are also read by sight."""
    with ONE_PDF_AT_A_TIME, tempfile.TemporaryDirectory() as folder:
        pdf = PDF(body, folder)
        count, links = len(pdf.doc), {}
        pages = pdf.read_all(pdf.tools.page_numbers(wanted, count))
        for page in pages.values():
            links |= {url: label for url, label in page["links"] if url not in links}
        doubtful, shown, places = [number for number, page in pages.items() if page["places"]], set(), {}
        for number, page in pages.items():
            new = [box for key, *box in page["pictures"] if key not in shown]
            shown.update(key for key, *_ in page["pictures"])
            if new and not page["places"]:
                places[number] = new
        looks = [*doubtful, *places][:MOST_LOOKS]
        seen = pdf.read_by_sight([number for number in looks if number not in places])
        seen |= pdf.read_pictures({number: places[number] for number in looks if number in places}, pages)
        pdf.crew.leave()
        pdf.doc.close()
    by_sight = sorted(number for number, page in seen.items() if page["text"] != pages[number]["text"])
    pages |= seen
    text = "\n\n".join(f"[page {number}]\n{page['text']}" if count > 1 else page["text"] for number, page in pages.items())
    return {"text": text.strip(), "pages": count, "bySight": by_sight, "unseen": sorted({*doubtful, *places} - set(seen)),
            "linkCount": len(links), "links": [{"text": label, "url": url} for url, label in links.items()]}


def save_pages(req):
    """A PDF's pages as pictures, in order, and how many were left out. A few picked ones are made large enough to zoom in on."""
    import pdf

    doc = pdf.open_pdf(as_pdf(contents_of(req)))
    numbers = pdf.page_numbers(req.get("pages"), len(doc))
    longest = 4000 if req.get("pages") and len(numbers) <= 4 else 2000
    rows = []
    for number in numbers[:MOST_PAGES]:
        picture = pdf.picture_of(doc[number - 1], longest)
        path = free_path(req["folder"], f"page-{number:02}", "jpg")
        picture.save(path, jpg_quality=85)
        rows.append({"text": f"page {number}", "url": f"{req['url']}#page={number}", "path": path, "number": number, "width": picture.width, "height": picture.height})
    return [*rows, {"overview": overview(rows, req["folder"]), "left": len(numbers[MOST_PAGES:])}]


def video_frames(v):
    """YouTube's own preview sheets: small frames from the whole video, in order. The sharpest set that stays under 30 sheets."""
    sets = [f for f in v.get("formats") or [] if f.get("format_note") == "storyboard" and f.get("fragments")]
    chosen = next((f for f in sets if len(f["fragments"]) <= 30), sets[-1] if sets else {"fragments": []})
    sheets, at = [], 0
    for sheet in chosen["fragments"]:
        start, at = at, at + (sheet.get("duration") or 0)
        times = " to ".join(f"{int(t) // 3600}:{int(t) // 60 % 60:02}:{int(t) % 60:02}" for t in (start, at))
        sheets.append({"text": f"frames from {times}", "url": sheet["url"]})
    return sheets[:60]


def youtube(url):
    import yt_dlp

    class Quiet:
        debug = info = warning = error = staticmethod(lambda _: None)

    light = {"youtube": {"skip": ["hls", "dash", "translated_subs"], "player_skip": ["configs", "js"], "player_client": ["android_vr"]}}
    # The light request skips everything needed only for downloading, but some videos refuse it.
    for args in (light, {}):
        try:
            with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, "logger": Quiet(), "extractor_args": args}) as y:
                v = y.extract_info(url, download=False, process=False)
        except Exception:
            if not args:
                raise
            continue
        if v.get("subtitles") or v.get("automatic_captions"):
            break
    subs, auto = v.get("subtitles") or {}, v.get("automatic_captions") or {}
    spoken = next((k for k in auto if k.endswith("-orig")), None)
    track = next((subs[k] for k in subs if k.startswith("en")), None) or auto.get(spoken) or auto.get("en") or next(iter(subs.values()), None)
    said = ""
    if track:
        r = request(next(t["url"] for t in track if t["ext"] == "json3"))
        events = r.json().get("events", []) if r.status_code == 200 else []
        said = tidy(re.sub(r"\s*\n\s*", " ", " ".join("".join(s.get("utf8", "") for s in e.get("segs", [])) for e in events)))
    day = v.get("upload_date") or ""
    facts = [v.get("channel"), f"{day[:4]}-{day[4:6]}-{day[6:]}" if day else None, v.get("duration_string"),
             f"{v['view_count']:,} views" if v.get("view_count") else None]
    text = " | ".join(x for x in facts if x) + "\n\n" + (v.get("description") or "").strip()
    text += "\n\n## Transcript\n" + (said or "(none available)")
    images = [{"text": "thumbnail", "url": f"https://i.ytimg.com/vi/{v['id']}/hqdefault.jpg"}, *video_frames(v)]
    return {"title": v.get("title"), "text": text, "images": images, "imageCount": len(images), "verdict": "ok", "status": 200, "final": url}


def shown_by_others(url):
    """What Reddit and X let other sites show of theirs, for when they turn away everybody who is not signed in: a post, or a subreddit's latest ones."""
    at = urlsplit(url)
    if at.hostname.endswith("reddit.com"):
        r = request("https://embed.reddit.com" + at.path)
        # Its scripts would write these numbers and times.
        html = re.sub(r'<faceplate-(?:number|timeago)\b[^>]*? (?:number|ts)="([\dT:-]+)[^>]*>', lambda m: m[0] + m[1].replace("T", " "), r.text)
        title = None
    else:
        r = request("https://publish.x.com/oembed?omit_script=1&url=" + quote(url, safe=""))
        said = r.json() if r.status_code == 200 else {}
        html, title = said.get("html") or "", f"{said.get('author_name')} on X"
    page = web_page(html, url)
    if r.status_code != 200 or re.search(r"(?m)^(# Page not found|Not supported community)$", page["text"]):
        raise RuntimeError("it does not let others show this")
    text = re.sub(r"^Skip to main content\n", "", page["text"])
    heading = re.search(r"(?m)^# (.+)", text)
    return {"status": 200, "final": url, "type": "text/html", "bytes": len(r.content), "title": title or (heading[1] if heading else at.path.strip("/")), "verdict": "ok",
            "text": text, "links": page["links"], "images": page["images"], "linkCount": len(page["links"]), "imageCount": len(page["images"]),
            "cut": bool(re.search(r"…(?: pic\.twitter\.com/\w+)?\n— ", text))}


def judge(url, status, final, html, text):
    head = html[:300_000].lower()
    if status in (401, 403, 429, 503) or (len(text) < 1500 and any(w in head for w in WALLS)):
        return "blocked"
    if status in (404, 410):
        return "missing"
    if status >= 400:
        return "error"
    moved_to_login = LOGIN_PATH.search(urlsplit(final).path) and not LOGIN_PATH.search(urlsplit(url).path)
    if moved_to_login or (len(text) < THIN and 'type="password"' in head):
        return "login"
    if "<script" in head and (
        (len(text) < THIN and (len(html) > 3000 or len(text) < 100 or NEEDS_BROWSER.search(head)))
        or (len(text) < 1500 and NEEDS_BROWSER.search(text))
    ):
        return "js"
    return "ok"


def feed_in(source, base):
    """What a feed or a site's list of its pages says, or None if this is neither or cannot be read as one."""
    if "<" not in source[:200]:
        return None
    import feeds

    try:
        return feeds.read(source, base, render)
    except Exception:
        return None


def read(url, req):
    started, tor = time.time(), req.get("tor")
    out = {"url": url}
    try:
        if YOUTUBE.match(url) and not tor and not req.get("raw"):
            try:
                return {**out, **youtube(url), "ms": round((time.time() - started) * 1000)}
            except Exception:
                pass
        if req.get("shown"):
            return {**out, **shown_by_others(url), "ms": round((time.time() - started) * 1000)}
        keep = bool(req.get("raw"))
        if fetched := (req.get("bodies") or {}).get(url):
            r = request_fetched(fetched)
        elif url.startswith("file:"):
            r = request_file(url)
        else:
            # A site on this Mac may only be building the page, and nothing else could read that sooner.
            r = request_tor(url, tor, keep=keep) if tor else request(url, timeout=60 if url in req.get("local", ()) else 12, keep=keep, page=True, longest=req.get("longest", LONGEST))
        kind = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
        out.update(status=r.status_code, final=r.url, type=kind, bytes=len(r.content), title=name_of(r), verdict="ok")
        is_pdf = kind == "application/pdf" or r.content[:5] == b"%PDF-"
        inner = None if is_pdf else inner_kind(r.content)
        # Some sites call a table that is a page or just text a spreadsheet.
        textual = not is_pdf and not inner and (kind.startswith("text/") or re.search(r"json|xml|javascript", kind) or not kind or is_text(r.content) and not kind.startswith("image/"))
        sent = letters.read(r.content, r.headers.get("content-type") or "") if textual else ""
        if req.get("raw"):
            if "html" in kind and not url.startswith("file:"):
                out["verdict"] = judge(url, r.status_code, r.url, sent, sent)
            if req.get("save") and out["verdict"] == "ok" and r.status_code < 400:
                with open(req["save"], "wb") as f:
                    f.write(r.content)
            elif textual:
                out["text"] = sent
            else:
                out.update(verdict="binary", text="")
        elif is_pdf:
            try:
                out.update(pdf_text(r.content, req.get("pages")))
            except Exception as e:
                out.update(verdict="unreadable", error=str(e)[:200])
        elif inner:
            try:
                page = office_text(r.content, inner, req.get("pages"), r.url)
                page["title"] = page.get("title") or out["title"]
                out.update(page if req.get("links") or req.get("images") else {key: said for key, said in page.items() if key not in ("links", "images")})
            except Exception as e:
                # What we know to go wrong has words for it.
                out.update(verdict="unreadable", error=str(e)[:200] if isinstance(e, RuntimeError) else f"it is damaged, or not all of it came ({type(e).__name__})")
        elif kind.startswith("image/"):
            try:
                title, text = drawing_text(r.content) if "svg" in kind else (None, picture_text(r.content))
                out.update(title=title or out["title"], text=tidy(text), images=[{"text": "this picture", "url": r.url}], imageCount=1)
            except Exception as e:
                out.update(verdict="unreadable", error=str(e)[:200])
        elif "json" in kind:
            out["text"] = json.dumps(r.json(), indent=1, ensure_ascii=False)
        elif textual and url.startswith("file:") and kind == "text/plain" and unquote(urlsplit(url).path).lower().endswith(SOURCE_FILES):
            out["text"] = sent
        elif textual and (page := feed_in(sent, r.url)):
            out.update(page if req.get("links") else {key: said for key, said in page.items() if key not in ("links", "images")})
        elif textual and "html" not in kind and "<html" not in sent[:2000].lower():
            out["text"] = sent
        elif textual:
            html = sent
            title = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
            page = web_page(html, r.url)
            charts = bool(CHART.search(html)) or len(re.findall(r"<text[\s>]", html)) > 1
            out.update(text=page["text"], waiting=page["waiting"], linkCount=len(page["links"]), imageCount=len(page["images"]), charts=charts, comments=page["comments"], known=page["known"],
                       documents=page["documents"], paid=bool(PAID.search(html)), title=None)
            if title:
                out["title"] = tidy(entities.unescape(title.group(1))).replace("\n", " ")
            if req.get("links"):
                out.update(links=page["links"], images=page["images"])
            out["verdict"] = judge(url, r.status_code, r.url, html, out["text"])
            if page.get("frames"):
                out["frames"] = page["frames"]
            if page.get("partialTables"):
                out["partialTables"] = page["partialTables"]
            if "threadAnchors" in page and out["verdict"] == "ok":
                try:
                    ask = (lambda address: request_tor(address, tor)) if tor else request
                    out.update(threads.unfolded(r.url, html, page, ask))
                except Exception:
                    # Only a browser can open it then.
                    out["waiting"] = [*out["waiting"], "folded"]
            if url.startswith("file:") and out["verdict"] != "js":
                out["verdict"] = "ok"
        else:
            out.update(verdict="binary", text="")
        if out["verdict"] == "ok" and r.status_code >= 400:
            out["verdict"] = judge(url, r.status_code, r.url, "", "")
    except NotText:
        out.update(verdict="binary", text="")
    except Exception as e:
        out.update(verdict="unreachable", error=in_words(e)[:200])
    out["ms"] = round((time.time() - started) * 1000)
    return out


def read_copy(url, req):
    """A page as the Internet Archive has it: its newest copy that was not an error. If the page is only `gone`, just where that is and from when."""
    asked = {"url": url, "limit": -1, "fastLatest": "true", "filter": "statuscode:200", "fl": "timestamp,original"}
    try:
        stamp, original = request(f"https://{ARCHIVE}/cdx/search/cdx?{urlencode(asked)}", timeout=6).text.split()
        found = {"url": url, "copy": f"https://{ARCHIVE}/web/{stamp}/{original}", "copied": f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}"}
    except Exception:
        return {"url": url}
    if url in req["gone"]:
        return found
    copy = read(found["copy"], {**req, "longest": LONGEST_COPY})
    if came := re.search(r"timed out after \d+ milliseconds with (\d+) out of (\d+) bytes", copy.get("error") or ""):
        got, size = int(came[1]), int(came[2])
        found["slow"] = f"{size / 1e6:.0f} MB, which takes about {math.ceil(size / max(got, 1) * LONGEST_COPY / 60)} minutes" if got and size else "it comes slowly"
    return {**copy, **found}


def unmarked(text):
    """Markdown as plain text. Only its marks go: the signs in max_tokens, C# and **kwargs have to stay."""
    for mark, plain in (
        (r"(?m)^\s*```\w*\s*$|`+", ""),
        (r"!?\[([^\]]*)\]\([^)\s]*(?:\s+\"[^\"]*\")?\)", r"\1"),
        (r"(?:(?m:^)|(?<=\s))#{2,6}(?:\s+|$)|(?m:^)\s*[*+>-]\s+", ""),
        (r"(?<!\\)\*\*([^*\n]+)(?<!\\)\*\*", r"\1"),
        (r"(?<![\w*\\])\*([^*\s][^*\n]*)(?<!\\)\*(?![\w*])", r"\1"),
        (r"(?<!\w)_([^_\s]+(?:[_ ][^_\s]+)*)_(?!\w)", r"\1"),
        (r"(?m)^[\s|:-]*-{3}[\s|:-]*$", ""),
        (r"(?m)^\s*\||\|\s*$", ""),
        (r"\s*\|\s*", " | "),
        (r"\\([!-/:-@\[-`{-~])", r"\1"),
    ):
        text = re.sub(mark, plain, text)
    return text


def ask_for_agents(address, tool, **about):
    """What one of the free searches made for agents answers. They need no key, but only take so many questions an hour."""
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": about}}
    r = request(address, method="POST", data=json.dumps(call), timeout=15,
                headers={"content-type": "application/json", "accept": "application/json, text/event-stream"})
    if r.status_code != 200:
        raise RuntimeError("rate limited" if r.status_code == 429 else f"HTTP {r.status_code}")
    lines = [x[5:] for x in r.text.splitlines() if x.startswith("data:")]
    return json.loads(lines[-1] if lines else r.text).get("result") or {}


def in_the_last(req):
    span = {"d": "day", "w": "week", "m": "month", "y": "year"}.get(req.get("since"))
    return f"in the last {span}" if span else ""


def search_parallel(q, req):
    """https://docs.parallel.ai/integrations/mcp/quickstart"""
    words = f"site:{req['site']} {q}" if req.get("site") else q
    result = ask_for_agents("https://mcp.parallel.ai/mcp", "web_search", objective=q + (f". Only pages published {in_the_last(req)}." if req.get("since") else ""), search_queries=[words])
    rows = (result.get("structuredContent") or {}).get("results")
    if result.get("isError") or rows is None:
        raise RuntimeError("no usable answer")
    return [{"title": " ".join((x.get("title") or x["url"]).split()), "url": x["url"], "date": x.get("publish_date"),
             "snippet": unmarked("\n".join(x.get("excerpts") or []))} for x in rows]


def search_exa(q, req):
    """https://docs.exa.ai/reference/exa-mcp"""
    site = req.get("site") or ""
    result = ask_for_agents("https://mcp.exa.ai/mcp", "web_search_exa", query=f"{q} {site}".strip() + (f". Only pages published {in_the_last(req)}." if req.get("since") else ""), numResults=10)
    if result.get("isError"):
        raise RuntimeError("rate limited" if "limit" in json.dumps(result) else "no usable answer")
    rows = []
    for hit in re.split(r"(?m)^---\n+(?=Title: )", "\n".join(part.get("text") or "" for part in result.get("content") or [])):
        said = re.match(r"Title: (.*)\nURL: (\S+)\nPublished: (\S*)\n(?:Author: .*\n)?(?:\w+:\n)?", hit)
        if said:
            rows.append({"title": said[1].strip() or said[2], "url": said[2], "date": said[3][:10] if said[3][:1].isdigit() else None, "snippet": unmarked(hit[said.end():])})
    return rows


def search_duckduckgo(q, req):
    from selectolax.lexbor import LexborHTMLParser

    query, rows = {"q": f"{q} site:{req['site']}" if req.get("site") else q}, []
    if req.get("since"):
        query["df"] = req["since"]
    # Its first page has 10 hits and each further one 15, of which other engines have found about half. Only some of its answers have dates, but those that
    # have show that it keeps to the time asked for.
    for number in range(1 + max(0, req.get("count", 10) - 6) // 10):
        r = request("https://html.duckduckgo.com/html/?" + urlencode(query), timeout=12)
        page = LexborHTMLParser(r.text)
        hits = page.css("div.result:not(.result--ad)")
        # Asked too often it sends an empty page, which is not the same as having found nothing.
        if r.status_code != 200 or "anomaly-modal" in r.text or (not hits and not number and not re.search("no-results|No results", r.text)):
            if rows:
                break
            raise RuntimeError("rate limited")
        for hit in hits:
            a, about, day = hit.css_first("a.result__a"), hit.css_first(".result__snippet"), DAY.search(hit.css_first(".result__extras").text() if hit.css_first(".result__extras") else "")
            target = parse_qs(urlsplit(a.attributes.get("href") or "").query).get("uddg") if a else None
            if target:
                rows.append({"title": a.text(strip=True), "url": target[0], "date": day[1] if day else in_the_last(req) or None,
                             "snippet": about.text(strip=False) if about else ""})
        forward = [form for form in page.css(".nav-link form") if form.css_first("input[type=submit][value=Next]")]
        if not forward:
            break
        query = {field.attributes.get("name"): field.attributes.get("value") or "" for field in forward[0].css("input[type=hidden]")}
    return rows


def search_ahmia(q, req):
    """Ahmia is the onion index that removes abuse material, which is why it is the only one used here."""
    from selectolax.lexbor import LexborHTMLParser

    home = LexborHTMLParser(request_tor("https://ahmia.fi/", req["tor"]).text)
    hidden = [(i.attributes.get("name"), i.attributes.get("value")) for i in home.css("form input[type=hidden]")]
    page = request_tor("https://ahmia.fi/search/?" + urlencode([("q", q), *hidden]), req["tor"]).text
    rows, seen = [], set()
    for hit in LexborHTMLParser(page).css("li.result"):
        a, about, when = hit.css_first("h4 a"), hit.css_first("p"), hit.css_first(".lastSeen")
        target = parse_qs(urlsplit(a.attributes.get("href") or "").query).get("redirect_url") if a else None
        if not target:
            continue
        title, snippet = (re.sub(r"\s+", " ", n.text()).strip() if n else "" for n in (a, about))
        snippet = "" if snippet == "No description provided" else snippet
        key = (title.lower(), snippet[:80].lower())
        if key not in seen:
            seen.add(key)
            day = re.match(r"\w+\.? \d+, \d{4}", when.attributes.get("data-timestamp") or "") if when else None
            rows.append({"title": title, "url": target[0], "date": f"seen {day.group(0)}" if day else None, "snippet": snippet})
    return rows


def search_pictures(req):
    """Bing's picture index, on its own default settings."""
    from selectolax.lexbor import LexborHTMLParser

    query = f"{req['query']} site:{req['site']}" if req.get("site") else req["query"]
    r = request("https://www.bing.com/images/search?" + urlencode({"q": query, "first": 1}), timeout=12)
    if r.status_code != 200:
        raise RuntimeError(f"Picture search failed: HTTP {r.status_code}")
    rows = []
    for hit in LexborHTMLParser(r.text).css(".imgpt"):
        about, size = hit.css_first("a.iusc"), re.search(r"(\d{2,5})\s*[x\u00d7]\s*(\d{2,5})", hit.text())
        info = json.loads(about.attributes.get("m") or "{}") if about else {}
        if info.get("murl"):
            rows.append({"title": tidy(info.get("t") or ""), "url": info["murl"], "page": info.get("purl"), "copy": info.get("turl"),
                         **({"width": int(size[1]), "height": int(size[2])} if size else {})})
    return rows[: req.get("count", 10)]


def free_path(folder, name, kind):
    """01.jpg, or 01-2.jpg and so on, so that nothing already in the folder is overwritten."""
    names = (f"{name:0>2}{again}.{kind}" for again in ["", *(f"-{n}" for n in range(2, 1000))])
    return next(path for name in names if not os.path.exists(path := os.path.join(folder, name)))


def save_picture(number, picture, req):
    """Saves one picture in the largest version that loads soon."""
    error = None
    for url in [*versions(picture["url"]), picture.get("copy")]:
        try:
            # Only a page on this Mac can have pictures from here.
            r = request_file(url) if url.startswith("file:") else request(url, timeout=20 if url == picture["url"] else 6, headers={
                "Referer": req.get("referer") or url, "Accept": "image/webp,image/png,image/jpeg,image/*;q=0.8",
                "Sec-Fetch-Dest": "image", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Site": "cross-site",
            })
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}")
            if "html" in (r.headers.get("content-type") or ""):
                raise RuntimeError("the site sent a page instead of the picture")
            return keep_picture(number, r.content, req["folder"])
        except Exception as e:
            error = error or in_words(e)[:120]
    return {"error": error}


def keep_picture(number, body, folder):
    """Saves a picture in a format and size that agents can open, and gives its place."""
    from PIL import ImageOps

    import looks

    words = {}
    if b"<svg" in body[:5000]:
        import svg

        drawing = svg.Drawing(body)
        if max(drawing.shown) < 64:
            return {"skip": True}
        body = drawing.enlarged(min(2000, max(800, 2 * max(drawing.shown))))
        # This leaves out most words, so drawings that have any go on to a browser.
        words = {"drawing": body.decode()} if drawing.lines else {}
        with tempfile.TemporaryDirectory() as tmp:
            with open(f"{tmp}/a.svg", "wb") as f:
                f.write(body)
            subprocess.run(["sips", "-s", "format", "png", f"{tmp}/a.svg", "--out", f"{tmp}/a.png"], capture_output=True, timeout=20)
            with open(f"{tmp}/a.png", "rb") as f:
                body = f.read()
    image = looks.opened(body)
    if max(image.size) < 64:
        return {"skip": True}
    # Some had to be turned into another format to be opened at all.
    kind = next((kind for start, kind in ((b"\xff\xd8", "jpg"), (b"\x89PNG", "png"), (b"RIFF", "webp"), (b"GIF8", "gif")) if body.startswith(start)), None)
    # Agents cannot open files past about 5 MB or 8000 pixels.
    heavy = len(body) > 4_500_000 or max(image.size) > 7900
    path = free_path(folder, number, "jpg" if heavy else kind or "png")
    if heavy:
        image = ImageOps.contain(ImageOps.exif_transpose(image).convert("RGB"), (4000, 4000))
        image.save(path, quality=88)
    elif kind:
        with open(path, "wb") as f:
            f.write(body)
    else:
        (image if image.mode in ("1", "L", "LA", "P", "RGB", "RGBA") else image.convert("RGB")).save(path)
    return {"path": path, "width": image.width, "height": image.height, **words}


def save_inside(req):
    """The pictures in an office file or a book, in order."""
    import office

    body, rows = contents_of(req), []
    file = office.opened(body, office.kind_of(body))
    from pdf import page_numbers

    pictures, count = dict(file.files()), len(file) if hasattr(file, "__len__") else 0
    parts = [found if isinstance(found, list) else [found] for _, found in (file.parts(page_numbers(req.get("pages"), count)) if count else file.parts())]
    labels = {mark.get("name"): " ".join((mark.get("about") or "").split())[:200] for found in parts for page in found if not isinstance(page, str) for mark in page.iter("x-picture")}
    if req.get("pages") and count:
        pictures = {name: picture for name, picture in pictures.items() if name in labels}
    if old := {name: picture for name, picture in pictures.items() if office.OLD_DRAWING.search(name)}:
        pictures |= office.old_drawings(old)
    for name, picture in pictures.items():
        row = {"text": labels.get(name) or name.rpartition("/")[2], "url": f"{req['url']}#{name}", "number": len(rows) + 1}
        try:
            row |= keep_picture(row["number"], picture, req["folder"])
        except Exception as e:
            row["error"] = str(e)[:120]
        rows += [] if row.get("skip") else [row]
    return [*rows, {"overview": overview(rows, req["folder"])}]


def contents_of(req):
    url = req["url"]
    return (request_fetched(req["fetched"]) if req.get("fetched") else request_file(url) if url.startswith("file:") else request(url, timeout=30, page=True)).content


def overview(rows, folder):
    """Numbered small copies on one sheet, so that a single look shows which pictures are worth opening."""
    from PIL import Image, ImageDraw, ImageOps

    saved = [(number, row["path"]) for number, row in enumerate(rows, 1) if row.get("path")]
    if len(saved) < 4:
        return []
    sheets = []
    for start in range(0, len(saved), 30):
        part = saved[start:start + 30]
        sheet = Image.new("RGB", (1500, 250 * -(-len(part) // 5)), "#dddddd")
        draw = ImageDraw.Draw(sheet)
        for i, (number, path) in enumerate(part):
            x, y = i % 5 * 300, i // 5 * 250
            with Image.open(path) as image:
                small = ImageOps.contain(ImageOps.exif_transpose(image).convert("RGBA"), (290, 215))
            sheet.paste(small, (x + (300 - small.width) // 2, y + 30), small)
            draw.text((x + 8, y + 3), str(number), fill="black", font_size=22)
        sheets.append(free_path(folder, "overview", "jpg"))
        sheet.save(sheets[-1], quality=85)
    return sheets


def same_page(url):
    u = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(u.query) if not re.match(r"utm_|fbclid|gclid|ref$|srsltid", k)]
    return urlunsplit(("", (u.hostname or "").removeprefix("www."), u.path.rstrip("/"), urlencode(query), ""))


def is_wanted(row, req):
    """Whether a hit is on the site asked for, and not older than asked for. The engines take both only as a wish."""
    host, _, path = (req.get("site") or "").lower().partition("/")
    at = urlsplit(row["url"].lower())
    if host and not (f".{at.hostname}".endswith(f".{host}") and f"{at.path}/".startswith(f"/{path}/" if path else "/")):
        return False
    days = {"d": 1, "w": 7, "m": 31, "y": 366}.get(req.get("since"))
    # One more day, as it can be another one where the site is.
    return not (days and re.match(r"\d{4}-\d\d-\d\d", row["date"] or "") and row["date"] < time.strftime("%Y-%m-%d", time.gmtime(time.time() - (days + 1) * 86400)))


def search(req):
    engines = {"ahmia": search_ahmia} if req.get("tor") else {"parallel": search_parallel, "duckduckgo": search_duckduckgo, "exa": search_exa}
    merged, report = {}, []

    def run(name):
        t = time.time()
        try:
            return name, [row for row in engines[name](req["query"], req) if is_wanted(row, req)], None, time.time() - t
        except Exception as e:
            return name, [], in_words(e)[:120], time.time() - t

    # The last one is only asked if the others turn us away, as they do for a while after many searches.
    first = [*engines][:2]
    with ThreadPoolExecutor(2) as pool:
        answers = [*pool.map(run, first)]
        if len(engines) > 2 and all(error for *_, error, _ in answers):
            answers.append(run("exa"))
        for name, rows, error, took in answers:
            report.append({"name": name, "hits": len(rows), "error": error, "ms": round(took * 1000)})
            for rank, row in enumerate(rows):
                hit = merged.setdefault(same_page(row["url"]), {**row, "score": 0, "from": []})
                hit["score"] += 1 / (60 + rank)
                hit["from"].append(name)
                hit["date"] = hit["date"] or row["date"]
                if len(row["snippet"]) > len(hit["snippet"]):
                    hit["snippet"] = row["snippet"]
    ranked = sorted(merged.values(), key=lambda h: -h["score"])[: req.get("count", 10)]
    for hit in ranked:
        del hit["score"]
        hit["snippet"] = " ".join(hit["snippet"].split()).strip(" -.\u2026")
    return {"results": ranked, "engines": report}


def main():
    req = json.load(sys.stdin)
    # Libraries can print what they think of a file, so the answers have a channel of their own.
    answers = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)

    def emit(obj):
        answers.write(json.dumps(obj, ensure_ascii=False) + "\n")
        answers.flush()

    if req["op"] == "search":
        emit(search(req))
    elif req["op"] == "pictures":
        emit(search_pictures(req))
    elif req["op"] == "pages":
        for row in save_pages(req):
            emit(row)
    elif req["op"] == "inside":
        for row in save_inside(req):
            emit(row)
    elif req["op"] == "copies":
        with ThreadPoolExecutor(4) as pool:
            for row in pool.map(lambda url: read_copy(url, req), req["urls"]):
                emit(row)
    elif req["op"] == "save":
        first = {}
        for number, picture in enumerate(req["pictures"], 1):
            first.setdefault(versions(picture["url"])[0], number)
        with ThreadPoolExecutor(16) as pool:
            rows = list(pool.map(
                lambda item: save_picture(*item, req) if item[0] in first.values() else {"skip": True}, enumerate(req["pictures"], 1)
            ))
        for row in [*rows, {"overview": overview(rows, req["folder"])}]:
            emit(row)
    else:
        with ThreadPoolExecutor(8) as pool:
            for f in as_completed([pool.submit(read, u, req) for u in req["urls"]]):
                emit(f.result())
    # Losing circuits may still be waiting on the network; don't let them hold the process open.
    os._exit(0)


main()
