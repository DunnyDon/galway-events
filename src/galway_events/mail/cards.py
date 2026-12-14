"""Event cards and sections."""

from datetime import datetime

from galway_events.mail.common import _display_place, _format_date, _safe


def _event_card(pick, event):
    title = _safe(event.get('title') or 'Untitled event')
    url = _safe(event.get('url') or '')
    link = f'<a href="{url}" style="color:#1456a0;text-decoration:none;font-weight:700">{title}</a>' if url.startswith(('https://', 'http://')) else f'<strong>{title}</strong>'
    when = _format_date(event.get('event_date'))
    end_date = event.get('event_end_date')
    if end_date and str(end_date)[:10] != str(event.get('event_date') or '')[:10]:
        when += ' – ' + _format_date(end_date)
    if event.get('recurrence'):
        occurrence_dates = event.get('occurrence_dates') or []
        if isinstance(occurrence_dates, str):
            try:
                import json
                occurrence_dates = json.loads(occurrence_dates)
            except (ValueError, TypeError):
                occurrence_dates = []
        if len(occurrence_dates) > 1:
            date_labels = []
            for value in occurrence_dates[:4]:
                try:
                    date_labels.append(datetime.fromisoformat(str(value)[:10]).strftime('%a %d %b'))
                except (ValueError, TypeError):
                    continue
            dates_label = ', '.join(_safe(x) for x in date_labels)
            when = _safe(event.get('recurrence')) + (' · ' + dates_label if dates_label else '')
        else:
            when = _safe(event.get('recurrence')) + ' · ' + when
    if not event.get('event_date') and event.get('published_at'):
        when = 'Announcement published ' + _format_date(event.get('published_at'))
    place = _display_place(event)
    summary = _safe(pick.get('summary'))
    reason = _safe(pick.get('why_pick'))
    status = pick.get('status')
    caveat = '<span style="color:#9a5b00;font-size:11px"> · announcement; check details</span>' if status == 'announcement_lead' else ''
    return f'''<div style="padding:9px 0;border-bottom:1px solid #edf0f3">
      <div style="font-size:14px;line-height:1.35">{link}</div>
      <div style="color:#536273;font-size:11px;margin:3px 0">{_safe(when)} · {place}{caveat}</div>
      <div style="font-size:12px;line-height:1.4;margin-top:4px">{summary}</div>
      <div style="color:#64748b;font-size:11px;margin-top:3px">{reason}</div>
    </div>'''


def _section(title, subtitle, picks, lookup, empty_text=None):
    if not picks and not empty_text:
        return ''
    body = ''.join(_event_card(p, lookup[p['candidate_id']]) for p in picks if p.get('candidate_id') in lookup)
    if not body:
        body = f'<p style="color:#64748b;font-size:12px;margin:7px 0 0">{_safe(empty_text or "No strong recommendations found.")}</p>'
    return f'<section style="margin:20px 0"><h2 style="font-size:17px;margin:0 0 2px;color:#172b4d">{_safe(title)}</h2><div style="font-size:11px;color:#718096">{_safe(subtitle)}</div>{body}</section>'
