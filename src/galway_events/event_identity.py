"""Canonicalise source records into one event per real-world listing.

This module is deliberately deterministic: source facts are merged in Python;
no language model is allowed to decide event identity or dates.
"""
from __future__ import annotations

import hashlib
import json
import re
from difflib import SequenceMatcher
from urllib.parse import urlparse


def _date(value):
    if not value:
        return None
    try:
        return str(value).replace('Z', '+00:00')[:10]
    except Exception:
        return None


def _date_range(event):
    start = _date(event.get('event_date'))
    end = _date(event.get('event_end_date')) or start
    raw = str(event.get('raw_date_text') or '')
    match = re.search(r'(20\d{2}-\d{2}-\d{2})\s+to\s+(20\d{2}-\d{2}-\d{2})', raw)
    if match:
        start = min(filter(None, (start, match.group(1)))) if start else match.group(1)
        end = max(filter(None, (end, match.group(2)))) if end else match.group(2)
    if start and end and end < start:
        start, end = end, start
    return start, end


def _normalise(value):
    value = str(value or '').lower()
    value = re.sub(r'\b(the|a|an)\b', ' ', value)
    value = re.sub(r'[^a-z0-9]+', ' ', value)
    return ' '.join(value.split())


_SHARE_JUNK = re.compile(r'\s*Facebook\s+Twitter\s+Linkedin\s+WhatsApp\s+Email(\s+View Detail)?\s*$', re.I)
_SITE_SUFFIX = re.compile(r'\s[-–|]\s*visit galway\s*$', re.I)


def _core_title(value):
    """Title without the site suffix, venue tail and filler word, so one series listed by several sources compares equal."""
    text = _SITE_SUFFIX.sub('', str(value or ''))
    text = re.split(r'\s(?:@|at)\s', text, maxsplit=1, flags=re.I)[0]
    return ' '.join(w for w in _normalise(text).split() if w != 'night')


def _url_key(value):
    try:
        p = urlparse(str(value or ''))
        if not p.netloc:
            return ''
        path = re.sub(r'/+', '/', p.path).rstrip('/').lower()
        return (p.netloc.lower().removeprefix('www.'), path)
    except Exception:
        return ''


def _is_unverified_location(value):
    text = str(value or '').lower()
    return not text or any(x in text for x in ('unverified', 'to be confirmed', 'local calendar', 'search result'))


def _compatible_locations(a, b):
    if _is_unverified_location(a) or _is_unverified_location(b):
        return True
    na, nb = _normalise(a), _normalise(b)
    if na == nb:
        return True
    ta, tb = set(na.split()), set(nb.split())
    return bool(ta & tb) and len(ta & tb) / max(1, min(len(ta), len(tb))) >= 0.5


def _times_compatible(a, b):
    def time_part(value):
        text = str(value or '')
        m = re.search(r'T(\d{2}:\d{2})', text)
        return m.group(1) if m else None
    ta, tb = time_part(a), time_part(b)
    return not (ta and tb and ta != tb)


def _overlap(a, b):
    a0, a1 = a
    b0, b1 = b
    if not all((a0, a1, b0, b1)):
        return False
    return a0 <= b1 and b0 <= a1


def _same_event(a, b):
    ta, tb = _normalise(a.get('title')), _normalise(b.get('title'))
    if not ta or not tb:
        return False
    ra, rb = _date_range(a), _date_range(b)
    url_a, url_b = _url_key(a.get('url')), _url_key(b.get('url'))
    exact_title = ta == tb
    if not any(ra) and not any(rb):
        return exact_title and bool(url_a and url_a == url_b)
    title_similarity = SequenceMatcher(None, ta, tb).ratio()
    same_url = bool(url_a and url_a == url_b)
    same_location = _compatible_locations(a.get('location'), b.get('location'))
    if _overlap(ra, rb):
        # Same event-detail URL is stronger evidence than title similarity.
        # Still preserve separate showtimes on the same date.
        same_source = str(a.get('source') or '') == str(b.get('source') or '')
        if same_url and same_source and same_location and _times_compatible(a.get('event_date'), b.get('event_date')):
            return True
        # shortcut: different sources title one listing differently and give slightly different start times; merge on core title + overlap + compatible venue, upgrade if two distinct events ever share a core title on one day
        core = _core_title(a.get('title'))
        if not same_source and same_location and len(core.split()) >= 2 and core == _core_title(b.get('title')):
            return True
    if not _overlap(ra, rb):
        # A single source page sometimes lists the same recurring event on
        # multiple dates. Merge only when title, source, URL and location agree.
        try:
            from datetime import date
            close_dates = abs((date.fromisoformat(ra[0]) - date.fromisoformat(rb[0])).days) <= 7
        except (TypeError, ValueError):
            close_dates = False
        same_source = str(a.get('source') or '') == str(b.get('source') or '')
        return bool(exact_title and same_url and same_source and same_location and close_dates)
    if not _times_compatible(a.get('event_date'), b.get('event_date')):
        return False
    if exact_title and (same_url or same_location):
        return True
    return title_similarity >= 0.94 and same_location and (same_url or len(ta.split()) >= 2)


