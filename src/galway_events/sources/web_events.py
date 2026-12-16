"""Structured event discovery from Galway event calendars.

Uses JSON-LD where available and conservative event-card extraction otherwise.
Only explicit date ranges or explicit weekly schedules are converted into
occurrences. Page publication dates are never treated as event dates.
"""
import hashlib
import json
import logging
import re
from datetime import date, datetime, time, timedelta
from urllib.parse import urljoin, urlparse

import time as _time
import requests
from bs4 import BeautifulSoup

from galway_events.config import TZ
from galway_events.sources.rss import category_for, clean_html

# Sources are deliberately venue- and region-specific. Eventbrite's broad
# Galway search page is excluded: it was returning German and online events
# which the old scraper incorrectly labelled as Galway.
PAGES = [
    ('This is Galway events', 'https://thisisgalway.ie/events-galway/'),
    ('Galway Tourism events calendar', 'https://www.galwaytourism.ie/galway-events-calendar/'),
    ('Discover Ireland Galway events', 'https://www.discoverireland.ie/galway-city/events'),
    ('Visit Galway events', 'https://www.visitgalway.ie/events/'),
    ('Visit Galway live shows', 'https://www.visitgalway.ie/the-galway-travel-blog/events-category/live-show/'),
    ('Flirt FM Galway events', 'https://flirtfm.ie/events/'),
    ('Marrow Galway gigs', 'https://www.joinmarrow.ie/gigs-in-galway'),
    ('Dangan House whats on', 'https://galwaygardencentre.ie/dangan-house/'),
    ('Dangan House Tearooms', 'https://galwaygardencentre.ie/tearooms/'),
]

MONTHS = {
    name.lower(): number for number, names in enumerate([
        ('jan', 'january'), ('feb', 'february'), ('mar', 'march'), ('apr', 'april'),
        ('may',), ('jun', 'june'), ('jul', 'july'), ('aug', 'august'),
        ('sep', 'sept', 'september'), ('oct', 'october'), ('nov', 'november'), ('dec', 'december')
    ], 1) for name in names
}
MONTH_PATTERN = r'(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)'
DAY_MONTH_RE = re.compile(rf'(?i)\b(\d{{1,2}})(?!\d)(?:st|nd|rd|th)?\s+{MONTH_PATTERN}(?:\s*,?\s*(\d{{4}}))?')
MONTH_DAY_RE = re.compile(rf'(?i)\b{MONTH_PATTERN}\s+(\d{{1,2}})(?!\d)(?:st|nd|rd|th)?(?:\s*,?\s*(\d{{4}}))?')
# "1 October - 30 November 2026" / "Oct 1 - Nov 30, 2026": the year is written once, at the end.
_SEP = r'\s*[-–]\s*'
RANGE_DM_RE = re.compile(rf'(?i)\b(\d{{1,2}})(?!\d)(?:st|nd|rd|th)?\s+{MONTH_PATTERN}{_SEP}(\d{{1,2}})(?!\d)(?:st|nd|rd|th)?\s+{MONTH_PATTERN}\s*,?\s*(20\d{{2}})')
RANGE_MD_RE = re.compile(rf'(?i)\b{MONTH_PATTERN}\s+(\d{{1,2}})(?!\d)(?:st|nd|rd|th)?{_SEP}{MONTH_PATTERN}\s+(\d{{1,2}})(?!\d)(?:st|nd|rd|th)?\s*,?\s*(20\d{{2}})')
ISO_RE = re.compile(r'\b(20\d{2})-(\d{2})-(\d{2})\b')
WEEKDAYS = {'monday': 0, 'tuesday': 1, 'wednesday': 2, 'thursday': 3, 'friday': 4, 'saturday': 5, 'sunday': 6}


TRUSTED_GALWAY_SOURCES = {
    'this is galway events', 'galway tourism events calendar',
    'discover ireland galway events', 'visit galway events',
    'visit galway live shows', 'flirt fm galway events',
    'marrow galway gigs', 'celtic tales at the crane bar', 'dangan house whats on',
    'dangan house tearooms', 'town hall theatre monthly listings',
}

