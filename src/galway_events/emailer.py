import re
import smtplib
from email.message import EmailMessage
from html import escape
from datetime import datetime, timedelta

from galway_events.config import SMTP_HOST, SMTP_PORT, SMTP_USERNAME, SMTP_PASSWORD, EMAIL_FROM, EMAIL_TO, TZ
from galway_events.sources.sport import SPORT_SOURCE
from galway_events.ideas import choose_wet_day_idea, load_ideas, tv_for_day, upcoming_tv
from galway_events.sources.cinema import CINEMA_NAME
from galway_events.weather import city_days, describe_day, is_wet, next_weekend_dates


def _safe(value):
    return escape(str(value or ''), quote=True)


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


def _link(url, text):
    url = _safe(url or '')
    text = _safe(text)
    return f'<a href="{url}" style="color:#1456a0;text-decoration:none">{text}</a>' if url.startswith(('https://', 'http://')) else text


def _idea_box(inner):
    return f'<div style="font-size:12px;color:#2b5d8a;background:#eef5fb;border-radius:6px;padding:6px 8px;margin:6px 0 2px">{inner}</div>'


def _rainy_day_idea(idea):
    """Render one wet-day idea from ideas.choose_wet_day_idea()."""
    if not idea:
        return ''
    kind = idea['kind']
    if kind == 'tv':
        items = ' and '.join(f'{_link(i["url"], i["title"])} ({_safe(i["where"])})' for i in idea['items'])
        return _idea_box(f'☔ Wet day idea: stay in with {items}.')
    if kind == 'indoor':
        event = idea['event']
        place = _display_place(event).split(',')[0].strip()
        place = '' if place.lower() in str(event.get('title') or '').lower() else _safe(place)
        return _idea_box(f'☔ Wet day idea: keep dry at {_link(event.get("url"), event.get("title") or "this event")}' + (f', {place}.' if place else '.'))
    if kind == 'cinema':
        films = ', '.join(_link(f['url'], f['title']) + (f' ({_safe(f["rating"])}, {_safe(f["runtime"])})' if f.get('rating') and f.get('runtime') else '')
                          for f in idea['films'])
        return _idea_box(f'☔ Wet day idea: catch a film at {_safe(CINEMA_NAME)}: {films}. Showtimes and tickets on the cinema site.')
    item = idea['item']
    return _idea_box(f'☔ Wet day idea: head indoors to {_link(item.get("url"), item["name"])}. {_safe(item.get("note") or "")}')


def _daily_planner(schedule, lookup, weather_days=None, films=None, ideas=None, sport_events=None):
    weather_days = weather_days or {}
    ideas = ideas or {}
    day_blocks = []
    for day in schedule or []:
        try:
            dt = datetime.fromisoformat(day['date'])
            heading = dt.strftime('%A %d %b')
        except (KeyError, ValueError, TypeError):
            continue
        forecast = weather_days.get(day['date'])
        weather_note = describe_day(forecast)
        weather_html = f' <span style="font-weight:400;font-size:11px;color:#718096">{_safe(weather_note)}</span>' if weather_note else ''
        picks = [p for p in day.get('picks', []) if p.get('candidate_id') in lookup]
        body = ''.join(_event_card(p, lookup[p['candidate_id']]) for p in picks)
        if not body:
            body = '<p style="font-size:12px;color:#7b8794;margin:6px 0 2px">No standout, date-confirmed events found for this day yet.</p>'
        tv = tv_for_day(day['date'], ideas, sport_events)
        wet = bool(forecast) and is_wet(forecast)
        extra = ''
        if wet:
            extra = _rainy_day_idea(choose_wet_day_idea(day['date'], [lookup[p['candidate_id']] for p in picks], films, tv, ideas.get('attractions')))
        elif tv:
            extra = _idea_box('📺 On TV: ' + ' and '.join(f'{_link(i["url"], i["title"])} ({_safe(i["where"])})' for i in tv[:2]))
        day_blocks.append(f'''<div style="padding:9px 0;border-bottom:1px solid #e8edf2">
          <h3 style="font-size:14px;margin:0 0 2px;color:#243b5a">{_safe(heading)}{weather_html}</h3>{body}{extra}</div>''')
    return f'''<section style="margin:20px 0"><h2 style="font-size:18px;margin:0 0 3px;color:#172b4d">📍 Galway: your week, day by day</h2>
      <div style="font-size:11px;color:#718096">A few worthwhile options for each day, with the forecast. Empty days are intentional — no filler.</div>{''.join(day_blocks)}</section>'''


def _tv_soon_block(ideas, today):
    """TV highlights (for example the Late Late Toy Show) in the next three weeks."""
    entries = upcoming_tv(ideas, today)
    if not entries:
        return ''
    rows = ''.join(f'<li style="margin:4px 0;font-size:12px">{_safe(e["when"].strftime("%a %d %b"))} · {_link(e.get("url"), e["title"])}'
                   f' ({_safe(" ".join(x for x in (e.get("channel"), e.get("time")) if x))})</li>' for e in entries)
    return f'<section style="margin:19px 0"><h2 style="font-size:17px;margin:0 0 2px;color:#172b4d">📺 On TV soon</h2><ul style="padding-left:18px">{rows}</ul></section>'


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


def render_email(editorial, candidates, forecasts, opportunities, golf=None, ai_enabled=True, films=None, ideas=None):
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
    sections = [
        _daily_planner(picks.get('daily_schedule', []), lookup, city_days(forecasts or []), films, ideas, sport_events),
        _tv_soon_block(ideas, now.date()),
        _sport_block(candidates, now.date(), week_end),
        _section('Newly announced in Galway', 'Genuinely new local event announcements with a verified publication date', picks.get('new_announcements', []), lookup, 'No credible new Galway announcement passed the checks this run.'),
        _section('Ireland-wide events', 'Selected concerts, comedy, sport and festivals outside Galway', picks.get('national_events', []), lookup, 'No standout Ireland-wide event listing passed the checks this run.'),
        _section('New national event announcements', 'Recent Irish event and tour news; these are leads, not confirmed event listings or sale alerts', picks.get('national_announcements', []), lookup, 'No credible national event announcement passed the checks this run.'),
        _ticket_alerts_block(candidates),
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


def send_email(subject, html):
    if not all([SMTP_HOST, SMTP_USERNAME, SMTP_PASSWORD, EMAIL_FROM, EMAIL_TO]):
        raise RuntimeError('Email is not configured. Complete SMTP settings and EMAIL_TO in .env')
    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = EMAIL_FROM
    msg['To'] = ', '.join(EMAIL_TO)
    msg.set_content('Your email client does not support HTML. Please view this message in an HTML-capable client.')
    msg.add_alternative(html, subtype='html')
    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as server:
        server.starttls()
        server.login(SMTP_USERNAME, SMTP_PASSWORD)
        server.send_message(msg)
