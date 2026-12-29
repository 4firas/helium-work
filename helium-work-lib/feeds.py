"""Reads what sites send for programs: feeds with their latest posts or episodes, and lists of all their pages."""
import re
from datetime import timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin

import markup

FEED = re.compile(r"(?s)\s*(?:<\?.*?\?>|<!--.*?-->|<!DOCTYPE[^>]*>|\s)*<(?:\w+:)?(rss|feed|rdf|urlset|sitemapindex)\b", re.I)


def name_of(el):
    return el.tag.rpartition("}")[2].lower() if isinstance(el.tag, str) else ""


def part(el, *names):
    """The first of some parts of an entry that has anything in it."""
    return next((child for name in names for child in el if name_of(child) == name and ((child.text or "").strip() or len(child))), None)


def words(el):
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def day(said):
    """A date in the short form that `hw` gives everywhere, or as it was if it cannot be understood."""
    if iso := re.match(r"(\d{4}-\d\d-\d\d)(?:T(\d\d:\d\d)(?::\d\d(?:\.\d+)?)?(Z|[+-]\d\d:?\d\d)?)?", said):
        zone = "UTC" if re.fullmatch("Z|[+-]00:?00", iso[3] or "Z") else iso[3]
        return f"{iso[1]} {iso[2]} {zone}" if iso[2] else iso[1]
    try:
        return f"{parsedate_to_datetime(said).astimezone(timezone.utc):%Y-%m-%d %H:%M} UTC"
    except (TypeError, ValueError, IndexError):
        return said


def text_of(el, render, found=None):
    """The text of a part, which can be plain, HTML written out as text, or HTML as such. What it leads to and its pictures go to `found`."""
    from lxml import etree

    if el is None:
        return ""
    if len(el):
        source = (el.text or "") + "".join(etree.tostring(child, encoding="unicode") for child in el)
    else:
        source = el.text or ""
        if el.get("type") == "text" or not re.search(r"<[a-zA-Z!/]|&#?\w+;", source):
            return source.strip()
    page = markup.tree(f"<div>{source}</div>")
    if found is not None:
        found["links"].extend((a.get("href"), words(a)[:120]) for a in page.iter("a") if a.get("href"))
        # A picture one dot wide only counts readers.
        found["images"].extend((img.get("src"), " ".join(dict.fromkeys(filter(None, [img.get("alt"), img.get("title")])))[:200]) for img in page.iter("img") if img.get("src") and img.get("width") != "1")
    return render(page)


def address_of(entry, base):
    links = [el for el in entry if name_of(el) == "link"]
    best = sorted((el for el in links if el.get("href")), key=lambda el: el.get("rel", "alternate") != "alternate")
    said = best[0].get("href") if best else next(((el.text or "").strip() for el in links if (el.text or "").strip()), "")
    guid = part(entry, "guid")
    if not said and guid is not None and guid.get("isPermaLink") != "false" and words(guid).startswith("http"):
        said = words(guid)
    return urljoin(base, said) if said else ""


def entry_text(entry, base, render, found):
    """One post: its title, when and by whom, its address, all of its text and the files that come with it."""
    author = part(entry, "creator", "author")
    by = words(part(author, "name")) or words(author) if author is not None else ""
    at = day(words(part(entry, "published", "pubdate", "date", "issued", "updated", "modified")))
    title, address = text_of(part(entry, "title"), render).replace("\n", " "), address_of(entry, base)
    found["links"].append((address, title[:120]))
    # Many have a short version and a whole one.
    texts = [text_of(part(box, name), render, found) for box in [entry, *(el for el in entry if name_of(el) == "group")] for name in ("content", "encoded", "description", "summary")]
    known, said = "", []
    for text in sorted(filter(None, texts), key=len, reverse=True):
        bare = re.sub(r"\W+", "", text)
        if bare[:200] not in known:
            said.append(text)
            known += bare
    files = [(el.get("type") or "file", el.get("url") or el.get("href")) for el in entry.iter() if name_of(el) == "enclosure" or (name_of(el) == "link" and el.get("rel") == "enclosure")]
    found["images"].extend((el.get("url"), title) for el in entry.iter() if name_of(el) == "thumbnail" or (name_of(el) == "content" and (el.get("type") or el.get("medium") or "").startswith("image")))
    length = words(part(entry, "duration"))
    held = [f"[{kind.split('/')[0]}: {urljoin(base, to)}{f', {length}' if length else ''}]" for kind, to in files if to]
    return "\n".join(filter(None, [f"## {title or '...'}", ", ".join(filter(None, [at, by])), address, *said, *held]))


def read(source, base, render):
    """The page for a feed or a list of pages, or None if `source` is neither."""
    from lxml import etree

    kind = FEED.match(source[:5000])
    if not kind:
        return None
    root = etree.fromstring(source.encode("utf-8", "replace"), etree.XMLParser(recover=True, huge_tree=True, resolve_entities=False, no_network=True, encoding="utf-8"))
    if root is None:
        return None
    if kind[1].lower() in ("urlset", "sitemapindex"):
        rows = [[" ".join(leaf.text.split()) for leaf in row.iter() if isinstance(leaf.tag, str) and not len(leaf) and (leaf.text or "").strip()] for row in root if isinstance(row.tag, str)]
        links = [{"text": "", "url": row[0]} for row in rows if row and row[0].startswith("http")]
        return {"title": f"All pages of {base}" if kind[1].lower() == "urlset" else f"Lists of pages of {base}", "text": "\n".join(" | ".join(row) for row in rows if row), "links": links, "linkCount": len(links)} if rows else None
    channel = next((el for el in root if name_of(el) == "channel"), root)
    entries = [el for el in root.iter() if name_of(el) in ("item", "entry")]
    about = text_of(part(channel, "subtitle", "description", "tagline"), render)
    more = next((urljoin(base, el.get("href")) for el in channel if name_of(el) == "link" and el.get("rel") == "next" and el.get("href")), "")
    found = {"links": [], "images": []}
    text = "\n\n".join(filter(None, [about, *(entry_text(entry, base, render, found) for entry in entries), f"[older ones: {more}]" if more else ""]))
    page = {"title": words(part(channel, "title")), "text": text}
    for kind, addresses in found.items():
        known = {}
        for address, said in addresses:
            if address and (url := urljoin(base, address)).startswith("http") and not known.get(url):
                known[url] = said
        page |= {kind: [{"text": said, "url": url} for url, said in known.items()], f"{kind[:-1]}Count": len(known)}
    return page
