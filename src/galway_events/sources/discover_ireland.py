"""Discover Ireland's Co. Galway "What's on" list.

The page renders its cards client-side, so scraping the HTML finds nothing; the same list comes from the
site's own JSON endpoint. It is a short curated list (Christmas markets, big festivals, headline shows).
"""
import re
from datetime import datetime, time

import requests

from galway_events.config import TZ
from galway_events.sources.web_events import _extract_dates, _make_event

SOURCE = 'Discover Ireland Galway events'
SITE = 'https://www.discoverireland.ie'
API = SITE + '/api/cards-list'
PAGE_SIZE = 42
MAX_PAGES = 5
HEADERS = {'User-Agent': 'Mozilla/5.0 (compatible; GalwayEventsBriefing/3.0)'}


def _card_dates(text):
    """[start, end] from a card's date text. A range such as "16 November - 22 December 2026" names the year
    once, at the end; the shared parser would roll an unyeared start into next year, so give it the end's year."""
    parts = [p.strip() for p in re.split(r'\s+[-–]\s+', text) if p.strip()]
    year = re.search(r'\b(20\d{2})\b', parts[-1]) if parts else None
    if len(parts) == 2 and year and not re.search(r'\b20\d{2}\b', parts[0]):
        start, end = _extract_dates(f'{parts[0]} {year.group(1)}'), _extract_dates(parts[1])
        if start and end:
            first = start[0] if start[0] <= end[-1] else start[0].replace(year=start[0].year - 1)
            return [first, end[-1]]
    return _extract_dates(text)


def parse_cards(cards, today, now_iso):
    events = []
    for c in cards:
        heading = c.get('heading') or {}
        title, path = (heading.get('headingText') or '').strip(), heading.get('headingURL') or ''
        dates = _card_dates(c.get('date') or '')
        if not title or not path or not dates:
            continue
        start, end = dates[0], dates[-1]
        if end < today:
            continue
        place = c.get('relatedItemCtaData') or {}
        location = ', '.join(x for x in (place.get('firstText'), place.get('secondText')) if x) or 'Co. Galway'
        tag = (c.get('tag') or {}).get('tagText') or ''
        description = ' · '.join(x for x in (tag, c.get('date')) if x)
        events.append(_make_event(title, description, SITE + path if path.startswith('/') else path, SOURCE, location,
                                  datetime.combine(start, time(0, 0), tzinfo=TZ), now_iso,
                                  end_date=end if end != start else None))
    return events


def fetch_discover_ireland(today=None):
    now = datetime.now(TZ)
    today = today or now.date()
    cards = []
    for page in range(1, MAX_PAGES + 1):
        body = {'params': {'listConditions': {'productType': 'whats_on', 'destination': {'type': 'county', 'codename': 'galway'},
                                              'destinationTab': 'events'},
                           'pageNumber': page, 'cardsPerPage': PAGE_SIZE, 'appliedFilters': {}},
                'type': 'listings', 'action': 'cards'}
        response = requests.post(API, json=body, headers=HEADERS, timeout=30)
        response.raise_for_status()
        batch = response.json().get('cards') or []
        cards.extend(batch)
        if len(batch) < PAGE_SIZE:
            break
    return parse_cards(cards, today, now.isoformat())
