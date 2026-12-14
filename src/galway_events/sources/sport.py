"""Fixtures for the teams the briefing follows.

Tracked: Salthill-Knocknacarra and other Galway club GAA, Galway senior hurling and football,
Galway United, Connacht Rugby (men and women) and Ireland Rugby (men and women).

These are structured fixture records read from official or specialist pages, shown in their
own email section rather than selected by the AI, so a tracked fixture cannot be dropped.
"""
import logging
import re
from datetime import date, datetime, time, timedelta
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from galway_events.config import TZ
from galway_events.sources.web_events import _make_event

SPORT_SOURCE = 'Sport fixtures'
HEADERS = {'User-Agent': 'Mozilla/5.0 (compatible; GalwayEventsBriefing/3.0)'}
MONTHS = {m: i for i, m in enumerate(
    ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'], 1)}
IRFU_LISTS = (('Ireland Men', 'https://www.irishrugby.ie/fixture/list/91'),
              ('Ireland Women', 'https://www.irishrugby.ie/fixture/list/106'))
CONNACHT_ROOT = 'https://www.connachtrugby.ie/'
CONNACHT_PAGES = (('Connacht Rugby', 'https://www.connachtrugby.ie/fixtures/'),
                  ('Connacht Rugby Women', 'https://www.connachtrugby.ie/womens-fixtures/'))
HOGANSTAND_URL = 'https://www.hoganstand.com/galway/Fixtures'
GALWAY_UNITED_URL = 'https://galwayunitedfc.ie/fixtures'


def _get(url):
    response = requests.get(url, timeout=25, headers=HEADERS)
    response.raise_for_status()
    return BeautifulSoup(response.text, 'html.parser')


def _resolve_date(day, month, today):
    """Year-less dates ("Sat 14th Nov") belong to the next occurrence, allowing recent past."""
    year = today.year
    try:
        resolved = date(year, month, day)
        if resolved < today - timedelta(days=60):
            resolved = date(year + 1, month, day)
    except ValueError:
        return None
    return resolved


def _month_number(text):
    return MONTHS.get(str(text).strip().lower()[:3])


def _start(day, hour_minute, tz=TZ):
    hour, minute = hour_minute if hour_minute else (0, 0)
    return datetime.combine(day, time(hour, minute), tzinfo=tz)


def _sport_event(title, description, url, venue, start, now_iso):
    event = _make_event(title, description, url, SPORT_SOURCE, venue, start, now_iso)
    event['category'] = 'Sport'
    return event


def _clock(text):
    """'20:10' -> (20, 10); '3.15pm' -> (15, 15); '1pm' -> (13, 0)."""
    text = str(text or '').strip().lower()
    match = re.search(r'(\d{1,2})(?:[.:](\d{2}))?\s*(am|pm)?', text)
    if not match:
        return None
    hour, minute, meridiem = int(match.group(1)), int(match.group(2) or 0), match.group(3)
    if meridiem == 'pm' and hour < 12:
        hour += 12
    if meridiem == 'am' and hour == 12:
        hour = 0
    return (hour, minute) if hour < 24 and minute < 60 else None


def parse_irish_rugby(soup, today, now_iso):
    events = []
    for card in soup.select('.m-fixture--fixture'):
        teams = [e.get_text(strip=True) for e in card.select('.m-fixture__team-name')]
        date_node = card.select_one('.m-fixture__date')
        date_text = date_node.get_text(' ', strip=True) if date_node else ''
        numeric = re.search(r'(\d{1,2})/(\d{1,2})/(\d{4})', date_text)
        worded = re.search(r'(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3})', date_text)
        try:
            if numeric:
                day = date(int(numeric.group(3)), int(numeric.group(2)), int(numeric.group(1)))
            elif worded and _month_number(worded.group(2)):
                day = _resolve_date(int(worded.group(1)), _month_number(worded.group(2)), today)
            else:
                continue
        except ValueError:
            continue
        if len(teams) != 2 or not day or day < today:
            continue
        time_match = re.search(r'\b(\d{2}:\d{2})\b', card.get_text(' ', strip=True))
        competition_node = card.select_one('.m-fixture__competition')
        venue_node = card.select_one('.m-fixture__venue')
        competition = competition_node.get_text(strip=True) if competition_node else ''
        venue = venue_node.get_text(strip=True) if venue_node else 'Venue to be confirmed'
        link = next((a['href'] for a in card.find_all('a', href=True) if '/fixture/view/' in a['href']), IRFU_LISTS[0][1])
        description = f'{competition} at {venue}.' if competition else f'At {venue}.'
        events.append(_sport_event(f'{teams[0]} vs {teams[1]}', description, link, venue,
                                   _start(day, _clock(time_match.group(1)) if time_match else None), now_iso))
    return events


def parse_connacht_rugby(soup, label, page_url, today, now_iso):
    events = []
    for card in soup.select('.fixture-container'):
        opponent = next((e['title'] for e in card.select('[title]') if e.get('title') and 'connacht' not in e['title'].lower()), '')
        grounds = (card.select_one('.game-grounds') or card).get_text(strip=True).lower()
        date_text = (card.select_one('.game-date') or card).get_text(' ', strip=True)
        date_match = re.search(r'(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})', date_text)
        if not opponent or not date_match or not _month_number(date_match.group(2)):
            continue
        day = date(int(date_match.group(3)), _month_number(date_match.group(2)), int(date_match.group(1)))
        if day < today:
            continue
        location = (card.select_one('.game-location') or card).get_text(strip=True)
        clock = _clock((card.select_one('.game-time') or card).get_text(strip=True))
        title = f'{label} vs {opponent}' if 'home' in grounds else f'{opponent} vs {label}'
        anchor = card.find('a', href=True)
        link = urljoin(CONNACHT_ROOT, anchor['href']) if anchor else page_url
        events.append(_sport_event(title, f'{grounds.capitalize() or "Fixture"} at {location}.', link, location,
                                   _start(day, clock), now_iso))
    return events


_TIME_TAIL = re.compile(r'^(.*?),?\s*(\d{1,2}(?:[.:]\d{2})?\s*[ap]m)\s*(?:-\s*(.+))?$', re.I)


def parse_hoganstand(soup, today, now_iso, keep=lambda line: 'galway' in line.lower() or 'salthill' in line.lower()):
    """GAA fixtures grouped under "Saturday 14 November" headings; keeps Galway-related lines."""
    events = []
    current_day = None
    competition = ''
    heading = next((h for h in soup.find_all(['h1', 'h2']) if h.get_text(strip=True).lower() == 'fixtures'), None)
    if not heading:
        return events
    for paragraph in heading.find_next_siblings('p'):
        bold = paragraph.find('strong')
        if bold and re.match(r'^[A-Za-z]+day\s+\d{1,2}\s+[A-Za-z]+$', bold.get_text(strip=True)):
            parts = bold.get_text(strip=True).split()
            current_day = _resolve_date(int(parts[1]), _month_number(parts[2]) or 0, today) if _month_number(parts[2]) else None
        for br in paragraph.find_all('br'):
            br.replace_with('\n')
        lines = [' '.join(x.split()) for x in paragraph.get_text('').split('\n') if x.strip()]
        for line in lines:
            if ' v ' not in line:
                competition = line if not re.match(r'^[A-Za-z]+day\s+\d', line) else competition
                continue
            if not current_day or current_day < today or not keep(line):
                continue
            home, away = [x.strip(' ,') for x in line.split(' v ', 1)]
            if ')' in away:
                cut = away.index(')') + 1
                team_b, tail = away[:cut], away[cut:].lstrip(', ')
            else:
                team_b, _, tail = away.partition(',')
                tail = tail.strip()
            tail_match = _TIME_TAIL.match(tail)
            venue = (tail_match.group(1).strip(' ,') if tail_match else tail) or 'Venue to be confirmed'
            if 'tbc' in venue.lower():
                venue = 'Venue to be confirmed'
            clock = _clock(tail_match.group(2)) if tail_match else None
            broadcaster = tail_match.group(3) if tail_match and tail_match.group(3) else ''
            description = f'{competition}.' + (f' Live on {broadcaster.strip()}.' if broadcaster else '')
            title = f'{home} v {team_b}'
            events.append(_sport_event(title, description, HOGANSTAND_URL, venue, _start(current_day, clock), now_iso))
    return events


def parse_galway_united(soup, today, now_iso):
    """Upcoming rows only: a row with a score is a result. Layout of future rows is unverified
    (the season had ended when this was written), so rows that don't parse are skipped."""
    events = []
    for row in soup.select('.fixture__row'):
        text = re.sub(r'\s+', ' ', row.get_text(' ', strip=True))
        if re.search(r'\b\d+\s*-\s*\d+\b', text):
            continue
        names = [e.get_text(strip=True) for e in row.select('.text-block-9') if e.get_text(strip=True)]
        month_day = re.search(r'\b([A-Z][a-z]{2,4})\s+(\d{1,2})(?:st|nd|rd|th)\b', text)
        if len(names) < 2 or not month_day or not _month_number(month_day.group(1)):
            continue
        day = _resolve_date(int(month_day.group(2)), _month_number(month_day.group(1)), today)
        if not day or day < today:
            continue
        clock_match = re.search(r'\b(\d{1,2}[:.]\d{2})\b', text)
        events.append(_sport_event(f'{names[0].title()} v {names[1].title()}', 'Galway United fixture.', GALWAY_UNITED_URL,
                                   'Eamonn Deacy Park, Galway' if 'galway united' in names[0].lower() else '',
                                   _start(day, _clock(clock_match.group(1)) if clock_match else None), now_iso))
    return events


def fetch_sport(today=None):
    today = today or datetime.now(TZ).date()
    now_iso = datetime.now(TZ).isoformat()
    jobs = [(f'{label} (irishrugby.ie)', lambda l=label, u=url: parse_irish_rugby(_get(u), today, now_iso)) for label, url in IRFU_LISTS]
    jobs += [(f'{label} (connachtrugby.ie)', lambda l=label, u=url: parse_connacht_rugby(_get(u), l, u, today, now_iso)) for label, url in CONNACHT_PAGES]
    jobs += [('Galway GAA (hoganstand.com)', lambda: parse_hoganstand(_get(HOGANSTAND_URL), today, now_iso)),
             ('Galway United', lambda: parse_galway_united(_get(GALWAY_UNITED_URL), today, now_iso))]
    events = []
    for label, job in jobs:
        try:
            found = job()
            logging.info('Sport source %s: %d upcoming fixtures', label, len(found))
            events.extend(found)
        except Exception:
            logging.exception('Sport source failed: %s', label)
    return list({e['fingerprint']: e for e in events}.values())
