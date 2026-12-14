#!/usr/bin/env python3
import logging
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
from ai_editor import analyse, fallback_editorial, _is_bad_event, _is_local_event, _is_galway_announcement_lead, _is_national_ticket_lead

BASE = Path(__file__).parent
(BASE / 'logs').mkdir(exist_ok=True)
logging.basicConfig(
    filename=BASE / 'logs' / 'events.log', level=logging.INFO,
    format='%(asctime)s %(levelname)s %(message)s',
)


def _event_in_week(event, week_start, week_end):
    raw = event.get('event_date')
    if not raw:
        return False
    try:
        dt = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        if dt.tzinfo:
            dt = dt.astimezone(config.TZ)
        return week_start <= dt.date() <= week_end
    except (ValueError, TypeError):
        return False


def run():
    logging.info('Starting Galway events scan')
    conn = connect()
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
            logging.info("Web event calendars: %d items", len(web_items))
        except Exception:
            logging.exception("Web event calendar discovery failed")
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

        # The AI sees recent discovery leads plus all upcoming dated events and ticket-sale records, so advance announcements remain eligible for months.
        all_recent = [dict(row) for row in candidate_events(conn, days=60)]
        before_quality_filter = len(all_recent)
        all_recent = [event for event in all_recent if not _is_bad_event(event)]
        logging.info(
            "Editorial discovery quality gate: database_candidates=%d retained=%d rejected=%d",
            before_quality_filter, len(all_recent), before_quality_filter - len(all_recent)
        )
        now = datetime.now(config.TZ)
        # The weekly email always covers Monday-Sunday. On a Monday run,
        # start today; if manually run later in the week, preview next Monday.
        days_until_monday = (-now.date().weekday()) % 7
        week_start = now.date() + timedelta(days=days_until_monday)
        week_end = week_start + timedelta(days=6)
        this_week = [
            e for e in all_recent
            if _event_in_week(e, week_start, week_end) and _is_local_event(e)
        ]
        logging.info(
            "Weekly planner window: %s to %s",
            week_start.isoformat(), week_end.isoformat()
        )
        # Keep the most recent discoveries and structured event listings. De-duplicate
        # exact title matches across news feeds while retaining Ticketmaster records.
        candidates = []
        seen_titles = set()
        for event in all_recent:
            title_key = ' '.join((event.get('title') or '').lower().split())
            event_day_key = str(event.get('event_date') or '')[:10]
            dedupe_key = title_key + '|' + event_day_key
            source_name = str(event.get('source') or '').lower()
            if title_key and dedupe_key in seen_titles and not source_name.startswith('ticketmaster'):
                continue
            if title_key:
                seen_titles.add(dedupe_key)
            candidates.append(event)
        # Preserve fresh announcement leads before filling the pool with dated
        # calendar events; otherwise 80 upcoming listings can crowd all news leads out.
        announcement_leads = [e for e in candidates if _is_galway_announcement_lead(e) or _is_national_ticket_lead(e)]
        routine_candidates = [e for e in candidates if e not in announcement_leads]
        announcement_leads.sort(key=lambda e: (e.get('published_at') or e.get('first_seen') or ''), reverse=True)
        routine_candidates.sort(key=lambda e: (bool(e.get('event_date')), e.get('first_seen') or ''), reverse=True)
        reserve = min(len(announcement_leads), max(20, config.MAX_AI_CANDIDATES // 3))
        candidates = announcement_leads[:reserve] + routine_candidates[:max(0, config.MAX_AI_CANDIDATES - reserve)]

        forecasts = all_forecasts()
        opportunities = weekend_opportunities(forecasts)
        golf = search_weekend_golf(forecasts)
        logging.info("Weekend golf: courses=%d pages_checked=%d verified_two_ball_slots=%d", golf.get("courses_checked", 0), golf.get("pages_checked", 0), golf.get("verified_slots", 0))
        ai_enabled = bool(config.AI_API_KEY)
        try:
            editorial = analyse(candidates, forecasts, opportunities, golf.get("results", []))
            if editorial is None:
                logging.warning(
                    "AI editorial unavailable: provider=%s has no usable API configuration; using fallback",
                    config.AI_PROVIDER
                )
                editorial = fallback_editorial(candidates, this_week)
                ai_enabled = False
            else:
                ai_enabled = True
        except Exception as exc:
            error_text = str(exc)
            if '413' in error_text or 'Request too large' in error_text or 'TPM' in error_text:
                logging.error(
                    'AI provider %s rejected an oversized prompt; compacted-input limits are active only if '
                    'the AI context compacted log appears. Details: %s',
                    config.AI_PROVIDER, error_text
                )
                logging.exception('AI editorial analysis failed due to provider request-size limit')
            elif exc.__class__.__name__ == 'RateLimitError':
                logging.error(
                    'AI provider %s rate-limited or out of quota; sending fallback digest: %s',
                    config.AI_PROVIDER, exc
                )
            else:
                logging.exception('AI editorial analysis failed; using conservative fallback')
            editorial = fallback_editorial(candidates, this_week)
            ai_enabled = False

        should_send = bool(candidates or opportunities or golf.get("enabled") or config.SEND_EMPTY_DIGEST)
        if should_send:
            html = render_email(editorial, candidates, forecasts, opportunities, golf=golf, ai_enabled=ai_enabled)
            subject = f"The Galway Briefing — {now.strftime('%a %d %b')}"
            send_email(subject, html)
            logging.info('Digest sent: candidates=%d, verified Galway this-week=%d, AI=%s, provider=%s', len(candidates), len(this_week), ai_enabled, config.AI_PROVIDER)
        else:
            logging.info('No useful discoveries; email suppressed')
    finally:
        conn.close()


if __name__ == '__main__':
    run()
