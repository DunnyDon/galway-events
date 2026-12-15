import argparse
import logging
from datetime import datetime, timedelta

from galway_events import config
from galway_events.database import connect, upsert_event, candidate_events, recent_featured, record_featured
from galway_events.mail import render_email, send_email
from galway_events.sources.rss import fetch_feed
from galway_events.sources.ticketmaster import fetch_events as fetch_ticketmaster
from galway_events.sources.national_discovery import fetch_national_events
from galway_events.sources.web_events import fetch_all as fetch_web_events
from galway_events.sources.cinema import fetch_now_playing
from galway_events.sources.local_series import (
    SERIES_SOURCE,
    ST_NICHOLAS_SOURCE,
    SHERIDANS_SOURCE,
    FEVER_SOURCE,
    fetch_local_series,
)
from galway_events.sources.venues import THT_SOURCE, UNI_SOURCE
from galway_events.sources.sport import fetch_sport
from galway_events.sources.advertiser import fetch_advertiser
from galway_events.sources.venues import fetch_tht, fetch_university
from galway_events.weather import all_forecasts, weekend_opportunities
from galway_events.golf import search_weekend_golf
from galway_events.editorial import analyse, fallback_editorial, featured_series_keys, series_key
from galway_events.editorial.classify import _is_bad_event
from galway_events.event_identity import canonicalize_events

BASE = config.HOME


def _setup_logging():
    (BASE / 'logs').mkdir(exist_ok=True)
    logging.basicConfig(
        filename=BASE / 'logs' / 'events.log', level=logging.INFO,
        format='%(asctime)s %(levelname)s %(message)s',
    )