def _default_local_location(source_name):
    name = (source_name or '').lower()
    if 'crane bar' in name:
        return 'The Crane Bar, Galway'
    if 'dangan house' in name:
        return 'Dangan House, Galway'
    if 'marrow galway gigs' in name:
        return 'Galway City / County (local gigs listing)'
    if 'town hall theatre' in name:
        return 'Galway City (Town Hall Theatre programme)'
    if name in TRUSTED_GALWAY_SOURCES:
        return 'Galway City / County (local calendar)'
    return 'Location unverified'


def _looks_foreign_or_online(title, description, url):
    text = f'{title} {description}'.lower()
    host = urlparse(url).netloc.lower()
    if host.endswith(('.de', '.at', '.ch')):
        return True
    if re.search(r'\b(webinar|online[- ](workshop|seminar|course|event|session|zirkel|fortbildung))\b', text):
        return True
    german_markers = ('veranstaltung', 'fortbildung', 'zirkel', 'mit bettina',
                      'workshop mit', 'für', 'und', 'der', 'die', 'das')
    if sum(1 for marker in german_markers if marker in text) >= 2:
        return True
    return False


def _year_for(month, day, explicit_year=None):
    today = datetime.now(TZ).date()
    year = int(explicit_year) if explicit_year else today.year
    try:
        candidate = date(year, month, day)
    except ValueError:
        return None
    if not explicit_year and candidate < today - timedelta(days=30):
        try:
            candidate = date(year + 1, month, day)
        except ValueError:
            return None
    return candidate


def _extract_dates(text):
    """Extract explicit date mentions; ranges return start/end pairs."""
    found = []
    # Ranges whose start omits the year take the end's year (a start after the end belongs to the year before).
    # Blank them out afterwards so the general pass below cannot re-read the start and roll it into next year.
    for regex, order in ((RANGE_DM_RE, 'dm'), (RANGE_MD_RE, 'md')):
        for match in regex.finditer(text):
            try:
                a, b, c, d, year = match.groups()
                (day1, m1, day2, m2) = (a, b, c, d) if order == 'dm' else (b, a, d, c)
                end = date(int(year), MONTHS[m2.lower()[:3]], int(day2))
                start = date(int(year), MONTHS[m1.lower()[:3]], int(day1))
                if start > end:
                    start = start.replace(year=start.year - 1)
                found.extend([start, end])
            except (ValueError, KeyError):
                continue
        text = regex.sub(lambda m: ' ' * len(m.group(0)), text)
    for match in ISO_RE.finditer(text):
        try:
            found.append(date(int(match.group(1)), int(match.group(2)), int(match.group(3))))
        except ValueError:
            pass
    for regex, kind in ((DAY_MONTH_RE, 'dm'), (MONTH_DAY_RE, 'md')):
        for match in regex.finditer(text):
            try:
                if kind == 'dm':
                    day, month_name, year = match.groups()
                else:
                    month_name, day, year = match.groups()
                month = MONTHS[month_name.lower()[:3]]
                parsed = _year_for(month, int(day), year)
                if parsed:
                    found.append(parsed)
            except (ValueError, KeyError):
                continue
    # Preserve order while removing duplicate parses of the same date.
    result = []
    for item in sorted(found):
        if item not in result:
            result.append(item)
    return result


def _clean_event_title(anchor):
    """Prefer event-specific title metadata over category/date text in a card."""
    title = (anchor.get('title') or '').strip()
    if not title:
        heading = anchor.find(['h1', 'h2', 'h3', 'h4', 'h5'])
        if heading:
            title = clean_html(heading.get_text(' ', strip=True))
    if not title:
        image = anchor.find('img', alt=True)
        if image:
            title = clean_html(image.get('alt', ''))
    if not title:
        title = clean_html(anchor.get_text(' ', strip=True))
    title = re.sub(r'\s+', ' ', title).strip(' |·—-')
    # Some WordPress event cards concatenate title, taxonomy labels and date.
    title = re.split(r'\s+(?:FESTIVAL|MUSIC|FILM|THEATRE|COMEDY|ARTS|FAMILY)\s*,', title, maxsplit=1, flags=re.I)[0]
    title = re.sub(r'\s+(?:FESTIVAL|MUSIC|FILM|THEATRE|COMEDY|ARTS|FAMILY)\s*$', '', title, flags=re.I)
    # Remove a repeated event name copied twice by some card templates.
    repeated = re.search(r'(?i)\b(.{5,90}?)\s+\1\b', title)
    if repeated:
        title = repeated.group(1).strip()
    title = re.sub(r'\s+(?:\d{1,2}\s+)?(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+20\d{2}$', '', title, flags=re.I)
    return title.strip(' |·—-')[:180]


