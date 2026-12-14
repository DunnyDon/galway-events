"""Compact payloads built for the model."""

from datetime import datetime

from galway_events.weather import next_weekend_dates


def _candidate_payload(candidates):
    """Compact candidate records; full records remain in the local application."""
    payload = []
    for event in candidates:
        payload.append({
            "id": str(event.get("fingerprint") or ""),
            "title": (event.get("title") or "")[:140],
            "description": (event.get("description") or "")[:110],
            "location": (event.get("location") or "")[:70],
            "category": (event.get("category") or "")[:35],
            "source": (event.get("source") or "")[:45],
            "event_date": str(event.get("event_date") or "")[:25],
            "event_end_date": str(event.get("event_end_date") or "")[:10],
            "venue": str(event.get("venue") or event.get("location") or "")[:70],
            "recurrence": str(event.get("recurrence") or "")[:60],
            "sale_date": str(event.get("sale_date") or "")[:25],
            "presale_date": str(event.get("presale_date") or "")[:25],
            "general_sale_date": str(event.get("general_sale_date") or "")[:25],
            "ticket_price": str(event.get("ticket_price") or "")[:40],
            "published_at": str(event.get("published_at") or "")[:25],
        })
        if event.get("recently_featured"):
            payload[-1]["recently_featured"] = True
    return payload


def compact_weather_context(forecasts):
    """Give the editor compact Saturday/Sunday forecast context only."""
    target_dates = next_weekend_dates()
    rows = []
    for forecast in forecasts:
        if forecast.get('location') not in ('Galway City', 'Connemara', 'Aran Islands', 'Clare Coast'):
            continue
        upcoming = []
        for day in forecast.get('days', []):
            try:
                d = datetime.fromisoformat(day['date']).date()
            except (KeyError, ValueError):
                continue
            if d in target_dates:
                upcoming.append({k: day.get(k) for k in ('date', 'min', 'max', 'rain_probability', 'rain_mm', 'wind_kmh', 'gust_kmh', 'code')})
        if upcoming:
            rows.append({'location': forecast['location'], 'days': upcoming[:2]})
    return rows
