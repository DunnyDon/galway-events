"""Small HTML helpers shared by the email sections."""

from html import escape, unescape
from datetime import datetime

from galway_events.config import TZ


def _safe(value):
    # Sources (Ticketmaster, RSS) sometimes store text already entity-encoded; decode first so it isn't escaped twice.
    return escape(unescape(str(value or '')), quote=True)


def _format_date(value):
    if not value:
        return 'Date to be confirmed'
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if dt.tzinfo:
            dt = dt.astimezone(TZ)
        has_time = ('T' in str(value) or ' ' in str(value)) and (dt.hour or dt.minute)
        return dt.strftime('%a %d %b · %H:%M') if has_time else dt.strftime('%a %d %b')
    except ValueError:
        return str(value)[:40]


def _display_place(event):
    location = str(event.get('location') or '').strip()
    venue = str(event.get('venue') or '').strip()
    if venue and location and venue.lower() not in location.lower():
        return _safe(f'{venue} · {location}')
    return _safe(location or venue or 'Location to be confirmed')


def _link(url, text):
    url = _safe(url or '')
    text = _safe(text)
    return f'<a href="{url}" style="color:#1456a0;text-decoration:none">{text}</a>' if url.startswith(('https://', 'http://')) else text


def _idea_box(inner):
    return f'<div style="font-size:12px;color:#2b5d8a;background:#eef5fb;border-radius:6px;padding:6px 8px;margin:6px 0 2px">{inner}</div>'