def _explicit_range_dates(text):
    """Return a date range only when the text visibly expresses a range."""
    month = r'(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)'
    patterns = [
        rf'(?i)\b(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:-|–|—|to)\s*(\d{{1,2}})(?:st|nd|rd|th)?\s+({month})(?:\s*,?\s*(20\d{{2}}))?',
        rf'(?i)\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({month})(?:\s*,?\s*(20\d{{2}}))?\s*(?:-|–|—|to)\s*(\d{{1,2}})(?:st|nd|rd|th)?\s+({month})(?:\s*,?\s*(20\d{{2}}))?',
    ]
    for idx, pattern in enumerate(patterns):
        match = re.search(pattern, text)
        if not match:
            continue
        try:
            if idx == 0:
                first, last, month_name, year = match.groups()
                month_num = MONTHS[month_name.lower()[:3]]
                year_num = int(year) if year else datetime.now(TZ).year
                start = date(year_num, month_num, int(first))
                end = date(year_num, month_num, int(last))
            else:
                first, month1, year1, last, month2, year2 = match.groups()
                m1, m2 = MONTHS[month1.lower()[:3]], MONTHS[month2.lower()[:3]]
                y1 = int(year1) if year1 else datetime.now(TZ).year
                y2 = int(year2) if year2 else y1
                start, end = date(y1, m1, int(first)), date(y2, m2, int(last))
            if end >= start and (end - start).days <= 60:
                return [start, end]
        except (ValueError, KeyError):
            continue
    return []


def _extract_time(text):
    # A range such as "7:30 to 9:30 pm" applies the final meridiem to both ends.
    ranged = re.search(r'(?i)\b(1[0-2]|0?[1-9])(?::([0-5]\d))?\s*(?:to|-)\s*(1[0-2]|0?[1-9])(?::([0-5]\d))?\s*(am|pm)\b', text)
    if ranged:
        start_hour = int(ranged.group(1)) % 12
        start_minute = int(ranged.group(2) or 0)
        if ranged.group(5).lower() == 'pm':
            start_hour += 12
        return time(start_hour, start_minute)
    match = re.search(r'(?i)\b(1[0-2]|0?[1-9])(?::([0-5]\d))?\s*(am|pm)\b', text)
    if not match:
        match = re.search(r'\b([01]?\d|2[0-3]):([0-5]\d)\b', text)
        if not match:
            return None
        return time(int(match.group(1)), int(match.group(2)))
    hour = int(match.group(1)) % 12
    minute = int(match.group(2) or 0)
    if match.group(3).lower() == 'pm':
        hour += 12
    return time(hour, minute)


def _occurrence_dates(text):
    """Use one explicit event date, or a visibly expressed multi-day date range.

    Crucially, two unrelated dates elsewhere in a broad calendar container are
    never interpreted as a continuous event range.
    """
    today = datetime.now(TZ).date()
    dates = _explicit_range_dates(text)
    if not dates:
        dates = _extract_dates(text)
        if dates:
            dates = [dates[-1] if len(dates) > 1 else dates[0]]
    if dates:
        start = dates[0]
        end = dates[1] if len(dates) > 1 else dates[0]
        if end < today:
            return []
        start = max(start, today)
        if (end - start).days > 60:
            end = start + timedelta(days=60)
        return [start + timedelta(days=i) for i in range((end - start).days + 1)]

    match = re.search(r'(?i)every\s+((?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)(?:\s*(?:&|and|,)\s*(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))*)', text)
    if match:
        days = [WEEKDAYS[x.lower()] for x in re.findall(r'(?i)monday|tuesday|wednesday|thursday|friday|saturday|sunday', match.group(1))]
        return [today + timedelta(days=offset) for offset in range(14) if (today + timedelta(days=offset)).weekday() in days]
    return []


