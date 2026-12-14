"""Candidate pools and the selection sent to the model."""

from datetime import timedelta

from galway_events.config import MAX_AI_INPUT_CANDIDATES
from galway_events.sources.sport import SPORT_SOURCE
from galway_events.editorial.classify import (
    _candidate_score,
    _is_bad_event,
    _is_galway_announcement_lead,
    _is_local_event,
    _is_national_announcement_lead,
    _is_national_event,
    _is_national_ticket_lead,
    _lead_relevance,
)
from galway_events.editorial.dates import _event_day


def _pool_candidates(candidates, dates):
    """Sort candidates into per-day local listings, announcement leads and national events."""
    by_day = {d.isoformat(): [] for d in dates}
    local_announcement_pool = []
    national_announcement_pool = []
    national_events = []
    other = []
    for event in candidates:
        if _is_bad_event(event) or event.get('source') == SPORT_SOURCE:
            continue  # tracked-team fixtures have their own email section
        event_day = _event_day(event)
        day = event_day.isoformat() if event_day else str(event.get('event_date') or '')[:10]
        if day in by_day and _is_local_event(event):
            by_day[day].append(event)
        elif _is_galway_announcement_lead(event):
            local_announcement_pool.append(event)
        elif _is_national_ticket_lead(event):
            national_announcement_pool.append(event)
        elif _is_national_announcement_lead(event):
            national_announcement_pool.append(event)
        elif _is_national_event(event):
            # Only upcoming national events; stale ones can never be shown.
            if event_day and event_day >= dates[0]:
                national_events.append(event)
        elif event_day and dates[0] <= event_day <= dates[-1] + timedelta(days=30):
            # Filler is limited to the coming month so distant/past listings do not use the AI budget.
            other.append(event)

    local_announcement_pool.sort(key=lambda e: (_lead_relevance(e), e.get('published_at') or '', _candidate_score(e)), reverse=True)
    national_announcement_pool.sort(key=lambda e: (bool(e.get('presale_date') or e.get('general_sale_date') or e.get('sale_date')), _lead_relevance(e), e.get('published_at') or '', _candidate_score(e)), reverse=True)
    national_events.sort(key=lambda e: (e.get('event_date') or '9999', _candidate_score(e)), reverse=False)
    seen_slots, distinct_national = set(), []
    for event in national_events:
        # Same venue and start time is the same show under two titles (e.g. "Don Toliver" / "DON TOLIVER: TOUR").
        slot = (str(event.get('event_date') or '')[:16], str(event.get('venue') or event.get('location') or '').split(',')[0].strip().lower())
        if slot in seen_slots:
            continue
        seen_slots.add(slot)
        distinct_national.append(event)
    national_events = distinct_national
    return {
        'by_day': by_day, 'local_announcements': local_announcement_pool,
        'national_announcements': national_announcement_pool, 'national_events': national_events, 'other': other,
    }


def _select_ai_candidates(candidates, dates):
    """Reserve space for each day plus distinct local and national announcement leads."""
    pools = _pool_candidates(candidates, dates)
    by_day, other = pools['by_day'], pools['other']
    local_announcement_pool = pools['local_announcements']
    national_announcement_pool = pools['national_announcements']
    national_events = pools['national_events']
    selected = []
    selected_ids = set()

    def add(items, limit=None):
        count = 0
        for event in items:
            cid = str(event.get('fingerprint') or '')
            if not cid or cid in selected_ids:
                continue
            selected.append(event)
            selected_ids.add(cid)
            count += 1
            if limit is not None and count >= limit:
                break
            if len(selected) >= MAX_AI_INPUT_CANDIDATES:
                break

    # Reserve up to two strong local listings per day before cross-week sections.
    # This gives the model enough evidence to meet the 2-per-day target where available.
    ranked_days = {day: sorted(items, key=_candidate_score, reverse=True) for day, items in by_day.items()}
    for rank in range(2):
        for day in sorted(by_day):
            if len(ranked_days[day]) > rank:
                add([ranked_days[day][rank]], 1)

    # Use the remaining compact evidence budget for each distinct section.
    add(local_announcement_pool, 2)
    add(national_events, 3)
    add(national_announcement_pool, 3)

    # Fill remaining capacity with second-choice day listings and other useful leads.
    remaining = [e for e in (other + [x for day in ranked_days.values() for x in day[1:]]) if str(e.get('fingerprint') or '') not in selected_ids]
    remaining.sort(key=lambda e: (_candidate_score(e), e.get('published_at') or e.get('first_seen') or ''), reverse=True)
    add(remaining)
    return selected[:MAX_AI_INPUT_CANDIDATES]
