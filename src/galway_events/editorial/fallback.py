"""Python-only editorial used when the model is unavailable, and quiet-day top-up."""

from galway_events.editorial.classify import _candidate_score, _is_local_event, _is_noise_title
from galway_events.editorial.dates import _event_day, _week_dates


TOP_UP_TARGET = 3


def _top_up_daily(result, candidates):
    """Fill thin days with the best-scoring dated local listings the model left out.

    The model often returns a single pick per day. These additions are taken
    verbatim from source records (no generated text) and never reuse an event.
    """
    used = set()
    for section, value in result.items():
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    used.add(str(item.get('candidate_id') or ''))
                    for pick in item.get('picks', []) or []:
                        used.add(str(pick.get('candidate_id') or ''))
    pool = [e for e in candidates if e.get('fingerprint') and e.get('url') and _is_local_event(e)
            and not _is_noise_title(e)]
    pool.sort(key=lambda e: (-_candidate_score(e), str(e.get('event_date') or ''), str(e.get('title') or '')))
    for day_entry in result.get('daily_schedule', []):
        picks = day_entry.get('picks', [])
        if len(picks) >= TOP_UP_TARGET:
            continue
        for event in pool:
            cid = str(event['fingerprint'])
            if cid in used or _candidate_score(event) < 5 or _event_day(event) is None:
                continue
            if _event_day(event).isoformat() != day_entry.get('date'):
                continue
            # Skip long-running exhibitions/markets: they are not a plan for one specific day.
            if event.get('event_end_date') and event.get('event_end_date')[:10] != str(event.get('event_date'))[:10] and not event.get('recurrence'):
                continue
            where = str(event.get('venue') or event.get('location') or '').strip()
            desc = ' '.join(str(event.get('description') or '').split())[:160]
            if any(m in desc.lower() for m in ('save this event', 'share this event', 'check ticket price', 'read more')):
                desc = ''
            picks.append({
                'candidate_id': cid,
                'summary': desc or (f"{event.get('category') or 'Event'} at {where}" if where else str(event.get('title') or '')[:180]),
                'why_pick': 'Dated local listing.',
                'status': 'confirmed_listing',
            })
            used.add(cid)
            if len(picks) >= TOP_UP_TARGET:
                break
    return result


def fallback_editorial(candidates, this_week):
    """Conservative fallback: dated listings only, grouped by actual event date.

    Only emit IDs present in ``candidates`` because the email renderer resolves
    every pick against that same candidate collection. ``this_week`` is built
    from the full database result and can contain records removed by candidate
    truncation or de-duplication, so it must never be used as an unchecked key.
    """
    lookup = {
        str(e.get('fingerprint')): e
        for e in candidates
        if e.get('fingerprint')
    }
    by_date = {d.isoformat(): [] for d in _week_dates()}
    seen = set()
    for event in this_week:
        event_day = _event_day(event)
        if not event_day or event_day.isoformat() not in by_date or not event.get('url'):
            continue
        if not _is_local_event(event):
            continue
        cid = str(event.get('fingerprint') or '')
        # Skip records that the renderer cannot resolve and duplicate IDs.
        if not cid or cid not in lookup or cid in seen:
            continue
        seen.add(cid)
        by_date[event_day.isoformat()].append({
            'candidate_id': cid,
            'summary': (event.get('description') or 'See the organiser listing for details.')[:180],
            'why_pick': 'Included because its listing confirms this date.',
            'status': 'confirmed_listing',
        })
    daily = []
    for date_key, picks in by_date.items():
        picks.sort(key=lambda p: (
            -_candidate_score(lookup[p['candidate_id']]),
            lookup[p['candidate_id']].get('event_date') or '',
            lookup[p['candidate_id']].get('title') or '',
        ))
        daily.append({'date': date_key, 'picks': picks[:4]})
    return {
        'intro': 'Your Galway week, organised day by day. Recommendations only appear where a dated listing was found.',
        'daily_schedule': daily, 'national_events': [], 'new_announcements': [],
        'national_announcements': [], 'national_ticket_alerts': [], 'weekend_note': '',
    }
