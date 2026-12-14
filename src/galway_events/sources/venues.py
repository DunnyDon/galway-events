"""Two venue calendars read from their own public pages.

* Town Hall Theatre (tht.ie): server-rendered month listings ("What's On").
* University of Galway's public events diary (dialann.universityofgalway.ie): the JSON feed behind
  the page's own calendar widget, filtered to events that are open to a general audience.
"""
import html as _html
import logging
import re
from datetime import date, datetime, time, timedelta

import requests
from bs4 import BeautifulSoup

from galway_events.config import TZ
from galway_events.sources.web_events import _make_event

HEADERS = {'User-Agent': 'Mozilla/5.0 (compatible; GalwayEventsBriefing/3.0)'}
THT_SOURCE = 'Town Hall Theatre monthly listings'   # name kept: it is already a trusted local source
THT_ROOT = 'https://tht.ie'
UNI_SOURCE = 'University of Galway events'
UNI_CALENDAR = 'https://dialann.universityofgalway.ie/public/calendar.php'
UNI_FEED = 'https://dialann.universityofgalway.ie/public/ajax/index.php'
UNI_DETAIL = 'https://dialann.universityofgalway.ie/public/index.php?&eventDetailsID={}'
MONTHS = {m: i for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'], 1)}
_DAY_MONTH = re.compile(r'(\d{1,2})\s*(?:st|nd|rd|th)?\s*([A-Za-z]{3})?')


def _get(url, **kwargs):
    response = requests.get(url, timeout=25, headers=HEADERS, **kwargs)
    response.raise_for_status()
    return response


def _year_for(month, day, today):
    """Nearest occurrence of a year-less date, allowing the last couple of weeks."""
    for year in (today.year, today.year + 1, today.year - 1):
        try:
            candidate = date(year, month, day)
        except ValueError:
            continue
        if today - timedelta(days=14) <= candidate <= today + timedelta(days=330):
            return candidate
    return None


def parse_tht_dates(text, today):
    """'4th Dec' -> (start, None); '29th Dec - 10th Jan' / '4th - 05th Dec' -> (start, end)."""
    text = ' '.join(str(text).replace('\xa0', ' ').split())
    parts = [p.strip() for p in re.split(r'\s+-\s+', text)]
    first, last = _DAY_MONTH.match(parts[0]), _DAY_MONTH.match(parts[-1])
    if not first or not last:
        return None, None
    end_month = MONTHS.get((last.group(2) or '').lower()[:3])
    start_month = MONTHS.get((first.group(2) or '').lower()[:3]) or end_month
    if not start_month or not end_month:
        return None, None
    start = _year_for(start_month, int(first.group(1)), today)
    if not start:
        return None, None
    end = _year_for(end_month, int(last.group(1)), today) if len(parts) > 1 else None
    if end and end < start:
        end = date(end.year + 1, end.month, end.day)
    return start, end


def parse_tht_listing(markup, today, now_iso):
    soup = BeautifulSoup(markup, 'html.parser')
    events = []
    for item in soup.select('li'):
        title_link = item.select_one('.title a[href]')
        date_node = item.select_one('.date')
        if not title_link or not date_node or 'cancelled' in (item.get('class') or []):
            continue
        start, end = parse_tht_dates(date_node.get_text(' ', strip=True), today)
        if not start:
            continue
        last_day = end or start
        if last_day < today:
            continue
        genre = item.select_one('.genre')
        summary = item.select_one('.summary')
        description = ' '.join(summary.get_text(' ', strip=True).split()) if summary else ''
        if genre:
            description = f'{genre.get_text(strip=True).title()} at the Town Hall Theatre. {description}'.strip()
        title = ' '.join(title_link.get_text(' ', strip=True).split())
        url = THT_ROOT + title_link['href'] if title_link['href'].startswith('/') else title_link['href']
        events.append(_make_event(title, description, url, THT_SOURCE, 'Town Hall Theatre, Courthouse Square, Galway',
                                  datetime.combine(max(start, today) if end else start, time(0, 0), tzinfo=TZ), now_iso,
                                  end_date=end))
    return events


def fetch_tht(today=None):
    today = today or datetime.now(TZ).date()
    now_iso = datetime.now(TZ).isoformat()
    home = BeautifulSoup(_get(THT_ROOT + '/').text, 'html.parser')
    months = []
    for anchor in home.select('a[title^="Show the"]'):
        path = anchor['href'].strip()
        if path not in months:
            months.append(path)
    events = {}
    for path in months:
        try:
            for event in parse_tht_listing(_get(THT_ROOT + path).text, today, now_iso):
                events[event['fingerprint']] = event
        except Exception:
            logging.exception('Town Hall Theatre page failed: %s', path)
    return list(events.values())


_UNI_SKIP_TITLE = re.compile(r'\b(weekly|meeting|training|lesson|lessons|agm|rehearsal|committee|raffle|practice|trial|trials)\b', re.I)
_UNI_PUBLIC_TYPES = {'seminar', 'workshop', 'health', 'other', 'irish', 'charity', 'educational', 'arts', 'music', 'exhibition', 'public'}


def parse_university(items, today, now_iso):
    """Keeps Staff-calendar events and educational society events that a visitor could attend;
    club training/fixtures and routine society meetings are dropped."""
    events = {}
    for item in items:
        source = str(item.get('calendarSource') or '')
        words = str(item.get('className') or '').split()
        kind = words[1].lower() if len(words) > 1 else ''
        title = _html.unescape(str(item.get('title') or '')).strip()
        if not title or _UNI_SKIP_TITLE.search(title) or kind not in _UNI_PUBLIC_TYPES:
            continue
        if source not in ('Staff',) and not (source == 'Societies' and kind == 'educational'):
            continue
        try:
            start = datetime.fromisoformat(str(item['start'])).replace(tzinfo=TZ)
        except (KeyError, ValueError):
            continue
        if start.date() < today:
            continue
        owner = _html.unescape(str(item.get('ownerTitle') or '')).strip()
        description = f'University of Galway event hosted by {owner}.' if owner else 'University of Galway event.'
        event = _make_event(title, description, UNI_DETAIL.format(item.get('eventDetailsID')), UNI_SOURCE,
                            'University of Galway', start, now_iso)
        events[event['fingerprint']] = event
    return list(events.values())


def fetch_university(today=None, days=45):
    today = today or datetime.now(TZ).date()
    now_iso = datetime.now(TZ).isoformat()
    params = {'object': 'Q2FsZW5kYXI=', 'method': 'anNvbkV2ZW50cw==', 'action': 'Ng==', 'aggregatorID': 'Mw==',
              'start': today.isoformat(), 'end': (today + timedelta(days=days)).isoformat()}
    return parse_university(_get(UNI_FEED, params=params).json(), today, now_iso)