def _as_date(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if dt.tzinfo:
            dt = dt.astimezone(config.TZ)
        return dt.date()
    except (ValueError, TypeError):
        return None


def _event_in_week(event, week_start, week_end):
    start = _as_date(event.get('event_date'))
    end = _as_date(event.get('event_end_date')) or start
    return bool(start and end and start <= week_end and end >= week_start)


def run(send_message=False):
    logging.info('Starting Galway events scan')
    conn = connect()  # performs additive schema migrations; never resets existing data
    discovered = []
    try:
        for name, url in config.RSS_FEEDS.items():
            try:
                items = fetch_feed(name, url)
                discovered.extend(items)
                logging.info('RSS %s: %d items', name, len(items))
            except Exception:
                logging.exception('RSS source failed: %s', name)
        try:
            web_items = fetch_web_events()
            discovered.extend(web_items)
            logging.info('Web event calendars: %d canonical listings before global merge', len(web_items))
        except Exception:
            logging.exception('Web event calendar discovery failed')
        for label, fetch in (('Galway Advertiser', fetch_advertiser), ('Town Hall Theatre', fetch_tht), ('University of Galway', fetch_university)):
            try:
                venue_items = fetch()
                discovered.extend(venue_items)
                logging.info('Venue calendar %s: %d dated listings', label, len(venue_items))
            except Exception:
                logging.exception('Venue calendar failed: %s', label)
        try:
            sport_items = fetch_sport()
            discovered.extend(sport_items)
            logging.info('Tracked-team sport fixtures: %d upcoming', len(sport_items))
        except Exception:
            logging.exception('Sport fixtures discovery failed')
        try:
            series_items = fetch_local_series()
            discovered.extend(series_items)
            logging.info('Local series (recurring + Fever Candlelight): %d dated occurrences', len(series_items))
        except Exception:
            logging.exception('Local series discovery failed')
        try:
            national_items = fetch_national_events()
            discovered.extend(national_items)
            logging.info('National structured event pages: %d records', len(national_items))
        except Exception:
            logging.exception('National structured event discovery failed')
        try:
            tm_items = fetch_ticketmaster(config.TICKETMASTER_API_KEY)
            discovered.extend(tm_items)
            logging.info('Ticketmaster integration: %d events', len(tm_items))
        except Exception:
            logging.exception('Ticketmaster source failed')

        # Curated recurring events are regenerated every run; drop old copies so a removed or
        # superseded entry (for example a fallback) cannot linger in the database.
        conn.execute('DELETE FROM events WHERE source = ?', (SERIES_SOURCE,))
        # Official calendars are authoritative: when one returned listings this run, rows it listed on
        # earlier runs (a rescheduled or retitled concert) must not linger beside the fresh ones. Fever is
        # only a fallback for St Nicholas', so its rows go whenever the official calendar answered.
        returned = {e.get('source') for e in discovered}
        replaced = [src for src in (ST_NICHOLAS_SOURCE, SHERIDANS_SOURCE, THT_SOURCE, UNI_SOURCE) if src in returned]
        if ST_NICHOLAS_SOURCE in returned:
            replaced.append(FEVER_SOURCE)
        for src in replaced:
            conn.execute('DELETE FROM events WHERE source = ?', (src,))
        for event in discovered:
            try:
                upsert_event(conn, event)
            except Exception:
                logging.exception('Could not save event: %s', event.get('title'))
        conn.commit()
        from galway_events.database import quarantine_bad_legacy_events
        quarantined = quarantine_bad_legacy_events(conn)
        if quarantined:
            logging.warning('Quarantined %d deterministic junk legacy records (rows retained)', quarantined)

        stored = [dict(row) for row in candidate_events(conn, days=60)]
        quality = [event for event in stored if not _is_bad_event(event)]
        candidates = canonicalize_events(quality)
        logging.info(
            'Global event identity: stored=%d quality_pass=%d canonical=%d merged=%d',
            len(stored), len(quality), len(candidates), len(quality) - len(candidates),
        )

        now = datetime.now(config.TZ)
        # Weekly email covers Monday-Sunday. A manual run after Monday previews
        # the following Monday; a Monday run starts today.
        days_until_monday = (-now.date().weekday()) % 7
        week_start = now.date() + timedelta(days=days_until_monday)
        week_end = week_start + timedelta(days=6)
        this_week = [e for e in candidates if _event_in_week(e, week_start, week_end)]
        logging.info('Weekly planner window: %s to %s', week_start.isoformat(), week_end.isoformat())

        # Recurring events already suggested in recent sent briefings must earn their place again.
        recent = recent_featured(conn, week_start)
        for event in candidates:
            if series_key(event) in recent:
                event['recently_featured'] = True
        logging.info('Recurring series featured in the last 3 briefings: %d', len(recent))

        forecasts = all_forecasts()
        opportunities = weekend_opportunities(forecasts)
        golf = search_weekend_golf(forecasts)
        try:
            films = fetch_now_playing()
        except Exception:
            logging.exception('Cinema listings failed; no rainy-day film suggestions this run')
            films = []
        logging.info(
            'Weekend golf: courses=%d pages_checked=%d verified_two_ball_slots=%d',
            golf.get('courses_checked', 0), golf.get('pages_checked', 0), golf.get('verified_slots', 0),
        )

        ai_enabled = False
        try:
            # One bounded editorial request for the globally deduplicated week.
            editorial = analyse(candidates, forecasts, opportunities, golf_results=golf.get('results'))
            ai_enabled = editorial is not None
            if editorial is None:
                logging.warning('AI editorial unavailable; using conservative date-only fallback')
                editorial = fallback_editorial(candidates, this_week)
        except Exception:
            logging.exception('AI editorial failed; using conservative date-only fallback')
            editorial = fallback_editorial(candidates, this_week)

        should_render = bool(candidates or opportunities or golf.get('enabled') or config.SEND_EMPTY_DIGEST)
        if should_render:
            html = render_email(editorial, candidates, forecasts, opportunities, golf=golf, ai_enabled=ai_enabled, films=films)
            subject = f"The Galway Briefing — {now.strftime('%a %d %b')}"
            if send_message:
                send_email(subject, html)
                record_featured(conn, featured_series_keys(editorial, candidates), week_start)  # only real sends count
                logging.info(
                    'Digest sent: raw_discoveries=%d canonical_candidates=%d week_events=%d AI=%s provider=%s',
                    len(discovered), len(candidates), len(this_week), ai_enabled, config.AI_PROVIDER,
                )
            else:
                preview_path = BASE / 'output' / 'galway-briefing-preview.html'
                preview_path.parent.mkdir(parents=True, exist_ok=True)
                preview_path.write_text(html, encoding='utf-8')
                print(f'Preview saved: {preview_path}')
                print(f'Subject: {subject}')
                print(f'Discoveries: {len(discovered)} | candidates: {len(candidates)} | week events: {len(this_week)} | AI: {ai_enabled}')
                logging.info('Preview generated at %s; email not sent', preview_path)
        else:
            logging.info('No useful discoveries; email suppressed')
    finally:
        conn.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Build the Galway weekly events briefing')
    parser.add_argument('--send', action='store_true', help='Send the briefing email (default: save preview only)')
    args = parser.parse_args(argv)
    _setup_logging()
    run(send_message=args.send)


if __name__ == '__main__':
    main()
