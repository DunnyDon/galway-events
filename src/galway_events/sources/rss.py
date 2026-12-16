import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

import feedparser


def clean_html(value):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", value or "")).strip()


def category_for(text):
    t = text.lower()
    rules = [
        ("Sport", ["gaa", "rugby", "soccer", "football", "hurling", "galway united", "connacht rugby"]),
        ("Music", ["concert", "gig", "music", "tour", "festival"]),
        ("Comedy", ["comedy", "comedian", "stand-up", "standup"]),
        ("Food & Drink", ["wine", "cheese", "tasting", "food", "restaurant", "beer"]),
        ("Outdoor", ["hiking", "walking", "camping", "kayak", "surf", "island", "cycling", "climbing"]),
        ("Arts & Culture", ["macnas", "theatre", "exhibition", "arts", "dance", "parade"]),
    ]
    for category, terms in rules:
        if any(term in t for term in terms):
            return category
    return "Other"


def fetch_feed(name, url):
    feed = feedparser.parse(url)
    # feedparser turns a throttled or broken response into an empty feed; raise so the caller's retry and health report see it.
    status = getattr(feed, 'status', 200)
    if status >= 400 or (getattr(feed, 'bozo', False) and not feed.entries):
        raise RuntimeError(f'Feed {name} unreadable (HTTP {status})')
    now = datetime.now(timezone.utc).isoformat()
    results = []
    for entry in feed.entries:
        title = clean_html(entry.get("title", ""))
        link = entry.get("link", "")
        summary = clean_html(entry.get("summary", ""))[:1200]
        if not title or not link:
            continue
        published = None
        if entry.get("published_parsed"):
            published = datetime(*entry.published_parsed[:6], tzinfo=timezone.utc).isoformat()
        # RSS search results are discovery leads. Event dates and ticket-sale dates
        # are deliberately not guessed from article publication dates.
        fingerprint = hashlib.sha256((title.lower() + "|" + urlparse(link).netloc).encode()).hexdigest()
        source_lower = name.lower()
        if source_lower.startswith('galway'):
            lead_location = 'Galway search result (venue unverified)'
        elif 'ireland' in source_lower or 'irish' in source_lower:
            lead_location = 'National search result (location unverified)'
        else:
            lead_location = 'Location unverified'
        results.append({
            "fingerprint": fingerprint,
            "title": title,
            "description": summary,
            "url": link,
            "source": name,
            "location": lead_location,
            "category": category_for(title + " " + summary),
            "event_date": None,
            "sale_date": None,
            "published_at": published,
            "first_seen": now,
            "last_seen": now,
            "raw_date_text": None,
        })
    return results
