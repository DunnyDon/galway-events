"""Recurring-event keys, used to avoid suggesting the same series every week."""

import re


def is_recurring(event):
    return bool(event.get('recurrence')) or event.get('source') == 'Local recurring events'


def series_key(event):
    """Stable key for a recurring event (None for one-offs) so repeat suggestions can be tracked."""
    return re.sub(r'[^a-z0-9]+', '-', str(event.get('title') or '').lower()).strip('-') if is_recurring(event) else None


def featured_series_keys(editorial, candidates):
    """Series keys of recurring events that appear in the daily planner of this editorial."""
    by_id = {str(c.get('fingerprint')): c for c in candidates}
    keys = set()
    for day in (editorial or {}).get('daily_schedule', []):
        for pick in day.get('picks', []):
            event = by_id.get(str(pick.get('candidate_id')))
            if event and series_key(event):
                keys.add(series_key(event))
    return keys