def _source_rank(event):
    source = str(event.get('source') or '').lower()
    if 'ticketmaster' in source:
        return 12
    if any(x in source for x in ('town hall', 'visit galway', 'flirt fm', 'marrow', 'crane bar', 'dangan')):
        return 11
    if 'galway tourism' in source:
        return 10
    if 'this is galway' in source:
        return 9
    if 'discover ireland' in source:
        return 8
    return 4


def _merge(group):
    ranked = sorted(group, key=lambda e: (_source_rank(e), bool(e.get('url')), len(e.get('description') or '')), reverse=True)
    best = dict(ranked[0])
    starts, ends = zip(*[_date_range(e) for e in group])
    valid_starts = [x for x in starts if x]
    valid_ends = [x for x in ends if x]
    if valid_starts:
        start = min(valid_starts)
        end = max(valid_ends or valid_starts)
        original = str(best.get('event_date') or '')
        time_match = re.search(r'T\d{2}:\d{2}(?::\d{2})?', original)
        best['event_date'] = start + (time_match.group(0) if time_match else '')
        explicit_range = any(_date_range(e)[1] and _date_range(e)[0] != _date_range(e)[1] for e in group)
        occurrence_starts = sorted({_date(e.get('event_date')) for e in group if _date(e.get('event_date'))})
        if len(occurrence_starts) > 1 and not explicit_range:
            best['event_end_date'] = None
            best['recurrence'] = best.get('recurrence') or 'Multiple dates'
        else:
            best['event_end_date'] = end if end != start else None
    for field in ('venue', 'organiser', 'presale_date', 'presale_name', 'general_sale_date', 'ticket_price', 'recurrence', 'verified_at'):
        if not best.get(field):
            best[field] = next((e.get(field) for e in ranked if e.get(field)), None)
    best['title'] = _SITE_SUFFIX.sub('', str(best.get('title') or ''))
    # scraped share-button text marks a poor description: prefer a clean one from another source
    descriptions = [e.get('description') or '' for e in ranked]
    clean = [d for d in descriptions if d and not _SHARE_JUNK.search(d)]
    best['description'] = clean[0] if clean else _SHARE_JUNK.sub('', next((d for d in descriptions if d), ''))
    best['sources'] = sorted({str(e.get('source')) for e in group if e.get('source')})
    best['source_urls'] = list(dict.fromkeys(str(e.get('url')) for e in group if e.get('url')))
    best['source_fingerprints'] = list(dict.fromkeys(str(e.get('fingerprint')) for e in group if e.get('fingerprint')))
    occurrence_dates = set()
    for event in group:
        raw = event.get('occurrence_dates')
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (ValueError, TypeError):
                raw = []
        if isinstance(raw, list):
            occurrence_dates.update(str(x)[:10] for x in raw if x)
        d = _date(event.get('event_date'))
        if d:
            occurrence_dates.add(d)
    if best.get('recurrence') and occurrence_dates:
        best['occurrence_dates'] = sorted(occurrence_dates)
    else:
        best.pop('occurrence_dates', None)
    event_time = re.search(r'T\d{2}:\d{2}(?::\d{2})?', str(best.get('event_date') or ''))
    identity = '|'.join((
        _normalise(best.get('title')), _date(best.get('event_date')) or '',
        event_time.group(0) if event_time else '', _date(best.get('event_end_date')) or '',
        _normalise(best.get('location')),
    ))
    best['canonical_id'] = hashlib.sha256(identity.encode()).hexdigest()
    best['fingerprint'] = best['canonical_id']  # compatible with the existing editorial/renderer contracts
    return best


def canonicalize_events(events):
    """Merge exact and highly similar source records with overlapping dates."""
    groups = []
    ordered = sorted((dict(e) for e in events), key=lambda e: (_date_range(e)[0] or '9999', _normalise(e.get('title'))))
    for event in ordered:
        matched = None
        for group in groups:
            if any(_same_event(event, member) for member in group):
                matched = group
                break
        if matched is None:
            groups.append([event])
        else:
            matched.append(event)
    result = [_merge(group) for group in groups]
    result.sort(key=lambda e: (_date(e.get('event_date')) or '9999', _normalise(e.get('title'))))
    return result
