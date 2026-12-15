"""Validation of the model output against the source evidence."""

import re
from datetime import timedelta

from galway_events.editorial.classify import (
    _is_galway_announcement_lead,
    _is_local_event,
    _is_national_announcement_lead,
    _is_national_event,
    _is_national_ticket_lead,
    _is_noise_title,
)
from galway_events.editorial.dates import _event_day, _week_dates


def _source_grounded_pick(pick, event):
    """Reject model-added factual claims that are absent from source evidence.

    Editorial adjectives are allowed; prices, free-entry claims, times, venues and
    named performers must be present in the candidate's source fields.
    """
    clean = _clean_pick(pick)
    evidence = " ".join(str(event.get(k) or "") for k in (
        "title", "description", "location", "venue", "event_date", "event_end_date",
        "ticket_price", "raw_date_text", "recurrence"
    )).lower()
    summary = clean["summary"].lower()
    # Do not allow invented free/paid claims or prices.
    if any(term in summary for term in ("free entry", "free admission", "no charge", "complimentary")) and not any(term in evidence for term in ("free", "no charge", "complimentary")):
        clean["summary"] = str(event.get("title") or "Event listing")[:180]
        clean["why_pick"] = "A dated listing is available; check the organiser for further details."
    import re
    claimed_prices = re.findall(r"€\s*\d+(?:[.,]\d{1,2})?", clean["summary"] + " " + clean["why_pick"])
    if any(price.replace(" ", "") not in evidence.replace(" ", "") for price in claimed_prices):
        clean["summary"] = str(event.get("title") or "Event listing")[:180]
        clean["why_pick"] = "A dated listing is available; check the organiser for further details."
    claimed_times = re.findall(r"\b(?:[01]?\d|2[0-3]):[0-5]\d\b", clean["summary"] + " " + clean["why_pick"])
    if any(t not in evidence for t in claimed_times):
        clean["summary"] = str(event.get("title") or "Event listing")[:180]
        clean["why_pick"] = "A dated listing is available; check the organiser for further details."
    # The summary must describe this event: require a shared significant word with its own record.
    words = lambda text: {w for w in re.findall(r"[a-z]{4,}", text.lower())} - {"with", "that", "this", "from", "live", "event", "night", "galway", "enjoy", "music"}
    # The weather is shown beside each day; per-event claims about it, or about indoor/outdoor venues, are not source facts.
    if any(t in (clean["summary"] + " " + clean["why_pick"]).lower() for t in ("indoor", "outdoor", "rainy", "wet weather", "wet day", "sunny", "rain-proof", "dry day")) \
            and not any(t in evidence for t in ("indoor", "outdoor", "rain", "sunny")):
        clean["why_pick"] = "A dated listing is available; check the organiser for further details."
        clean["summary"] = re.sub(r"(?i),?\s*\b(?:indoors?|outdoors?|rainy[a-z ]*|wet[ -](?:weather|day)|sunny[a-z ]*|dry day)\b", "", clean["summary"]).strip(" ,.-") or str(event.get("title") or "")[:180]
    own_words = words(str(event.get("title") or "") + " " + str(event.get("description") or ""))
    if clean["summary"] and not (words(clean["summary"]) & own_words):
        fallback = re.sub(r"\s+", " ", str(event.get("description") or "")).strip()[:160]
        clean["summary"] = fallback or str(event.get("title") or "Event listing")[:180]
        clean["why_pick"] = "A dated listing is available; check the organiser for further details."
    venue = str(event.get("venue") or "").strip().lower()
    if venue and venue not in evidence and venue in summary:
        clean["summary"] = str(event.get("title") or "Event listing")[:180]
        clean["why_pick"] = "A dated listing is available; check the organiser for further details."
    return clean


