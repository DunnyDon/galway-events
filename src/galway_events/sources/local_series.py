"""Local events with no reliable public calendar feed.

- St Nicholas' Collegiate Church (stnicholas.ie/events): a WordPress "Events Calendar" site
  that blocks plain HTTP clients but renders in a browser and publishes schema.org Event
  data for every session. Read with Playwright for the current and next month.
- Fever's Galway Candlelight pages: fallback for the same church if its own site cannot be
  read. Fever exposes only one session date per concert page.
- Sheridans Cheesemongers' events collection (wine and cheese tastings with real dates, prices and
  seats), read with Playwright. Their site rate-limits plain HTTP clients.
- local_series.json: a small, hand-maintained list of known weekly events, expanded
  into dated occurrences so they cannot silently vanish when a scrape fails.
"""
import json
import logging
import re
import time
from html import unescape
from datetime import datetime, timedelta
from pathlib import Path

import requests

from galway_events import config
from galway_events.config import TZ
from galway_events.sources.web_events import _make_event

ST_NICHOLAS_URL = 'https://stnicholas.ie/events/'
ST_NICHOLAS_SOURCE = "St Nicholas' Collegiate Church events"
SHERIDANS_URL = 'https://sheridanscheesemongers.com/collections/events'
SHERIDANS_SOURCE = 'Sheridans Cheesemongers events'
FEVER_CITY_URL = 'https://feverup.com/en/galway/candlelight'
FEVER_SOURCE = 'Fever Candlelight Galway'
SERIES_SOURCE = 'Local recurring events'
SERIES_FILE = config.HOME / 'local_series.json'
HEADERS = {'User-Agent': 'Mozilla/5.0 (compatible; GalwayEventsBriefing/3.0)'}


def _find_event_ld(html):
    for match in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S):
        try:
            data = json.loads(match.group(1))
        except ValueError:
            continue
        for item in data if isinstance(data, list) else [data]:
            if isinstance(item, dict) and item.get('@type') == 'Event' and item.get('startDate'):
                return item
    return None


def parse_fever_plan(html, plan_url, now_iso):
    """Return one event dict from a Fever plan page, or None if not a dated Galway Candlelight concert."""
    ld = _find_event_ld(html)
    if not ld:
        return None
    name = str(ld.get('name') or '').strip()
    location = ld.get('location') or {}
    locality = ((location.get('address') or {}).get('addressLocality') or '') if isinstance(location, dict) else ''
    if 'candlelight' not in name.lower() or 'galway' not in locality.lower():
        return None
    try:
        start = datetime.fromisoformat(str(ld['startDate']).replace('Z', '+00:00')).astimezone(TZ)
    except ValueError:
        return None
    meta = re.search(r'name="description" content="([^"]+?) is hosting', html)
    venue = (meta.group(1) if meta else "St Nicholas' Collegiate Church").replace('Saint ', "St ")
    offers = ld.get('offers') or {}
    if isinstance(offers, list):
        offers = offers[0] if offers else {}
    price = f"from €{offers['price']}" if isinstance(offers, dict) and offers.get('price') else ''
    description = re.sub(r'\s+', ' ', str(ld.get('description') or ''))[:400]
    if price:
        description = f'{description} Tickets {price}.'
    title = f'{name} at {venue}'
    return _make_event(title, description, plan_url, FEVER_SOURCE, f'{venue}, Galway', start, now_iso)


def fetch_fever_candlelight(max_plans=15, delay=1.0):
    now_iso = datetime.now(TZ).isoformat()
    response = requests.get(FEVER_CITY_URL, timeout=25, headers=HEADERS)
    response.raise_for_status()
    plan_urls = list(dict.fromkeys(re.findall(r'https://feverup\.com/m/\d+', response.text)))[:max_plans]
    events = []
    for url in plan_urls:
        try:
            page = requests.get(url, timeout=25, headers=HEADERS)
            page.raise_for_status()
            event = parse_fever_plan(page.text, url, now_iso)
            if event:
                events.append(event)
        except Exception as exc:
            logging.warning('Fever plan failed %s: %s', url, type(exc).__name__)
        time.sleep(delay)
    return events


