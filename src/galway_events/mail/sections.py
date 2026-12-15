"""Weather, golf, sport and ongoing-attraction sections."""

from datetime import date, datetime

from galway_events.editorial.classify import _candidate_score, _is_local_event, _is_noise_title
from galway_events.mail.cards import _event_card
from galway_events.sources.sport import SPORT_SOURCE
from galway_events.weather import next_weekend_dates
from galway_events.mail.common import _format_date, _safe


def _weather_block(forecasts, opportunities):
    target_dates = next_weekend_dates()
    city = next((f for f in forecasts if f.get('location') == 'Galway City'), None)
    weekend_days = []
    if city and not city.get('error'):
        for day in city.get('days', []):
            try:
                d = datetime.fromisoformat(day['date']).date()
            except (KeyError, ValueError):
                continue
            if d in target_dates:
                weekend_days.append(day)
    cells = []
    for day in weekend_days[:2]:
        dt = datetime.fromisoformat(day['date'])
        rain = day.get('rain_probability')
        wind = day.get('wind_kmh')
        cells.append(f'''<td style="padding:8px 10px;background:#f4f7fa;border-radius:7px;width:50%">
          <strong style="font-size:12px">{_safe(dt.strftime('%A'))}</strong><br>
          <span style="font-size:19px;font-weight:700">{_safe(day.get('max'))}°</span>
          <span style="font-size:11px;color:#536273"> · rain {_safe(rain)}% · wind {_safe(wind)} km/h</span></td>''')
    forecast_html = '<table role="presentation" style="width:100%;border-spacing:5px"><tr>' + ''.join(cells) + '</tr></table>' if cells else '<p style="font-size:12px;color:#64748b">Weekend forecast unavailable.</p>'
    recs = []
    for item in opportunities[:2]:
        try:
            dt = datetime.fromisoformat(item['date']).strftime('%a')
        except (KeyError, ValueError):
            dt = ''
        recs.append(f'<li style="margin:3px 0"><strong>{_safe(item["activity"])}</strong> · {_safe(item["location"])} ({dt}) — {item["score"]}/100</li>')
    rec_html = '<ul style="padding-left:18px;margin:5px 0;font-size:12px">' + ''.join(recs) + '</ul>' if recs else ''
    # Do not render model-generated weather claims; the forecast table is authoritative.
    note = ''
    safety = '<p style="font-size:10px;color:#718096;margin:5px 0 0">Planning guide only; check official mountain, marine and ferry advice.</p>'
    return f'''<section style="margin:19px 0"><h2 style="font-size:17px;margin:0 0 2px;color:#172b4d">🌦 Weekend weather & outdoor ideas</h2>
      <div style="font-size:11px;color:#718096">Galway City forecast · outdoor suggestions use local conditions where available</div>
      {forecast_html}{note}{rec_html}{safety}</section>'''


def _golf_block(golf):
    if not golf:
        return ''
    verified = []
    for result in golf.get('results', []):
        for slot in result.get('slots', []):
            if isinstance(slot, dict) and slot.get('players') == 2 and slot.get('time') and slot.get('price_eur') is not None:
                verified.append((result, slot))
    if not verified:
        checked = int(golf.get('pages_checked') or 0)
        courses = int(golf.get('courses_checked') or 0)
        if checked:
            note = f'Checked {checked} club tee sheets across {courses} Galway-area clubs; none had a time with two free places.'
        else:
            note = f'Attempted {courses} Galway-area visitor booking portals but could not read a tee sheet.'
        if any(x.get('status') == 'manual_booking_only' for x in golf.get('results', [])):
            note += ' Some clubs only publish a booking page, so book those directly.'
        note += ' No time or green fee is shown unless both are explicitly verified for two golfers.'
        links = []
        for result in golf.get('results', []):
            url = result.get('booking_url')
            if not url:
                continue
            label = _safe(result.get('course') or 'Golf club')
            status = _safe(result.get('status') or 'not checked').replace('_', ' ')
            links.append(f'<li style="margin:3px 0;font-size:12px"><strong>{label}</strong> — {status} · <a href="{_safe(url)}">visitor booking page</a></li>')
        links_html = '<ul style="padding-left:18px;margin:7px 0">' + ''.join(links) + '</ul>' if links else ''
        return f'''<section style="margin:19px 0">
          <h2 style="font-size:17px;margin:0 0 2px;color:#172b4d">⛳ Weekend two-ball tee-time search</h2>
          <p style="font-size:12px;color:#64748b;margin:5px 0">{_safe(note)}</p>{links_html}
        </section>'''
    rows = []
    days = [r for r in golf.get('results', []) if any(isinstance(x, dict) and x.get('players') == 2 and x.get('time') and x.get('price_eur') is not None for x in r.get('slots', []))]
    for result in sorted(days, key=lambda r: (r.get('date') or '', -(r.get('weather_score') if r.get('weather_score') is not None else -1), r.get('course') or '')):
        slots = sorted((x for x in result['slots'] if x.get('players') == 2 and x.get('time') and x.get('price_eur') is not None), key=lambda x: x['time'])
        try:
            from datetime import date
            day_label = date.fromisoformat(result['date']).strftime('%A %d %b')
        except (KeyError, ValueError):
            day_label = result.get('date', '')
        cheapest = min(float(x['price_eur']) for x in slots)
        sample = ', '.join(x['time'] for x in slots[:6]) + (' …' if len(slots) > 6 else '')
        rows.append(f'''<li style="margin:5px 0;font-size:12px"><strong>{_safe(result.get('course'))}</strong> · {_safe(day_label)} · {len(slots)} two-ball times ({_safe(sample)}) · from €{cheapest:.2f} pp / €{cheapest*2:.2f} for two · <a href="{_safe(result.get('booking_url'))}">book</a> · weather {result.get('weather_score') if result.get('weather_score') is not None else 'n/a'}/100</li>''')
    return f'''<section style="margin:19px 0"><h2 style="font-size:17px;margin:0 0 2px;color:#172b4d">⛳ Verified two-ball tee times</h2><div style="font-size:11px;color:#718096">Clubs with verified two-player availability, by day</div><ul style="padding-left:18px">{"".join(rows)}</ul><p style="font-size:10px;color:#718096">Times and two-player rates were read from public booking data at {_safe(days[0]['slots'][0].get('verified_at'))}; recheck before payment.</p></section>'''


