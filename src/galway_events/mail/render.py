"""Assembles the full email."""

from datetime import datetime, timedelta

from galway_events.config import TZ
from galway_events.sources.sport import SPORT_SOURCE
from galway_events.ideas import load_ideas
from galway_events.weather import city_days
from galway_events.mail.cards import _section
from galway_events.mail.common import _safe
from galway_events.mail.planner import _daily_planner, _tv_soon_block
from galway_events.mail.sections import _golf_block, _ongoing_block, _sport_block, _weather_block
from galway_events.mail.tickets import _ticket_alerts_block


def render_email(editorial, candidates, forecasts, opportunities, golf=None, ai_enabled=True, films=None, ideas=None, listing_first_seen=None):
    now = datetime.now(TZ)
    today = now.strftime('%A %d %B %Y')
    days_until_monday = (-now.date().weekday()) % 7
    week_start = now.date() + timedelta(days=days_until_monday)
    week_end = week_start + timedelta(days=6)
    week_label = f"Week of Monday {week_start.strftime('%d %B')} – Sunday {week_end.strftime('%d %B %Y')}"
    lookup = {str(e.get('fingerprint')): e for e in candidates}
    picks = editorial or {}
    ideas = load_ideas() if ideas is None else ideas
    sport_events = [e for e in candidates if e.get('source') == SPORT_SOURCE]
    planned = {str(p.get('candidate_id')) for d in picks.get('daily_schedule', []) for p in d.get('picks', [])}
    ongoing = _ongoing_block(candidates, week_start, week_end, exclude=planned)
    sections = [
        _daily_planner(picks.get('daily_schedule', []), lookup, city_days(forecasts or []), films, ideas, sport_events, has_ongoing=bool(ongoing)),
        ongoing,
        _tv_soon_block(ideas, now.date()),
        _sport_block(candidates, now.date(), week_end),
        _section('Newly announced in Galway', 'Genuinely new local event announcements with a verified publication date', picks.get('new_announcements', []), lookup, 'No credible new Galway announcement passed the checks this run.'),
        _section('Ireland-wide events', 'Selected concerts, comedy, sport and festivals outside Galway', picks.get('national_events', []), lookup, 'No standout Ireland-wide event listing passed the checks this run.'),
        _section('New national event announcements', 'Recent Irish event and tour news; these are leads, not confirmed event listings or sale alerts', picks.get('national_announcements', []), lookup, 'No credible national event announcement passed the checks this run.'),
        _ticket_alerts_block(candidates, first_seen=listing_first_seen),
        _weather_block(forecasts, opportunities),
        _golf_block(golf),
    ]
    intro = _safe(picks.get('intro') or 'Your Galway week, curated day by day.')
    ai_note = '' if ai_enabled else '<p style="background:#fff7e6;padding:8px;border-radius:6px;font-size:11px;color:#7a4b00">AI curation was unavailable for this run. This email uses the conservative Python fallback; check the Pi log for the provider error.</p>'
    footer = '<p style="font-size:10px;color:#8390a0;border-top:1px solid #e8edf2;padding-top:10px">Event details and booking availability can change. Confirm with the organiser or course before travelling or paying.</p>'
    return f'''<!doctype html><html><body style="margin:0;background:#f2f5f8;font-family:Arial,Helvetica,sans-serif;color:#243247">
      <div style="max-width:680px;margin:0 auto;padding:16px 10px"><div style="background:#ffffff;border-radius:12px;padding:20px 22px;box-shadow:0 2px 10px rgba(20,40,70,.06)">
      <div style="font-size:10px;letter-spacing:1.3px;text-transform:uppercase;color:#62748a">Your local events editor</div>
      <h1 style="font-size:24px;margin:5px 0;color:#142b4a">The Galway Briefing</h1>
      <div style="font-size:11px;color:#718096">{_safe(today)} · {_safe(week_label)} · Galway & Ireland</div>
      <p style="font-size:13px;line-height:1.45;margin:14px 0 3px">{intro}</p>{ai_note}
      {''.join(sections)}{footer}</div></div></body></html>'''
