from datetime import datetime, timezone

import feedparser

from app.ingestion.parsers import canonicalize_url, clean_text, parse_feed_entries, parse_github_trending, parse_newsletter_email, parse_newsletter_stories, url_hash

RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>Paper A</title><link>https://arxiv.org/abs/2501.00001</link>
<description>arXiv:2501.00001v1 Announce Type: new Abstract: We &lt;b&gt;study&lt;/b&gt; RAG.</description>
<pubDate>Mon, 06 Jan 2025 00:00:00 GMT</pubDate></item>
<item><title></title><link>https://x.test/no-title</link></item>
<item><title>No link</title></item>
</channel></rss>"""


def test_canonicalize_strips_tracking_and_normalises():
    a = canonicalize_url("http://www.Example.com/post/?utm_source=x&b=2&a=1&fbclid=z#frag")
    assert a == "https://example.com/post?a=1&b=2"
    assert url_hash(a) == url_hash(canonicalize_url("https://example.com/post/?a=1&b=2"))


def test_canonicalize_keeps_root_path():
    assert canonicalize_url("https://example.com") == "https://example.com/"


def test_clean_text_strips_html_and_truncates_on_word_boundary():
    assert clean_text("<p>Hello  <b>world</b></p>") == "Hello world"
    out = clean_text("word " * 100, limit=20)
    assert out.endswith("…") and len(out) <= 21 and "wor…" not in out
    assert clean_text(None) == ""


def test_parse_feed_entries_skips_bad_entries_and_cleans_arxiv_prefix():
    items = parse_feed_entries(feedparser.parse(RSS), max_items=10)
    assert len(items) == 1
    assert items[0].title == "Paper A"
    assert items[0].summary == "We study RAG."
    assert items[0].published_at == datetime(2025, 1, 6, tzinfo=timezone.utc)


def test_parse_feed_respects_max_items():
    assert parse_feed_entries(feedparser.parse(RSS), max_items=0) == []


TRENDING = """<article class="Box-row"><h2><a href="/owner/repo">owner / repo</a></h2>
<p>A vector DB in Rust</p><span>1,234 stars today</span></article>
<article class="Box-row"><h2><a href="/o/no-desc">o / no-desc</a></h2></article>"""


def test_parse_github_trending():
    items = parse_github_trending(TRENDING, 10)
    assert [i.url for i in items] == ["https://github.com/owner/repo", "https://github.com/o/no-desc"]
    assert items[0].engagement == 1234 and items[0].summary == "A vector DB in Rust"
    assert items[1].title == "o/no-desc"


def _issue(body: str) -> str:
    return f"""<?xml version="1.0"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>
<title>n</title><item><title>Issue 1</title><description>PLUS: more</description><link>https://n.test/p/issue-1</link>
<pubDate>Tue, 29 Dec 2026 10:00:00 GMT</pubDate><content:encoded><![CDATA[<div class="beehiiv__body">{body}</div>]]></content:encoded>
</item></channel></rss>"""


def _section(label, headline, inner):
    return f'<div class="section"><h6>{label}</h6><h4><a href="https://n.test"><b>{headline}</b></a></h4>{inner}</div>'


def test_newsletter_is_split_into_stories_without_sponsors_or_link_lists():
    lead = "<p>The Rundown: " + "Agents now run tasks end to end. " * 6 + "</p>"
    body = (
        '<div class="section"><p>Good morning</p></div>'
        + _section("AGENTS", "\U0001F916 Agents grow up", '<div class="image"><p>Image source: X</p></div>' + lead
                   + "<ul><li><p>A detail</p></li></ul><p>Why it matters: planning is the hard part.</p>")
        + _section("TOGETHER WITH ACME", "Buy now", lead)
        + _section("PRESENTED BY ACME", "Buy more", lead)
        + _section("AI TRAINING", "Explain a metric", lead + "<ol><li><p>Give it both counts</p></li></ol>")
        + _section("COLUMN", "A column", "<p>Each week we write.</p>")
        + '<div class="section"><h3>Trending AI Tools</h3><ul><li>Tool</li></ul></div>'
    )
    items = parse_newsletter_stories(feedparser.parse(_issue(body)), max_issues=5)
    assert [i.title for i in items] == ["Agents grow up", "Explain a metric"]
    first, guide = items
    assert first.summary.startswith("Agents now run") and first.summary.endswith("Why it matters: planning is the hard part.")
    assert "Image source" not in first.summary and "A detail" not in first.summary
    assert guide.summary.endswith("Give it both counts")
    assert first.metadata == {"issue": "Issue 1", "label": "AGENTS"} and first.published_at.year == 2026
    urls = {canonicalize_url(i.url) for i in items}  # one issue, but every story stays a separate article
    assert urls == {"https://n.test/p/issue-1?story=agents-grow-up", "https://n.test/p/issue-1?story=explain-a-metric"}


def test_newsletter_with_unknown_markup_falls_back_to_one_item_per_issue():
    items = parse_newsletter_stories(feedparser.parse(_issue("<p>redesigned</p>")), max_issues=5)
    assert [(i.title, i.url, i.summary) for i in items] == [("Issue 1", "https://n.test/p/issue-1", "PLUS: more")]


def newsletter_email(html: str, subject="Google's AI TV, Starring You") -> bytes:
    from email.message import EmailMessage
    m = EmailMessage()
    m["Subject"], m["From"], m["Date"] = subject, "There's An AI For That <x@mail.test>", "Tue, 29 Dec 2026 10:00:00 +0100"
    m.set_content("plain")
    m.add_alternative(html, subtype="html")
    return m.as_bytes()


def test_newsletter_email_is_split_without_sponsors_lists_or_tracking_links():
    body = "<p>" + "Clicking every traffic light is how a site checks you. " * 4 + "</p>"
    html = "<table><tr><td><p>Read online</p>" + "".join(
        f'<p>{label}</p><h2><a href="https://link.test/c/PERSONAL-TOKEN">{title}</a></h2><p>Image Source: X</p>{body}'
        for label, title in [("Agents", "One Checkbox Stops AI Agents"), ("Together with Attio", "Buy this"),
                             ("Coming in Hot", "AI Tools of the Day"), ("Privacy", "A Secret Test")]) + "</td></tr></table>"
    items = parse_newsletter_email(newsletter_email(html), "https://n.test", ["coming in hot"])
    assert [(i.title, i.metadata["label"]) for i in items] == [("One Checkbox Stops AI Agents", "Agents"), ("A Secret Test", "Privacy")]
    assert items[0].url == "https://n.test/p/google-s-ai-tv-starring-you?story=one-checkbox-stops-ai-agents"
    assert items[0].summary.startswith("Clicking every") and items[0].summary.endswith("checks you.")  # not the next label
    assert items[0].published_at == datetime(2026, 12, 29, 9, tzinfo=timezone.utc)
    assert "PERSONAL-TOKEN" not in repr(items)


def test_newsletter_email_with_unknown_markup_falls_back_to_one_item():
    items = parse_newsletter_email(newsletter_email("<p>All new design</p>", "Hello"), "https://n.test", [])
    assert [(i.title, i.url, i.summary) for i in items] == [("Hello", "https://n.test/p/hello", "All new design")]
