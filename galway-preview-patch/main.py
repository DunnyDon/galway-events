#!/usr/bin/env python3
import logging
import argparse
from datetime import datetime, timedelta
from pathlib import Path

import config
from database import connect, upsert_event, candidate_events
from emailer import render_email, send_email
from sources.rss import fetch_feed
from sources.ticketmaster import fetch_events as fetch_ticketmaster
from sources.web_events import fetch_all as fetch_web_events
from weather import all_forecasts, weekend_opportunities
from golf import search_weekend_golf
from ai_editor import analyse, fallback_editorial, _is_bad_event
from event_identity import canonicalize_events

BASE = Path(__file__).parent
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


def run(send=True):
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
        try:
            tm_items = fetch_ticketmaster(config.TICKETMASTER_API_KEY)
            discovered.extend(tm_items)
            logging.info('Ticketmaster integration: %d events', len(tm_items))
        except Exception:
            logging.exception('Ticketmaster source failed')

        for event in discovered:
            try:
                upsert_event(conn, event)
            except Exception:
                logging.exception('Could not save event: %s', event.get('title'))
        conn.commit()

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

        forecasts = all_forecasts()
        opportunities = weekend_opportunities(forecasts)
        golf = search_weekend_golf(forecasts)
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

        should_send = bool(candidates or opportunities or golf.get('enabled') or config.SEND_EMPTY_DIGEST)
        if should_send:
            html = render_email(editorial, candidates, forecasts, opportunities, golf=golf, ai_enabled=ai_enabled)
            subject = f"The Galway Briefing — {now.strftime('%a %d %b')}"
            if send:
                send_email(subject, html)
                logging.info(
                    'Digest sent: raw_discoveries=%d canonical_candidates=%d week_events=%d AI=%s provider=%s',
                    len(discovered), len(candidates), len(this_week), ai_enabled, config.AI_PROVIDER,
                )
            else:
                preview_dir = BASE / 'previews'
                preview_dir.mkdir(exist_ok=True)
                preview_path = preview_dir / 'latest-preview.html'
                preview_path.write_text(html, encoding='utf-8')
                logging.info(
                    'PREVIEW ONLY: email not sent; HTML saved to %s; raw_discoveries=%d canonical_candidates=%d week_events=%d AI=%s provider=%s',
                    preview_path, len(discovered), len(candidates), len(this_week), ai_enabled, config.AI_PROVIDER,
                )
                print(f'PREVIEW ONLY — no email sent. HTML: {preview_path}')
        else:
            logging.info('No useful discoveries; email suppressed')
    finally:
        conn.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Galway Events Briefing')
    parser.add_argument('--preview', action='store_true', help='collect and render without sending email')
    args = parser.parse_args()
    run(send=not args.preview)
