"""Ticket sale alerts."""

import re
from datetime import datetime

from galway_events.config import TZ
from galway_events.mail.common import _display_place, _format_date, _safe


def _parse_sale_datetime(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if dt.year < 2000:  # Ticketmaster's "always on sale" placeholder
            return None
        return dt.astimezone(TZ) if dt.tzinfo else dt.replace(tzinfo=TZ)
    except (ValueError, TypeError):
        return None


def _is_galway(event):
    return 'galway' in f"{event.get('venue') or ''} {event.get('location') or ''}".lower()


def ticket_alert_groups(candidates, now=None, recent_days=7, ahead_days=21):
    """Sales that opened in the last `recent_days` or open within `ahead_days`, grouped per act and sale time
    (a ten-date tour is one row). Only sale dates present in official Ticketmaster records are used."""
    now = now or datetime.now(TZ)
    groups = {}
    for event in candidates:
        if 'ticketmaster' not in str(event.get('source') or '').lower() or not str(event.get('url') or '').startswith(('https://', 'http://')):
            continue
        shows = [d for d in [str(event.get('event_date') or '')[:10]] if d]
        if shows and shows[0] < now.date().isoformat():
            continue
        for kind, when, name in (('presale', _parse_sale_datetime(event.get('presale_date')), event.get('presale_name') or 'Presale'),
                                 ('general', _parse_sale_datetime(event.get('general_sale_date') or event.get('sale_date')), 'General sale')):
            if not when:
                continue
            days = (when - now).total_seconds() / 86400
            if not -recent_days <= days <= ahead_days:
                continue
            key = (re.sub(r'[^a-z0-9]+', '', str(event.get('title') or '').lower()), kind, when.isoformat())
            group = groups.setdefault(key, {'kind': kind, 'name': name, 'when': when, 'events': []})
            group['events'].append(event)
    def rank(g):
        when_key = g['when'].timestamp() if g['when'] >= now else -g['when'].timestamp()
        return (not any(_is_galway(e) for e in g['events']),   # Galway first
                g['when'] < now,                                # opening soon before already open
                -len(g['events']),                              # tours and multi-night runs before one-off shows
                when_key)
    return sorted(groups.values(), key=rank)


def _ticket_alerts_block(candidates, now=None):
    now = now or datetime.now(TZ)
    groups = ticket_alert_groups(candidates, now)
    heading = '<h2 style="font-size:17px;margin:0 0 2px;color:#172b4d">🎟 Tickets: on sale now and coming up</h2>'
    sub = '<div style="font-size:11px;color:#718096">Sale dates from official Ticketmaster records: sales that opened in the last week and ones opening in the next three</div>'
    if not groups:
        return f'<section style="margin:20px 0">{heading}{sub}<p style="font-size:12px;color:#64748b">No notable sale openings found for the coming weeks.</p></section>'
    rows = []
    galway = [g for g in groups if any(_is_galway(e) for e in g['events'])][:7]
    elsewhere = [g for g in groups if g not in galway and not any(_is_galway(e) for e in g['events'])][:5]
    for group in galway + elsewhere:
        events = sorted(group['events'], key=lambda e: str(e.get('event_date') or ''))
        first = events[0]
        title = _safe(first.get('title') or 'Untitled event')
        title_link = f'<a href="{_safe(first.get("url"))}" style="color:#1456a0;text-decoration:none;font-weight:700">{title}</a>'
        when = group['when']
        opened = when < now
        label = 'General sale' if group['kind'] == 'general' else group['name']
        status = (f'<strong>{_safe(label)} opened</strong> {_safe(when.strftime("%a %d %b, %H:%M"))}' if opened
                  else f'<strong>{_safe(label)} opens</strong> {_safe(when.strftime("%a %d %b, %H:%M"))}')
        venues = list(dict.fromkeys(_display_place(e).split(',')[0].strip() for e in events))
        shows = f'{len(events)} shows' if len(events) > 1 else '1 show'
        dates = sorted({str(e.get('event_date') or '')[:10] for e in events if e.get('event_date')})
        def with_year(day):
            text = _format_date(day)
            return f'{text} {day[:4]}' if day[:4] != str(now.year) else text
        span = _safe(with_year(dates[0])) + (f' – {_safe(with_year(dates[-1]))}' if len(dates) > 1 else '') if dates else ''
        flag = '📍 ' if any(_is_galway(e) for e in events) else ''
        price = f' · {_safe(first.get("ticket_price"))}' if first.get('ticket_price') else ''
        rows.append(f'''<div style="padding:8px 0;border-bottom:1px solid #edf0f3">
          <div style="font-size:14px;line-height:1.35">{flag}{title_link}</div>
          <div style="font-size:12px;line-height:1.5">{status} · {shows}: {_safe(", ".join(venues[:3]))} · {span}{price}</div></div>''')
    return f'<section style="margin:20px 0">{heading}{sub}{"".join(rows)}</section>'
