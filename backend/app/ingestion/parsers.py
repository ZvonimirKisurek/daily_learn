"""Pure parsing / normalisation helpers (no I/O) so they are trivially unit-testable."""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timezone
from email import message_from_bytes, policy
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from app.ingestion.models import RawItem

log = logging.getLogger(__name__)

_TRACKING_PARAMS = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "ref_src", "igshid", "cmpid", "source"}
_ARXIV_PREFIX = re.compile(r"^arXiv:\S+\s+Announce Type:\s*\S+\s+Abstract:\s*", re.I)


def canonicalize_url(url: str) -> str:
    """Normalise so the same page maps to one string: https, no www, no fragment/tracking params, sorted query."""
    p = urlsplit(url.strip())
    host = p.netloc.lower().removeprefix("www.")
    query = sorted(
        (k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
    )
    path = p.path.rstrip("/") or "/"
    return urlunsplit(("https", host, path, urlencode(query), ""))


def url_hash(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


def clean_text(html: str | None, limit: int = 1200) -> str:
    """Strip markup, collapse whitespace, drop arXiv boilerplate, truncate on a word boundary."""
    if not html:
        return ""
    text = BeautifulSoup(html, "html.parser").get_text(" ")
    text = _ARXIV_PREFIX.sub("", re.sub(r"\s+", " ", text).strip())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0] + "…"


def _entry_datetime(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        t = entry.get(key)
        if t:
            return datetime(*t[:6], tzinfo=timezone.utc)
    return None


def parse_feed_entries(parsed, max_items: int) -> list[RawItem]:
    """feedparser result -> RawItems. Skips entries lacking a title or link."""
    items: list[RawItem] = []
    for entry in parsed.entries[:max_items]:
        title = clean_text(entry.get("title"), 300)
        link = entry.get("link")
        if not title or not link:
            continue
        body = entry.get("summary") or (entry.get("content") or [{}])[0].get("value")
        items.append(RawItem(
            title=title,
            url=link,
            summary=clean_text(body),
            author=entry.get("author"),
            published_at=_entry_datetime(entry),
        ))
    return items


_SPONSOR = re.compile(r"^\s*(together with|presented by|sponsored|in partnership with|a message from)\b", re.I)


def _story_text(section) -> str:
    """A story's own short summary: its opening paragraph plus its "Why it matters" note. Details stay on the
    publisher's page (we link to it). A how-to or list section has no such note, so its steps are appended instead."""
    paras = [clean_text(str(p)) for p in section.find_all("p") 
             if not p.find_parent("li") and not p.find_parent("div", class_="image")]  # image credits
    paras = [p for p in paras if p]
    lead = re.sub(r"^The Rundown:\s*", "", paras[0]) if paras else ""
    why = next((p for p in paras[1:] if p.lower().startswith("why it matters")), "")
    if not why:
        why = " ".join(clean_text(str(li)) for li in section.find_all("li"))
    return clean_text(f"{lead} {why}", 700)


def parse_newsletter_stories(parsed, max_issues: int) -> list[RawItem]:
    """One RawItem per STORY of a digest newsletter (config `split_stories: true`), instead of one per issue.

    An issue covers 4-5 unrelated stories, so one embedding for the whole issue is close to no skill at all and the
    lessons would never pick it. Layout (beehiiv): each story is a div.section with a label (h6) and a headline (h4).
    Sponsored sections, link lists (no h4) and near-empty columns are dropped. The story link is the issue URL plus ?story=, which
    keeps it unique after canonicalisation (fragments are stripped). An issue whose markup we don't recognise falls
    back to a single item, so a redesign degrades the source instead of silencing it."""
    items: list[RawItem] = []
    for entry in parsed.entries[:max_issues]:
        issue, link = clean_text(entry.get("title"), 300), entry.get("link")
        if not issue or not link:
            continue
        body = (entry.get("content") or [{}])[0].get("value") or ""
        published, stories, seen = _entry_datetime(entry), [], set()
        for section in BeautifulSoup(body, "html.parser").select("div.section"):
            headline = section.find("h4")
            if headline is None or headline.find_parent("div", class_="section") is not section:  # link list / wrapper
                continue
            tag = section.find("h6")
            label = clean_text(str(tag), 80) if tag else ""
            title = re.sub(r"^[^\w\"'“‘$#(]+", "", clean_text(str(headline), 300))  # headlines start with an emoji
            slug = _slug(title)[:80]
            if not slug or slug in seen or _SPONSOR.match(label):
                continue
            summary = _story_text(section)
            if len(summary) < 150:  # a standing column with a boilerplate intro ("Each week, ..."): nothing to learn from
                continue
            seen.add(slug)
            stories.append(RawItem(
                title=title, url=f"{link}{'&' if '?' in link else '?'}story={slug}", summary=summary,
                published_at=published, metadata={"issue": issue, "label": label},
            ))
        if not stories:
            log.warning("no stories found in newsletter issue %s; keeping it as one item", link)
            stories = [RawItem(title=issue, url=link, summary=clean_text(entry.get("summary") or body), published_at=published)]
        items.extend(stories)
    return items


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def parse_newsletter_email(raw: bytes, web_base: str, skip_labels: list[str]) -> list[RawItem]:
    """One RawItem per story of a newsletter issue received by email: a short label ("Security"), an h2 headline, text.

    Links inside the email are personal tracking links, so none is stored: the story links to the issue's public page,
    whose address beehiiv builds from the title. As with feeds, unknown markup falls back to one item per issue."""
    msg = message_from_bytes(raw, policy=policy.default)
    issue = clean_text(str(msg["subject"] or ""), 300)
    part = msg.get_body(preferencelist=("html",))
    if not issue or part is None:
        return []
    try:
        published = parsedate_to_datetime(str(msg["date"])).astimezone(timezone.utc)
    except (TypeError, ValueError):
        published = None
    link = f"{web_base.rstrip('/')}/p/{_slug(issue)}"

    sections: list[tuple[str, str, list[str]]] = []  # (label, headline, paragraphs)
    before: list[str] = []  # the blocks since the last headline; the last short one is the next headline's label
    for el in BeautifulSoup(part.get_content(), "html.parser").find_all(["h2", "h3", "h4", "h5", "h6", "p", "li"]):
        if el.name == "p" and el.find_parent("li"):
            continue
        text = clean_text(str(el))
        if not text or text.lower().startswith("image source"):
            continue
        if el.name == "h2":
            label = before.pop() if before and len(before[-1]) <= 40 else ""
            before = []
            sections.append((label, text, before))
        else:
            before.append(text)

    items, seen = [], set()
    for label, headline, paragraphs in sections:
        slug, summary = _slug(headline)[:80], clean_text(" ".join(paragraphs), 700)
        if (not slug or slug in seen or len(summary) < 150 or _SPONSOR.match(label)
                or label.lower().startswith(tuple(skip_labels))):
            continue
        seen.add(slug)
        items.append(RawItem(title=headline, url=f"{link}?story={slug}", summary=summary, published_at=published,
                             metadata={"issue": issue, "label": label}))
    if not items:
        log.warning("no stories found in newsletter email %r; keeping it as one item", issue)
        text = clean_text(" ".join(before), 700) if not sections else ""
        items = [RawItem(title=issue, url=link, summary=text, published_at=published)]
    return items


def parse_github_trending(html: str, max_items: int) -> list[RawItem]:
    soup = BeautifulSoup(html, "html.parser")
    items: list[RawItem] = []
    for row in soup.select("article.Box-row")[:max_items]:
        a = row.select_one("h2 a")
        if not a or not a.get("href"):
            continue
        repo = a["href"].strip("/")
        p_tag = row.select_one("p")
        desc = clean_text(p_tag.get_text(" ")) if p_tag else ""
        stars = None
        m = re.search(r"([\d,]+)\s+stars?\s+(today|this week|this month)", row.get_text(" ", strip=True))
        if m:
            stars = int(m.group(1).replace(",", ""))
        items.append(RawItem(
            title=f"{repo}: {desc}" if desc else repo,
            url=f"https://github.com/{repo}",
            summary=desc,
            published_at=datetime.now(timezone.utc),
            engagement=stars,
            metadata={"repo": repo},
        ))
    return items