def _event_from_jsonld(obj, source_name, page_url, now_iso):
    if isinstance(obj, list):
        for child in obj:
            yield from _event_from_jsonld(child, source_name, page_url, now_iso)
        return
    if not isinstance(obj, dict):
        return
    typ = obj.get('@type')
    if isinstance(typ, list):
        is_event = 'Event' in typ
    else:
        is_event = typ in ('Event', 'MusicEvent', 'SportsEvent', 'TheaterEvent', 'Festival')
    if is_event:
        event_status = str(obj.get('eventStatus') or '').lower()
        if 'cancelled' in event_status or 'postponed' in event_status:
            return
        name = clean_html(obj.get('name') or '')
        start_raw = obj.get('startDate')
        if name and start_raw:
            try:
                dt = datetime.fromisoformat(str(start_raw).replace('Z', '+00:00'))
                if dt.tzinfo:
                    dt = dt.astimezone(TZ)
                end_raw = obj.get('endDate')
                end_date = None
                if end_raw:
                    end_dt = datetime.fromisoformat(str(end_raw).replace('Z', '+00:00'))
                    if end_dt.tzinfo:
                        end_dt = end_dt.astimezone(TZ)
                    end_date = end_dt.date()
                loc = obj.get('location') or {}
                if isinstance(loc, list):
                    loc = loc[0] if loc else {}
                address = loc.get('address') or {} if isinstance(loc, dict) else {}
                if isinstance(address, str):
                    location = address
                else:
                    location = ', '.join(str(x) for x in (loc.get('name') if isinstance(loc, dict) else '', address.get('addressLocality'), address.get('addressRegion')) if x)
                offers = obj.get('offers') or {}
                if isinstance(offers, list):
                    offers = offers[0] if offers else {}
                url = obj.get('url') or offers.get('url') or page_url
                desc = clean_html(obj.get('description') or '')[:1200]
                event_url = urljoin(page_url, url)
                if _looks_foreign_or_online(name, desc, event_url):
                    return
                yield _make_event(name, desc, event_url, source_name,
                                  location or _default_local_location(source_name), dt, now_iso, end_date)
            except (ValueError, TypeError):
                pass
    for value in obj.values():
        if isinstance(value, (dict, list)):
            yield from _event_from_jsonld(value, source_name, page_url, now_iso)


def _make_event(title, description, url, source, location, event_dt, now_iso, end_date=None, recurrence=None, occurrence_dates=None):
    date_key = event_dt.date().isoformat()
    end_key = end_date.isoformat() if end_date and end_date != event_dt.date() else None
    fingerprint = hashlib.sha256((title.lower().strip() + '|' + date_key + '|' + urlparse(url).netloc).encode()).hexdigest()
    return {
        'fingerprint': fingerprint, 'title': title[:220], 'description': description[:1200],
        'url': url, 'source': source, 'location': location or 'Location unverified',
        'venue': location if location and 'unverified' not in location.lower() and 'calendar' not in location.lower() else None,
        'category': category_for(title + ' ' + description),
        'event_date': event_dt.isoformat() if event_dt.time() != time(0, 0) else date_key,
        'event_end_date': end_key,
        'recurrence': recurrence,
        'occurrence_dates': occurrence_dates or None,
        'sale_date': None, 'published_at': None,
        'first_seen': now_iso, 'last_seen': now_iso,
        'raw_date_text': date_key + (f' to {end_key}' if end_key else ''),
    }


