"""The day-by-day planner, wet-day ideas and TV highlights."""

from datetime import datetime

from galway_events.ideas import choose_wet_day_idea, tv_for_day, upcoming_tv
from galway_events.sources.cinema import CINEMA_NAME
from galway_events.weather import describe_day, is_wet
from galway_events.mail.cards import _event_card
from galway_events.mail.common import _display_place, _idea_box, _link, _safe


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


def _daily_planner(schedule, lookup, weather_days=None, films=None, ideas=None, sport_events=None, has_ongoing=False):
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
            more = ' See Ongoing this week below.' if has_ongoing else ''
            body = f'<p style="font-size:12px;color:#7b8794;margin:6px 0 2px">No dated events listed for this day yet.{more}</p>'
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
