"""Threads whose pages keep something back: which comment answers which on Hacker News, and what GitHub folds away in long issues and pull requests."""
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlsplit

FOLDED = re.compile(r"(?m)^(?:#+ )?\d[\d,]* (?:remaining|hidden) items?\s+Load more(?:…|\.\.\.)?(?:\s+Load more actions)?$")
# As many answers of GitHub's as one issue may take: without an account it gives sixty in an hour.
MOST = 30
REACTIONS = {"+1": "\U0001f44d", "-1": "\U0001f44e", "laugh": "\U0001f604", "hooray": "\U0001f389", "confused": "\U0001f615", "heart": "\u2764\ufe0f", "rocket": "\U0001f680", "eyes": "\U0001f440"}


def hacker_news(doc, base, render):
    """Takes the comments out of a page of Hacker News, where only the width of an empty picture shows which one answers which, and gives them as a list.
    The same as `onHackerNews` in page-text.mjs."""
    rows = doc.xpath("//tr[contains(concat(' ', @class, ' '), ' comtr ')]") if urlsplit(base).hostname == "news.ycombinator.com" else []
    lines = []
    for row in rows:
        body, deep = row.find(".//div[@class='reply']/.."), "  " * int(row.xpath("string(.//td/@indent)") or 0)
        by, at = row.xpath("string(.//a[starts-with(@href, 'user?id=')])"), row.xpath("string(.//span[@class='age']/@title)")
        if body is not None:
            body.find("div[@class='reply']").drop_tree()
        said = (render(body) if body is not None else "") or "(nothing is left of it)"
        lines.append(f"{deep}- {by or 'someone'}, {at[:16].replace('T', ' ')} UTC: " + said.replace("\n", f"\n{deep}  "))
        # Not text any more, but its links still count.
        row.tag = "datalist"
    more = doc.xpath("//a[@class='morelink']/@href") if rows else []
    return "\n".join(["[comments]", *lines, *(f"[more comments: {urljoin(base, to)}]" for to in more)]) if rows else ""


def anchor(event):
    """GitHub numbers comments, code comments, reviews and events separately."""
    kind = event.get("event") or "commented"
    if kind == "commented":
        prefix = "discussion_r" if event.get("path") else "issuecomment-"
    else:
        prefix = "pullrequestreview-" if kind == "reviewed" else "event-"
    return prefix + str(event.get("id"))


def unfolded(url, html, page, ask):
    """Fill the gap in an issue or pull request from GitHub's API, using the page's route."""
    match = re.fullmatch(r"/([\w.-]+/[\w.-]+)/(issues|pull)/(\d+)/?", urlsplit(url).path)
    if not match:
        raise ValueError("this thread needs a browser")
    repo, kind, number = match.groups()

    def answer(address):
        r = ask(address)
        if r.status_code != 200:
            raise RuntimeError(f"GitHub answered with {r.status_code}")
        return r

    def everything(what, most):
        address = f"https://api.github.com/repos/{repo}/{what}?per_page=100"
        r = answer(address)
        last = re.search(r'[?&]page=(\d+)[^>]*>; rel="last"', r.headers.get("link") or "")
        if last and int(last[1]) > most:
            return None
        with ThreadPoolExecutor(8) as pool:
            return [*r.json(), *(event for page in pool.map(lambda n: answer(f"{address}&page={n}").json(), range(2, int(last[1]) + 1 if last else 0)) for event in page)]

    with ThreadPoolExecutor(1) as pool:
        # What is said about lines of code comes on its own.
        beside = pool.submit(everything, f"pulls/{number}/comments", MOST / 2) if kind == "pull" else None
        # Everything that happened, or in very long ones only what was said.
        timeline = everything(f"issues/{number}/timeline", MOST // 2)
        events = timeline or everything(f"issues/{number}/comments", MOST)
        inline = beside.result() if beside else []
    if events is None or inline is None:
        raise RuntimeError("too many pages for a single API read")
    # A link in another comment or a pinned-comment preview can mention the ID of a missing comment.
    known = page["threadAnchors"]
    new = [event for event in events + inline if anchor(event) not in known and not any(sign in html for sign in signs_of(event))]
    said = "\n".join(filter(None, map(event_text, sorted(new, key=when))))
    if not said:
        raise RuntimeError("the API did not fill the gap")
    result = {"text": FOLDED.sub(lambda _: said, page["text"], count=1), "waiting": []}
    if not timeline:
        result["threadNotice"] = "only comments were fetched for the folded section; some reviews or events may be missing"
    return result


def signs_of(event):
    """What tells that a page already has an event that has no number of its own."""
    source = (event.get("source") or {}).get("issue") or {}
    return [sign for sign in (event.get("event") == "committed" and (event.get("sha") or "")[:12], (source.get("html_url") or "").removeprefix("https://github.com")) if sign]


def when(event):
    return event.get("created_at") or event.get("submitted_at") or (event.get("author") or {}).get("date") or ""


def event_text(event):
    kind, about = event.get("event") or "commented", next((event[name] for name in ("user", "actor", "author") if event.get(name)), {})
    by, at = about.get("login") or about.get("name") or "ghost", when(event)[:10]
    body = re.sub(r"(?s)<!--.*?-->", "", event.get("body") or "").replace("\r", "").strip()
    if kind in ("mentioned", "subscribed", "unsubscribed") or (kind == "reviewed" and not body and event.get("state") == "commented"):
        return ""
    if kind in ("commented", "reviewed"):
        did = (event.get("state") or "").replace("_", " ") if kind == "reviewed" else kind
        reactions = " ".join(f"{sign} {n}" for name, sign in REACTIONS.items() if (n := (event.get("reactions") or {}).get(name)))
        # Of the code that a remark is about, the lines right above it.
        code = "" if event.get("in_reply_to_id") else "\n".join((event.get("diff_hunk") or "").split("\n")[-4:])
        place = f" to {event['path']}{f', line {line}' if (line := event.get('line') or event.get('original_line')) else ''}," if event.get("path") else ""
        return "\n".join(filter(None, [f"\n### {by} {did}{place} on {at}", code and f"```\n{code}\n```", body, reactions]))
    issue, renamed = (event.get("source") or {}).get("issue") or {}, event.get("rename") or {}
    named = [
        (event.get("label") or {}).get("name"), (event.get("milestone") or {}).get("title"), (event.get("assignee") or {}).get("login") if (event.get("assignee") or {}).get("login") != by else None,
        (event.get("requested_reviewer") or {}).get("login"), (event.get("requested_team") or {}).get("name"), renamed and f'"{renamed.get("from")}" to "{renamed.get("to")}"',
        issue and f"{issue.get('title')} {issue.get('html_url')}", (event.get("message") or "").strip().split("\n")[0], (event.get("commit_id") or event.get("sha") or "")[:10], event.get("state_reason"), event.get("lock_reason"),
    ]
    return " ".join(filter(None, [f"- {at} {by}", kind.replace("_", " ").replace("cross-referenced", "mentioned this in"), *named]))
