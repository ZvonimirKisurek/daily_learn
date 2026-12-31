"""Newsletters that arrive by email, for publishers with no feed whose terms forbid scraping their site.

You subscribe a mailbox to the newsletter; this reads only the issues sent to it. The mailbox is opened READ-ONLY (nothing
is marked read, moved or deleted) and only messages whose sender matches the source's `from` list are downloaded. Use a
separate mailbox: an app password opens the whole account. Without credentials the source is skipped."""
from __future__ import annotations

import asyncio
import imaplib
from datetime import datetime, timedelta, timezone

from app.config import Settings
from app.ingestion.http import PoliteClient
from app.ingestion.models import FetchResult, RawItem, SourceSkipped, SourceSpec, SourceState
from app.ingestion.parsers import parse_newsletter_email


def _read_messages(settings: Settings, senders: list[str], since: datetime, limit: int) -> list[bytes]:
    box = imaplib.IMAP4_SSL(settings.newsletter_imap_host, timeout=settings.http_timeout)
    try:
        box.login(settings.newsletter_imap_user, settings.newsletter_imap_password.replace(" ", ""))  # Gmail shows it spaced
        status, _ = box.select("INBOX", readonly=True)
        if status != "OK":
            raise ValueError("could not open the newsletter mailbox's inbox")
        ids: set[bytes] = set()
        for sender in senders:
            _, found = box.search(None, "SINCE", f"{since:%d-%b-%Y}", "FROM", f'"{sender}"')
            ids.update((found[0] or b"").split())
        raw = []
        for num in sorted(ids, key=int)[-limit:]:
            _, data = box.fetch(num.decode(), "(BODY.PEEK[])")
            raw += [part[1] for part in data if isinstance(part, tuple)]
        return raw
    finally:
        try:
            box.logout()
        except (imaplib.IMAP4.error, OSError):
            pass


async def fetch(spec: SourceSpec, state: SourceState, client: PoliteClient, settings: Settings) -> FetchResult:
    if not (settings.newsletter_imap_user and settings.newsletter_imap_password):
        raise SourceSkipped("NEWSLETTER_IMAP_USER/PASSWORD not set")
    since = datetime.now(timezone.utc) - timedelta(days=spec.config.get("days", 8))
    messages = await asyncio.to_thread(_read_messages, settings, spec.config["from"], since, spec.config.get("max_items", 10))
    items: list[RawItem] = []
    for raw in messages:
        items += parse_newsletter_email(raw, spec.url, spec.config.get("skip_labels", []))
    return FetchResult(items=items)
