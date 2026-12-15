"""Week and event-day helpers."""

import json
from datetime import date, datetime, timedelta

from galway_events.config import TZ


def _week_dates():
    """Return Monday-Sunday for the next weekly briefing.

    If run on Monday, that Monday is day one. If manually run Tue-Sun,
    target the next Monday so a Sunday test still previews the coming week.
    """
    today = datetime.now(TZ).date()
    days_until_monday = (-today.weekday()) % 7
    monday = today + timedelta(days=days_until_monday)
    return [monday + timedelta(days=i) for i in range(7)]


def _event_day(event):
    """Return the single calendar day on which to show this event this week."""
    dates = _week_dates()
    occurrences = event.get('occurrence_dates') or []
    if isinstance(occurrences, str):
        try:
            occurrences = json.loads(occurrences)
        except (ValueError, TypeError):
            occurrences = []
    occurrence_days = []
    if isinstance(occurrences, list):
        for value in occurrences:
            try:
                occurrence_days.append(date.fromisoformat(str(value)[:10]))
            except (ValueError, TypeError):
                pass
    in_week = sorted(d for d in occurrence_days if dates[0] <= d <= dates[-1])
    if in_week:
        return in_week[0]

    start_day = None
    end_day = None
    try:
        raw = event.get('event_date')
        if raw:
            dt = datetime.fromisoformat(str(raw).replace('Z', '+00:00'))
            if dt.tzinfo:
                dt = dt.astimezone(TZ)
            start_day = dt.date()
        raw_end = event.get('event_end_date')
        if raw_end:
            end_day = date.fromisoformat(str(raw_end)[:10])
    except (ValueError, TypeError):
        return None
    if not start_day:
        return None
    end_day = end_day or start_day
    if start_day <= dates[-1] and end_day >= dates[0]:
        return max(start_day, dates[0])
    return start_day