def parse_st_nicholas(html, now_iso):
    """Dated events from the Events Calendar JSON-LD on a rendered stnicholas.ie page."""
    events = []
    for match in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S):
        try:
            data = json.loads(match.group(1))
        except ValueError:
            continue
        for item in data if isinstance(data, list) else [data]:
            if not isinstance(item, dict) or item.get('@type') != 'Event' or not item.get('startDate'):
                continue
            try:
                start = datetime.fromisoformat(str(item['startDate']).replace('Z', '+00:00')).astimezone(TZ)
            except ValueError:
                continue
            title = unescape(str(item.get('name') or '')).strip()
            if not title or not item.get('url'):
                continue
            description = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', unescape(str(item.get('description') or ''))))[:400]
            end = None
            if item.get('endDate'):
                try:
                    end = datetime.fromisoformat(str(item['endDate']).replace('Z', '+00:00')).astimezone(TZ).date()
                except ValueError:
                    pass
            events.append(_make_event(f"{title} at St Nicholas' Collegiate Church", description, item['url'],
                                      ST_NICHOLAS_SOURCE, "St Nicholas' Collegiate Church, Galway", start, now_iso,
                                      end_date=end if end and end != start.date() else None))
    return events


def fetch_st_nicholas(months=2, timeout_ms=40000):
    """Render the current and next month of stnicholas.ie/events with Playwright."""
    from playwright.sync_api import sync_playwright
    now = datetime.now(TZ)
    urls = [ST_NICHOLAS_URL]
    nxt = (now.replace(day=1) + timedelta(days=32)).replace(day=1)
    for i in range(1, months):
        urls.append(f"{ST_NICHOLAS_URL}month/{nxt.year}-{nxt.month:02d}/")
        nxt = (nxt + timedelta(days=32)).replace(day=1)
    unique = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            for url in urls:
                page = browser.new_page()
                try:
                    page.goto(url, wait_until='networkidle', timeout=timeout_ms)
                    for event in parse_st_nicholas(page.content(), now.isoformat()):
                        unique[event['fingerprint']] = event
                except Exception as exc:
                    logging.warning("St Nicholas page failed %s: %s", url, type(exc).__name__)
                finally:
                    page.close()
        finally:
            browser.close()
    return list(unique.values())


