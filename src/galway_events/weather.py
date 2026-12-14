from datetime import date, datetime, timedelta
import requests

from galway_events.config import WEATHER_LOCATIONS, FORECAST_DAYS, TZ

API = 'https://api.open-meteo.com/v1/forecast'


def fetch_forecast(name, lat, lon):
    params = {
        'latitude': lat, 'longitude': lon,
        'daily': 'weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,wind_speed_10m_max,wind_gusts_10m_max,sunrise,sunset',
        'timezone': 'Europe/Dublin', 'forecast_days': FORECAST_DAYS,
    }
    r = requests.get(API, params=params, timeout=25)
    r.raise_for_status()
    data = r.json().get('daily', {})
    days = []
    for i, day in enumerate(data.get('time', [])):
        def at(key):
            values = data.get(key) or []
            return values[i] if i < len(values) else None
        days.append({
            'date': day, 'max': at('temperature_2m_max'), 'min': at('temperature_2m_min'),
            'rain_probability': at('precipitation_probability_max'), 'rain_mm': at('precipitation_sum'),
            'wind_kmh': at('wind_speed_10m_max'), 'gust_kmh': at('wind_gusts_10m_max'),
            'sunrise': at('sunrise'), 'sunset': at('sunset'), 'code': at('weather_code'),
        })
    return {'location': name, 'days': days}


def all_forecasts():
    forecasts = []
    for name, (lat, lon) in WEATHER_LOCATIONS.items():
        try:
            forecasts.append(fetch_forecast(name, lat, lon))
        except Exception as exc:
            forecasts.append({'location': name, 'error': str(exc), 'days': []})
    return forecasts


def is_wet(day):
    """A day worth planning indoors around: likely or heavy rain."""
    return (day.get('rain_probability') or 0) >= 60 or (day.get('rain_mm') or 0) >= 3


def city_days(forecasts):
    """Galway City forecast days keyed by ISO date."""
    city = next((f for f in forecasts if f.get('location') == 'Galway City'), {})
    return {d['date']: d for d in city.get('days', []) if d.get('date')}


def describe_day(day):
    """Short plain-language weather summary for a forecast day."""
    if not day:
        return ''
    rain = day.get('rain_probability')
    icon = '🌧' if is_wet(day) else '🌦' if (rain or 0) >= 30 else '☀️' if day.get('code') in (0, 1) else '⛅'
    parts = [f"{icon} {day['max']:.0f}°/{day['min']:.0f}°" if day.get('max') is not None and day.get('min') is not None else icon]
    if rain is not None:
        parts.append(f'rain {rain:.0f}%')
    if (day.get('wind_kmh') or 0) >= 40:
        parts.append('windy')
    return ' · '.join(parts)


def score_day(day, activity='general'):
    """Comparative planning score only; never a mountain, marine or safety rating."""
    rain_p = day.get('rain_probability') if day.get('rain_probability') is not None else 35
    rain_mm = day.get('rain_mm') if day.get('rain_mm') is not None else 2
    wind = day.get('wind_kmh') if day.get('wind_kmh') is not None else 20
    gust = day.get('gust_kmh') if day.get('gust_kmh') is not None else 30
    temp = day.get('max') if day.get('max') is not None else 10
    code = day.get('code')
    score = 100 - min(28, rain_p * 0.38) - min(22, rain_mm * 1.8)
    score -= min(18, max(0, wind - 12) * 0.65)
    score -= min(22, max(0, gust - 22) * 0.65)
    if temp < 3: score -= 12
    elif temp < 7: score -= 6
    elif temp > 24: score -= 3
    # WMO codes: 51+ drizzle/rain; 71+ snow; 95+ thunderstorm.
    if code is not None and code >= 95: score -= 25
    elif code is not None and code >= 71: score -= 18
    elif code is not None and code >= 51: score -= 8
    if activity == 'mountain':
        score -= min(25, max(0, gust - 18) * 0.9)
        score -= min(12, rain_p * 0.12)
    elif activity in ('coastal', 'islands'):
        score -= min(28, max(0, gust - 20) * 1.0)
        score -= min(15, max(0, wind - 16) * 0.8)
    elif activity == 'golf':
        # Wind and heavy rain matter for an enjoyable round, but this is not a course-closure check.
        score -= min(24, max(0, wind - 15) * 0.75)
        score -= min(20, max(0, gust - 25) * 0.7)
        score -= min(12, max(0, rain_mm - 1) * 1.5)
    return max(0, min(100, round(score)))


def next_weekend_dates():
    """Saturday/Sunday of the briefing week (Mon-Sun): this week on a Monday, otherwise next week."""
    today = datetime.now(TZ).date()
    week_start = today + timedelta(days=(-today.weekday()) % 7)
    saturday = week_start + timedelta(days=5)
    return {saturday, saturday + timedelta(days=1)}


def weekend_opportunities(forecasts):
    target_dates = next_weekend_dates()
    candidates = {'Hiking': [], 'Coastal walk': [], 'Aran Islands day trip': []}
    area_for_activity = {
        'Hiking': {'Connemara'},
        'Coastal walk': {'Connemara', 'Aran Islands', 'Clare Coast'},
        'Aran Islands day trip': {'Aran Islands'},
    }
    activity_key = {'Hiking': 'mountain', 'Coastal walk': 'coastal', 'Aran Islands day trip': 'islands'}
    for forecast in forecasts:
        if forecast.get('error'):
            continue
        for day in forecast.get('days', []):
            try: d = date.fromisoformat(day['date'])
            except (KeyError, ValueError): continue
            if d not in target_dates:
                continue
            for activity, areas in area_for_activity.items():
                if forecast['location'] not in areas:
                    continue
                score = score_day(day, activity_key[activity])
                desc = f"{day.get('max')}°C max; {day.get('rain_probability')}% rain chance; gusts {day.get('gust_kmh')} km/h"
                candidates[activity].append({
                    'activity': activity, 'location': forecast['location'], 'date': day['date'],
                    'score': score, 'weather': day, 'conditions': desc,
                })
    best = []
    for activity, options in candidates.items():
        if options:
            best.append(max(options, key=lambda x: x['score']))
    return sorted(best, key=lambda x: x['score'], reverse=True)