def _card_events(soup, source_name, page_url, now_iso):
    results = []
    seen = set()
    for anchor in soup.find_all('a', href=True):
        href = urljoin(page_url, anchor['href'])
        parsed_path = urlparse(href).path.lower()
        # Taxonomy/category links are not event detail pages. This was the source
        # of titles such as "Galway Film Fleadh 2027 FESTIVAL, FILM ...".
        if any(part in parsed_path for part in ('/events-type/', '/events-category/', '/category/', '/tag/')):
            continue
        if href.startswith(('mailto:', 'tel:', 'javascript:')) or not href.startswith(('http://', 'https://')):
            continue
        title = _clean_event_title(anchor)
        if len(title) < 5 or title.lower() in {'read more', 'learn more', 'find out more', 'book now', 'more info', 'click here', 'events', 'what’s on', "what's on"}:
            continue

        card = None
        card_text = ''
        node = anchor
        # Stay close to the event card. Climbing to a whole listing section can
        # accidentally borrow a neighbouring event's date.
        for _ in range(4):
            if node.parent is None:
                break
            node = node.parent
            candidate_text = clean_html(node.get_text(' ', strip=True))
            if len(candidate_text) > len(title) + 8 and len(candidate_text) < 900 and (_extract_dates(candidate_text) or re.search(r'(?i)every\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)', candidate_text)):
                card = node
                card_text = candidate_text
                break
        if card is None:
            continue
        if _looks_foreign_or_online(title, card_text, href):
            continue

        # A date in the event link/title is stronger than dates in its card.
        # Explicit multi-day ranges become ONE event record, not one per day.
        anchor_dates = _extract_dates(clean_html(' '.join((anchor.get('title') or '', anchor.get_text(' ', strip=True)))))
        explicit_range = _explicit_range_dates(card_text)
        recurrence_match = re.search(
            r'(?i)\bevery\s+((?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)(?:\s*(?:&|and|,)\s*(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))*)',
            card_text,
        )
        occurrences = [anchor_dates[-1]] if anchor_dates else _occurrence_dates(card_text)
        if not occurrences:
            continue
        description = card_text.replace(clean_html(anchor.get_text(' ', strip=True)), '', 1).strip()[:700]
        location = _default_local_location(source_name)
        loc_match = re.search(r'(?i)([A-Z][A-Za-z’\- ]{2,55},\s*(?:Co\.?\s*)?Galway(?:,\s*Ireland)?)', card_text)
        if loc_match:
            location = loc_match.group(1)
        elif 'connemara' in card_text.lower():
            location = 'Connemara, County Galway'
        elif 'loughrea' in card_text.lower():
            location = 'Loughrea, County Galway'
        elif 'oranmore' in card_text.lower():
            location = 'Oranmore, County Galway'
        valid = [d for d in occurrences if datetime.now(TZ).date() <= d <= datetime.now(TZ).date() + timedelta(days=365)]
        if not valid:
            continue
        event_time = _extract_time(card_text)
        start_day = explicit_range[0] if explicit_range else valid[0]
        end_day = explicit_range[1] if explicit_range else None
        recurrence = ('Every ' + recurrence_match.group(1).strip().title()) if recurrence_match else None
        # Recurring listings are represented once, with the verified upcoming
        # occurrence dates retained for display/selection.
        if recurrence:
            start_day = valid[0]
            end_day = None
        event_dt = datetime.combine(start_day, event_time or time(0, 0), tzinfo=TZ)
        event = _make_event(
            title, description, href, source_name, location, event_dt, now_iso,
            end_day, recurrence=recurrence,
            occurrence_dates=[d.isoformat() for d in valid] if recurrence else None,
        )
        if event['fingerprint'] not in seen:
            seen.add(event['fingerprint'])
            results.append(event)
    return results



