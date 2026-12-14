"""The single-request editorial run."""

import json
import logging

from galway_events.config import AI_API_KEY, AI_MAX_REQUEST_CHARS, AI_PROVIDER, AI_SPLIT_CALLS
from galway_events.ai_providers import generate_json
from galway_events.editorial.dates import _week_dates
from galway_events.editorial.fallback import _top_up_daily
from galway_events.editorial.payload import _candidate_payload, compact_weather_context
from galway_events.editorial.pools import _select_ai_candidates
from galway_events.editorial.prompts import INSTRUCTIONS, SCHEMA
from galway_events.editorial.validate import validate_editorial


def analyse(candidates, forecasts, opportunities, golf_results=None):
    """Return a validated editorial digest, or None if AI is not configured."""
    if not AI_API_KEY:
        logging.warning("No API key configured for AI_PROVIDER=%s; using Python fallback", AI_PROVIDER)
        return None
    dates = _week_dates()
    if AI_SPLIT_CALLS:
        from galway_events.ai_split import analyse_split
        return analyse_split(candidates, forecasts, opportunities, golf_results, dates)
    ai_candidates = _select_ai_candidates(candidates, dates)

    def build_input(selected):
        compact = _candidate_payload(selected)
        context = {
            'today': dates[0].isoformat(),
            'daily_planner_dates': [d.isoformat() for d in dates],
            'candidates': compact,
            'compact_weekend_weather': compact_weather_context(forecasts),
            'weekend_outdoor_opportunities': [
                {
                    'activity': item['activity'], 'location': item['location'],
                    'date': item['date'], 'score': item['score'],
                    'conditions': item.get('conditions', ''),
                }
                for item in opportunities[:5]
            ],
            'golf_search_summary': [
                {'course': g.get('course'), 'date': g.get('date'), 'live_slots_found': len(g.get('slots', []))}
                for g in (golf_results or []) if g.get('slots')
            ],
        }
        text = (
            'Build a useful seven-day Galway planner from this evidence. Return every supplied date, '
            'even when its picks are empty. Do not invent missing facts. The required JSON structure '
            'is described by this schema:\n'
            + json.dumps(SCHEMA, ensure_ascii=False)
            + '\n\nEVIDENCE:\n'
            + json.dumps(context, ensure_ascii=False)
        )
        return compact, text

    # Free-tier providers cap tokens per request (Groq: 8000 TPM incl. output). Candidates are
    # ordered by priority (per-day listings first), so trim from the end until the request fits.
    compact_candidates, input_text = build_input(ai_candidates)
    while len(INSTRUCTIONS) + len(input_text) > AI_MAX_REQUEST_CHARS and len(ai_candidates) > 12:
        ai_candidates = ai_candidates[:-1]
        compact_candidates, input_text = build_input(ai_candidates)
    logging.info(
        "AI context compacted: full_candidates=%d ai_candidates=%d payload_chars=%d input_chars=%d",
        len(candidates), len(compact_candidates),
        len(json.dumps(compact_candidates, ensure_ascii=False)), len(input_text)
    )
    raw_response = None
    for attempt in range(3):
        try:
            raw_response = generate_json(INSTRUCTIONS, input_text, max_output_tokens=1800)
            break
        except Exception as exc:
            # Provider rejected the request as too large (HTTP 413): shed lowest-priority evidence and retry.
            if '413' not in str(exc) or attempt == 2 or len(ai_candidates) <= 12:
                raise
            ai_candidates = ai_candidates[:max(12, int(len(ai_candidates) * 0.8))]
            compact_candidates, input_text = build_input(ai_candidates)
            logging.warning("AI request too large; retrying with %d candidates", len(ai_candidates))
    if raw_response is None:
        return None
    # Be tolerant of providers that wrap otherwise valid JSON in Markdown fences.
    cleaned_response = raw_response.strip()
    if cleaned_response.startswith('```'):
        cleaned_response = cleaned_response.split('\n', 1)[-1]
        if cleaned_response.endswith('```'):
            cleaned_response = cleaned_response[:-3].strip()
    result = json.loads(cleaned_response)
    return _top_up_daily(validate_editorial(result, candidates), candidates)