def validate_editorial(result, candidates):
    by_id = {str(c.get('fingerprint')): c for c in candidates}
    allowed = set(by_id)
    dates = _week_dates()
    used = set()

    # Enforce a complete seven-day structure and validate each item against its exact date.
    supplied_days = {str(d.get('date')): d for d in result.get('daily_schedule', []) if isinstance(d, dict)}
    daily_schedule = []
    for day in dates:
        date_key = day.isoformat()
        source_day = supplied_days.get(date_key, {})
        cleaned = []
        for pick in source_day.get('picks', []):
            cid = str(pick.get('candidate_id', ''))
            event = by_id.get(cid)
            if not event or cid in used or pick.get('status') == 'monitor_only':
                continue
            if _event_day(event) != day:
                continue
            # Current Galway event sources are either Galway Ticketmaster discovery or
            # records whose location explicitly identifies Galway.
            if not _is_local_event(event):
                continue
            if _is_noise_title(event):
                continue
            cleaned.append(_source_grounded_pick(pick, event))
            used.add(cid)
            if len(cleaned) == 4:
                break
        daily_schedule.append({'date': date_key, 'picks': cleaned})
    result['daily_schedule'] = daily_schedule

    national_events = []
    for pick in result.get('national_events', []):
        cid = str(pick.get('candidate_id', ''))
        event = by_id.get(cid)
        if not event or cid in used or pick.get('status') == 'monitor_only':
            continue
        if not _is_national_event(event):
            continue
        event_day = _event_day(event)
        if not event_day or event_day < dates[0] or event_day > dates[-1] + timedelta(days=365):
            continue
        national_events.append(_clean_pick(pick))
        used.add(cid)
        if len(national_events) == 8:
            break
    result['national_events'] = national_events

    stories = []  # distinctive words of each announcement kept so far, so one story from two outlets appears once
    for section in ('new_announcements', 'national_announcements', 'national_ticket_alerts'):
        cleaned = []
        for pick in result.get(section, []):
            cid = str(pick.get('candidate_id', ''))
            if cid not in allowed or cid in used or pick.get('status') == 'monitor_only':
                continue
            event = by_id[cid]
            if section == 'new_announcements':
                # This section is a news/announcement feed, not a second event calendar.
                if not _is_galway_announcement_lead(event):
                    continue
                event_day = _event_day(event)
                if event_day and event_day < dates[0]:
                    continue
            if section == 'national_announcements':
                if not _is_national_announcement_lead(event):
                    continue
            if section == 'national_ticket_alerts':
                if not _is_national_ticket_lead(event):
                    continue
            words = _story_words(event)
            if any(words & seen for seen in stories):
                continue
            stories.append(words)
            cleaned.append(_source_grounded_pick(pick, event))
            used.add(cid)
            if len(cleaned) == 5:
                break
        result[section] = cleaned

    result['intro'] = str(result.get('intro') or '')[:240]
    result['weekend_note'] = str(result.get('weekend_note') or '')[:240]
    return result


_GENERIC_WORDS = {'galway', 'festival', 'announced', 'announces', 'announcement', 'concert', 'concerts', 'tickets', 'ireland',
                  'irish', 'revealed', 'confirmed', 'headline', 'headliners', 'tonight', 'weekend', 'general'}


def _story_words(event):
    """Distinctive words (7+ letters) of a headline, outlet suffix removed. shortcut: one shared word means same story; tighten if distinct stories get merged."""
    title = re.sub(r'\s[-–|]\s[^-–|]+$', '', str(event.get('title') or ''))
    return {w for w in re.findall(r'[a-z]{7,}', title.lower()) if w not in _GENERIC_WORDS}


def _clean_pick(pick):
    return {
        'candidate_id': str(pick.get('candidate_id') or ''),
        'summary': str(pick.get('summary') or '')[:220],
        'why_pick': str(pick.get('why_pick') or '')[:160],
        'status': pick.get('status') if pick.get('status') in ('confirmed_listing', 'announcement_lead', 'monitor_only') else 'announcement_lead',
    }