def _flirtfm_events(soup, page_url, now_iso):
    """Parse Flirt FM's day-grouped Galway events calendar."""
    results = []
    date_re = re.compile(
        r'(?i)\b(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s+'
        r'(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(20\d{2})'
    )
    current_day = None
    seen = set()
    # Flirt FM groups event cards beneath weekday/date headings. Keep the
    # current date while walking headings in document order.
    for heading in soup.find_all(['h1', 'h2', 'h3', 'h4', 'h5', 'h6']):
        heading_text = clean_html(heading.get_text(' ', strip=True))
        date_match = date_re.search(heading_text)
        if date_match:
            try:
                _, day_num, month_name, year = date_match.groups()
                current_day = date(int(year), MONTHS[month_name.lower()], int(day_num))
            except (ValueError, KeyError):
                current_day = None
            continue
        title = heading_text
        if not current_day or len(title) < 5 or len(title) > 180:
            continue
        if title.lower() in {'read more', 'add to my calendar', 'galway events guide'}:
            continue

        card = None
        node = heading
        for _ in range(5):
            if node is None:
                break
            text = clean_html(node.get_text(' ', strip=True))
            if len(title) < len(text) <= 1800 and re.search(r'\b\d{1,2}:\d{2}\b', text):
                card = node
                break
            node = node.parent
        if card is None:
            continue
        card_text = clean_html(card.get_text(' ', strip=True))
        if _looks_foreign_or_online(title, card_text, page_url):
            continue
        if current_day < datetime.now(TZ).date() or current_day > datetime.now(TZ).date() + timedelta(days=120):
            continue
        event_time = _extract_time(card_text)
        event_dt = datetime.combine(current_day, event_time or time(0, 0), tzinfo=TZ)
        location = 'Galway City / County (Flirt FM local listing)'
        venue_match = re.search(r'@\s*([^|/]+?)(?:\s+//|$)', title)
        if venue_match:
            venue = venue_match.group(1).strip(' -')
            if venue and len(venue) < 65:
                location = f'{venue}, Galway'
        href = page_url
        for anchor in card.find_all('a', href=True):
            candidate = urljoin(page_url, anchor['href'])
            if candidate.startswith(('https://', 'http://')) and 'calendar' not in candidate.lower():
                href = candidate
                break
        key = (title.lower(), current_day.isoformat())
        if key in seen:
            continue
        seen.add(key)
        description = card_text.replace(title, '', 1)[:500]
        results.append(_make_event(title, description, href, 'Flirt FM Galway events',
                                   location, event_dt, now_iso))
    return results


def fetch_page(source_name, url):
    now_iso = datetime.now(TZ).isoformat()
    response = None
    for attempt in range(3):
        try:
            response = requests.get(url, timeout=25, headers={'User-Agent': 'Mozilla/5.0 (compatible; GalwayEventsBriefing/3.0)'})
            response.raise_for_status()
            break
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 2:
                raise
            _time.sleep(2 * (attempt + 1))
    soup = BeautifulSoup(response.text, 'html.parser')
    results = []
    for script in soup.find_all('script', type='application/ld+json'):
        try:
            payload = json.loads(script.string or script.get_text())
            results.extend(_event_from_jsonld(payload, source_name, url, now_iso))
        except (json.JSONDecodeError, TypeError):
            continue
    # Card extraction supplements JSON-LD; exact fingerprint dedupes both paths.
    results.extend(_card_events(soup, source_name, url, now_iso))
    if source_name == 'Flirt FM Galway events':
        results.extend(_flirtfm_events(soup, url, now_iso))
    unique = {}
    for event in results:
        unique[event['fingerprint']] = event
    return list(unique.values())


def fetch_all():
    all_events = []
    pages = list(PAGES)
    for source_name, url in pages:
        try:
            events = fetch_page(source_name, url)
            all_events.extend(events)
            logging.info('Web event source %s: %d dated occurrences', source_name, len(events))
        except Exception:
            logging.exception('Web event source failed: %s', source_name)
    unique = {}
    for event in all_events:
        # Keep the best local-source copy if the same event appears on several calendars.
        key = (event.get('title', '').strip().lower(), str(event.get('event_date', ''))[:10])
        existing = unique.get(key)
        if existing is None or _source_rank(event.get('source')) > _source_rank(existing.get('source')):
            unique[key] = event
    logging.info('Local calendar deduplication: %d -> %d dated occurrences',
                 len(all_events), len(unique))
    return list(unique.values())


def _source_rank(source):
    source = (source or '').lower()
    if 'town hall theatre' in source or 'visit galway' in source or 'flirt fm' in source or 'marrow' in source:
        return 10
    if 'dangan house' in source or 'crane bar' in source:
        return 10
    if 'galway tourism' in source:
        return 9
    if 'this is galway' in source:
        return 8
    return 5