def parse_sheridans_event(heading, text, url, now_iso):
    """One Sheridans event product page: labelled Date / Time / Location lines. Returns None if not an
    in-person Galway event."""
    lines = [x.strip() for x in text.split('\n') if x.strip()]

    def after(label):
        for i, line in enumerate(lines):
            if line.lower() == label and i + 1 < len(lines):
                return lines[i + 1]
        return ''

    date_match = re.search(r'(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})', after('date'))
    time_match = re.search(r'(\d{1,2})[.:](\d{2})\s*([AP]M)', after('time'), re.I)
    place = after('location')
    if not date_match or 'galway' not in place.lower() or re.search(r'virtual|online', f'{heading} {place}', re.I):
        return None
    month = {m: i for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'], 1)}.get(date_match.group(2)[:3].lower())
    if not month:
        return None
    hour, minute = (int(time_match.group(1)), int(time_match.group(2))) if time_match else (19, 30)
    if time_match and time_match.group(3).upper() == 'PM' and hour < 12:
        hour += 12
    start = datetime(int(date_match.group(3)), month, int(date_match.group(1)), hour, minute, tzinfo=TZ)
    about = ''
    for i, line in enumerate(lines):
        if line.lower() == 'about this event' and i + 2 < len(lines):
            about = lines[i + 2]
            break
    price = re.search(r'€\s?[\d.,]+', text)
    seats = re.search(r'(?:only\s+)?(\d+)\s+seats?\s+(?:remaining|left)|sold out', text, re.I)
    parts = [about[:260], f'Tickets {price.group(0).replace(",00", "")}.' if price else '', (seats.group(0).capitalize() + '.') if seats else '']
    title = re.sub(r'^galway wine bar\s*[-–:]\s*', '', heading.strip(), flags=re.I)
    event = _make_event(f'Sheridans Wine Bar: {title}', ' '.join(x for x in parts if x), url, SHERIDANS_SOURCE,
                        'Sheridans Wine Bar, Churchyard Street, Galway', start, now_iso)
    event['category'] = 'Food & drink'
    return event


def fetch_sheridans(max_pages=14, delay=1.5, timeout_ms=45000):
    from playwright.sync_api import sync_playwright
    now_iso = datetime.now(TZ).isoformat()
    events = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.goto(SHERIDANS_URL, wait_until='domcontentloaded', timeout=timeout_ms)
            page.wait_for_timeout(2500)
            hrefs = page.evaluate("() => [...new Set([...document.querySelectorAll('a[href*=\"/products/\"]')].map(a => a.getAttribute('href').split('?')[0]))]")
            page.close()
            for href in hrefs[:max_pages]:
                url = 'https://sheridanscheesemongers.com' + href
                detail = browser.new_page()
                try:
                    detail.goto(url, wait_until='domcontentloaded', timeout=timeout_ms)
                    detail.wait_for_timeout(1500)
                    heading = detail.inner_text('h1') if detail.query_selector('h1') else ''
                    event = parse_sheridans_event(heading, detail.inner_text('body'), url, now_iso)
                    if event:
                        events.append(event)
                except Exception as exc:
                    logging.warning('Sheridans page failed %s: %s', href, type(exc).__name__)
                finally:
                    detail.close()
                time.sleep(delay)
        finally:
            browser.close()
    return events


def expand_series(config, today=None, fallbacks=()):
    """`fallbacks`: names of live sources that failed; entries with a matching `fallback_for` are included."""
    today = today or datetime.now(TZ).date()
    now_iso = datetime.now(TZ).isoformat()
    horizon = int(config.get('horizon_days', 21))
    events = []
    for entry in config.get('series', []):
        if entry.get('fallback_for') and entry['fallback_for'] not in fallbacks:
            continue
        hour, minute = (int(x) for x in str(entry.get('time', '00:00')).split(':'))
        for offset in range(horizon + 1):
            day = today + timedelta(days=offset)
            if day.weekday() != int(entry['weekday']):
                continue
            if entry.get('until') and day > datetime.strptime(entry['until'], '%Y-%m-%d').date():
                continue
            start = datetime(day.year, day.month, day.day, hour, minute, tzinfo=TZ)
            event = _make_event(entry['title'], entry.get('description', ''), entry['url'], SERIES_SOURCE,
                                entry.get('venue'), start, now_iso, recurrence='Weekly')
            if entry.get('category'):
                event['category'] = entry['category']
            events.append(event)
    return events


def fetch_local_series():
    events = []
    failed = set()
    try:
        sheridans = fetch_sheridans()
        logging.info('Sheridans Cheesemongers events: %d in-person Galway events', len(sheridans))
        events.extend(sheridans)
        if not sheridans:
            failed.add('sheridans')
    except Exception:
        logging.exception('Sheridans events source failed')
        failed.add('sheridans')
    try:
        events.extend(expand_series(json.loads(SERIES_FILE.read_text(encoding='utf-8')), fallbacks=failed))
    except FileNotFoundError:
        logging.warning('No local_series.json found; skipping curated recurring events')
    except Exception:
        logging.exception('Could not read local_series.json')
    church = []
    try:
        church = fetch_st_nicholas()
        logging.info("St Nicholas' Collegiate Church: %d dated events", len(church))
    except Exception:
        logging.exception("St Nicholas' events source failed")
    if church:
        events.extend(church)
    else:
        try:
            fever = fetch_fever_candlelight()
            logging.info('Fever Candlelight Galway (fallback): %d dated concerts', len(fever))
            events.extend(fever)
        except Exception:
            logging.exception('Fever Candlelight source failed')
    return events
