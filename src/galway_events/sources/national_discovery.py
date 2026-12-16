"""Structured national event discovery from official event pages and JSON-LD.

Only schema.org Event records with an explicit startDate and a real URL are
promoted to dated event records. News/RSS publication dates are never reused
as event dates or ticket-sale dates.
"""
from __future__ import annotations
import hashlib, json, logging, re
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse
import requests
from bs4 import BeautifulSoup

USER_AGENT = "Mozilla/5.0 (compatible; GalwayEventsBriefing/3.0)"
NATIONAL_PAGES = [
    ("Eventbrite Ireland events", "https://www.eventbrite.ie/d/ireland/events/"),
]
EVENT_TYPES = {"event", "musicevent", "sportsEvent", "theaterevent", "festival", "businessEvent", "socialEvent", "educationEvent", "exhibitionEvent"}

def _walk(node):
    if isinstance(node, list):
        for item in node: yield from _walk(item)
    elif isinstance(node, dict):
        graph = node.get("@graph")
        if graph: yield from _walk(graph)
        typ = node.get("@type", [])
        types = [typ] if isinstance(typ, str) else typ
        if any(str(x).lower().replace("https://schema.org/", "") in EVENT_TYPES for x in types):
            yield node
        for key, value in node.items():
            if key not in ("@graph",): yield from _walk(value)

def _text(value):
    if isinstance(value, dict): return str(value.get("name") or value.get("@id") or "")
    if isinstance(value, list): return ", ".join(filter(None, (_text(x) for x in value)))
    return str(value or "")

def _event_record(item, source, page_url, now):
    title = _text(item.get("name")).strip()
    start = item.get("startDate")
    if not title or not start: return None
    try:
        dt = datetime.fromisoformat(str(start).replace("Z", "+00:00"))
    except ValueError: return None
    if dt.tzinfo: dt = dt.astimezone(timezone.utc)
    end = item.get("endDate")
    end_date = None
    if end:
        try:
            end_dt = datetime.fromisoformat(str(end).replace("Z", "+00:00"))
            end_date = end_dt.date().isoformat() if end_dt.date() != dt.date() else None
        except ValueError: pass
    url = urljoin(page_url, str(item.get("url") or page_url))
    host = urlparse(url).netloc.lower()
    # Reject category/search pages masquerading as event URLs.
    if not host or any(x in urlparse(url).path.lower() for x in ("/category/", "/categories/", "/discover/", "/d/ireland/events")):
        return None
    loc = item.get("location") or {}
    venue = _text(loc.get("name")) if isinstance(loc, dict) else ""
    address = loc.get("address") if isinstance(loc, dict) else None
    locality = _text(address.get("addressLocality")) if isinstance(address, dict) else ""
    region = _text(address.get("addressRegion")) if isinstance(address, dict) else ""
    country = _text(address.get("addressCountry")) if isinstance(address, dict) else "Ireland"
    location = ", ".join(x for x in (venue, locality, region, country) if x)
    organiser = _text(item.get("organizer"))
    desc = re.sub(r"\s+", " ", BeautifulSoup(str(item.get("description") or ""), "html.parser").get_text(" ", strip=True))[:1200]
    offers = item.get("offers") or {}
    if isinstance(offers, list): offers = offers[0] if offers else {}
    price = None
    if isinstance(offers, dict) and offers.get("price") is not None:
        currency = offers.get("priceCurrency") or "EUR"
        symbol = "€" if currency == "EUR" else currency + " "
        price = f"{symbol}{offers['price']}"
    sale_date = offers.get("availabilityStarts") if isinstance(offers, dict) else None
    fid = hashlib.sha256((host + urlparse(url).path.rstrip("/")).encode()).hexdigest()
    return {"fingerprint": fid, "title": title[:220], "description": desc,
            "url": url, "source": source, "location": location or "Ireland (venue unverified)",
            "venue": venue or None, "organiser": organiser or None, "category": _text(item.get("eventType") or item.get("@type") or "Event"),
            "event_date": dt.isoformat(), "event_end_date": end_date,
            "general_sale_date": sale_date, "sale_date": sale_date,
            "ticket_price": price, "published_at": None, "verified_at": now,
            "first_seen": now, "last_seen": now, "raw_date_text": None}

def parse_jsonld_events(html, source, page_url, now=None):
    now = now or datetime.now(timezone.utc).isoformat()
    soup = BeautifulSoup(html, "html.parser")
    out, seen = [], set()
    for script in soup.find_all("script", type="application/ld+json"):
        try: payload = json.loads(script.string or script.get_text())
        except (ValueError, TypeError): continue
        for item in _walk(payload):
            record = _event_record(item, source, page_url, now)
            if record and record["fingerprint"] not in seen:
                out.append(record); seen.add(record["fingerprint"])
    return out

def fetch_national_events(session=None, pages=None):
    session = session or requests.Session()
    results = []
    failures = 0
    pages = pages or NATIONAL_PAGES
    for source, url in pages:
        try:
            response = session.get(url, timeout=25, headers={"User-Agent": USER_AGENT})
            response.raise_for_status()
            structured = parse_jsonld_events(response.text, source, response.url)
            results.extend(structured)
            logging.info("National structured source %s: %d Event records", source, len(results))
        except Exception as exc:
            failures += 1
            logging.warning("National structured source failed %s: %s", source, type(exc).__name__)
    if failures == len(pages):
        raise RuntimeError("Every national structured page failed")  # lets the caller retry and report it
    return results
