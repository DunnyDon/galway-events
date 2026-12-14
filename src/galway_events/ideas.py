"""Varied wet-day suggestions and TV highlights.

A wet day gets one idea, chosen from what is actually available that day and rotated by date so
consecutive days and weeks differ: live sport or a TV event, the day's own best indoor event, a
film at the cinema, or an indoor attraction from indoor_ideas.json.
"""
import json
import re
from datetime import date, timedelta
from pathlib import Path

from galway_events import config

IDEAS_FILE = config.HOME / 'indoor_ideas.json'
INDOOR_TERMS = ('theatre', 'black box', 'town hall', 'cinema', 'pálás', 'palas', 'museum', 'gallery', 'arts centre', 'church',
                'cathedral', 'hotel', 'wine bar', 'crane bar', 'róisín dubh', 'roisin dubh', 'monroe', 'screeney', 'electric',
                'club', 'hall', 'arena', 'library', 'pub', ' bar')
OUTDOOR_TERMS = ('square', 'park', 'beach', 'pier', 'stadium', 'pitch', 'trail', 'market', 'prom', 'quay', 'harbour', 'walk', 'island')


def load_ideas():
    try:
        return json.loads(IDEAS_FILE.read_text(encoding='utf-8'))
    except (FileNotFoundError, ValueError):
        return {}


def tv_for_day(day_iso, ideas, sport_events):
    """TV highlights on a date: configured entries plus tracked fixtures that name a broadcaster."""
    items = []
    for entry in (ideas or {}).get('tv', []):
        if entry.get('date') == day_iso:
            items.append({'title': entry['title'], 'where': ' '.join(x for x in (entry.get('channel'), entry.get('time')) if x),
                          'url': entry.get('url') or ''})
    for event in sport_events or []:
        live = re.search(r'Live on ([^.]+)\.', str(event.get('description') or ''))
        if live and str(event.get('event_date') or '')[:10] == day_iso:
            items.append({'title': event.get('title') or '', 'where': f'live on {live.group(1).strip()}', 'url': event.get('url') or ''})
    return items


def upcoming_tv(ideas, today, days=21):
    horizon = today + timedelta(days=days)
    found = []
    for entry in (ideas or {}).get('tv', []):
        try:
            when = date.fromisoformat(str(entry.get('date')))
        except (TypeError, ValueError):
            continue
        if today <= when <= horizon:
            found.append({**entry, 'when': when})
    return sorted(found, key=lambda e: e['when'])


def is_indoor(event):
    text = f"{event.get('venue') or ''} {event.get('location') or ''} {event.get('title') or ''}".lower()
    return any(t in text for t in INDOOR_TERMS) and not any(t in text for t in OUTDOOR_TERMS)


def choose_wet_day_idea(day_iso, picks_events, films, tv, attractions):
    """Return {'kind': 'tv'|'indoor'|'cinema'|'attraction', ...} or None."""
    if tv:
        return {'kind': 'tv', 'items': tv[:2]}
    ordinal = date.fromisoformat(day_iso).toordinal()
    options = []
    indoor = [e for e in picks_events or [] if is_indoor(e)]
    if indoor:
        options.append({'kind': 'indoor', 'event': indoor[0]})
    if films:
        ordered = sorted(films, key=lambda f: not f.get('new'))
        options.append({'kind': 'cinema', 'films': [ordered[(ordinal * 2 + k) % len(ordered)] for k in range(2)]})
    if attractions:
        options.append({'kind': 'attraction', 'item': attractions[ordinal % len(attractions)]})
    return options[ordinal % len(options)] if options else None