def _sport_block(candidates, start, end):
    """Tracked-team fixtures from today to the end of the briefing week, straight from source records."""
    fixtures = [e for e in candidates if e.get('source') == SPORT_SOURCE and start.isoformat() <= str(e.get('event_date') or '')[:10] <= end.isoformat()]
    heading = '<h2 style="font-size:17px;margin:0 0 2px;color:#172b4d">🏟 Sport: Galway teams and Ireland</h2>'
    sub = '<div style="font-size:11px;color:#718096">Salthill-Knocknacarra and Galway GAA, Galway United, Connacht Rugby, Ireland Rugby (men and women)</div>'
    if not fixtures:
        return f'<section style="margin:19px 0">{heading}{sub}<p style="font-size:12px;color:#64748b">No fixtures found for these teams this week.</p></section>'
    rows = []
    for event in sorted(fixtures, key=lambda e: str(e.get('event_date'))):
        venue = _safe(event.get('venue') or event.get('location') or '')
        extra = _safe(event.get('description') or '')
        link = _safe(event.get('url') or '')
        title = _safe(event.get('title') or '')
        title_html = f'<a href="{link}" style="color:#1456a0;text-decoration:none;font-weight:700">{title}</a>' if link.startswith(('https://', 'http://')) else f'<strong>{title}</strong>'
        rows.append(f'<li style="margin:6px 0;font-size:12px">{_safe(_format_date(event.get("event_date")))} · {title_html}<div style="color:#536273">{venue} · {extra}</div></li>')
    return f'<section style="margin:19px 0">{heading}{sub}<ul style="padding-left:18px">{"".join(rows)}</ul></section>'


ONGOING_LIMIT = 4
ONGOING_MIN_DAYS = 5  # shorter runs (a two-night concert) belong on their own day


def ongoing_events(candidates, week_start, week_end, exclude=()):
    """Local events that run across the week (an ice rink, a market, an exhibition): not a plan for one day, but worth a line when days are quiet."""
    first, last = week_start.isoformat(), week_end.isoformat()
    found = []
    for e in candidates:
        start, end = str(e.get('event_date') or '')[:10], str(e.get('event_end_date') or '')[:10]
        if not (start and end and start <= last and end >= first) or e.get('recurrence'):
            continue
        if (date.fromisoformat(end) - date.fromisoformat(start)).days < ONGOING_MIN_DAYS:
            continue
        if str(e.get('fingerprint')) in exclude or not str(e.get('url') or '').startswith(('https://', 'http://')):
            continue
        if _is_local_event(e) and not _is_noise_title(e) and _candidate_score(e) >= 5:
            found.append(e)
    found.sort(key=lambda e: (-_candidate_score(e), str(e.get('title') or '')))
    return found[:ONGOING_LIMIT]


def _ongoing_block(candidates, week_start, week_end, exclude=()):
    events = ongoing_events(candidates, week_start, week_end, exclude)
    if not events:
        return ''
    cards = ''.join(_event_card({'summary': ' '.join(str(e.get('description') or '').split())[:160], 'why_pick': ''}, e) for e in events)
    return ('<section style="margin:19px 0"><h2 style="font-size:17px;margin:0 0 2px;color:#172b4d">🎡 Ongoing this week</h2>'
            f'<div style="font-size:11px;color:#718096">Running across the week rather than on one day; check opening times</div>{cards}</section>')
