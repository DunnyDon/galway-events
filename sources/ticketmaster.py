"""Ticketmaster Discovery API integration for Galway and Ireland.

Requires a free Ticketmaster developer API key in TICKETMASTER_API_KEY.
The API is queried separately for Galway-local events and Ireland-wide events so
national announcements are not accidentally presented as Galway listings.
"""
import hashlib
import logging
from datetime import datetime, timedelta, timezone

import requests

API = "https://app.ticketmaster.com/discovery/v2/events.json"
USER_AGENT = "GalwayEventsBriefing/2.0 (+personal events digest)"


def _real_sale_time(value):
    """Ticketmaster uses 1900-01-01 as a placeholder for "always on sale"; treat it as no date."""
    return value if value and not str(value).startswith(("0", "1")) else None


def _event_record(item, scope, now_iso):
    dates = item.get("dates") or {}
    start = dates.get("start") or {}
    end = dates.get("end") or {}
    # Sale dates live in a top-level "sales" object (older payloads nested it under "dates").
    sales = item.get("sales") or dates.get("sales") or {}
    public_sale = sales.get("public") or dates.get("onsale") or {}
    general_sale_date = _real_sale_time(public_sale.get("startDateTime"))
    presales = sales.get("presales") or []
    if isinstance(presales, dict):
        presales = [presales]
    valid_presales = [x for x in presales if isinstance(x, dict) and _real_sale_time(x.get("startDateTime"))]
    valid_presales.sort(key=lambda x: x.get("startDateTime") or "9999")
    presale_date = valid_presales[0].get("startDateTime") if valid_presales else None
    presale_name = valid_presales[0].get("name") if valid_presales else None

    venue = ((item.get("_embedded") or {}).get("venues") or [{}])[0]
    city = (venue.get("city") or {}).get("name") or ""
    state = (venue.get("state") or {}).get("name") or ""
    country = (venue.get("country") or {}).get("name") or "Ireland"
    venue_name = venue.get("name") or "Venue to be confirmed"
    location = ", ".join(x for x in (venue_name, city, state, country) if x)
    event_date = start.get("dateTime") or start.get("localDate")
    if event_date and len(event_date) == 10 and start.get("localTime"):
        event_date = f"{event_date}T{start['localTime']}"
    event_end_date = end.get("dateTime") or end.get("localDate")
    if event_end_date:
        event_end_date = event_end_date[:10]
        if event_date and event_end_date == str(event_date)[:10]:
            event_end_date = None

    name = (item.get("name") or "Untitled event").strip()
    url = item.get("url") or ""
    notes = " ".join(x for x in (item.get("info"), item.get("pleaseNote"), item.get("description")) if x)
    sale_text = ""
    if general_sale_date:
        sale_text = f" Public ticket sale starts {general_sale_date}."
    elif public_sale.get("startTBD"):
        sale_text = " Public ticket-sale date is to be confirmed."
    if presale_date:
        sale_text += f" Presale starts {presale_date}."
    description = (notes + sale_text).strip()[:1500]
    classifications = item.get("classifications") or [{}]
    category = ((classifications[0].get("segment") or {}).get("name") or "Live event")
    tm_id = str(item.get("id") or name)
    fingerprint = hashlib.sha256(("ticketmaster|" + tm_id).encode()).hexdigest()

    price_ranges = item.get("priceRanges") or []
    ticket_price = None
    if price_ranges:
        price = price_ranges[0]
        currency = price.get("currency") or "EUR"
        symbol = "€" if currency == "EUR" else currency + " "
        low, high = price.get("min"), price.get("max")
        if low is not None and high is not None:
            ticket_price = f"{symbol}{low:g}" if float(low) == float(high) else f"{symbol}{low:g}–{symbol}{high:g}"
        elif low is not None:
            ticket_price = f"From {symbol}{float(low):g}"

    promoter = item.get("promoter") or {}
    return {
        "fingerprint": fingerprint,
        "title": name[:220],
        "description": description,
        "url": url,
        "source": "Ticketmaster Galway" if scope == "galway" else "Ticketmaster Ireland",
        "location": location or ("Galway, Ireland" if scope == "galway" else "Ireland"),
        "venue": venue_name if venue_name != "Venue to be confirmed" else None,
        "organiser": promoter.get("name"),
        "category": category,
        "event_date": event_date,
        "event_end_date": event_end_date,
        "sale_date": general_sale_date,  # backwards compatibility with existing rows
        "general_sale_date": general_sale_date,
        "presale_date": presale_date,
        "presale_name": presale_name,
        "ticket_price": ticket_price,
        "verified_at": now_iso,
        "published_at": None,
        "first_seen": now_iso,
        "last_seen": now_iso,
        "raw_date_text": None,
    }


def _query(api_key, scope, start, end):
    params = {
        "apikey": api_key,
        "countryCode": "IE",
        "size": 200,
        "sort": "date,asc",
        "startDateTime": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "endDateTime": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "includeTBA": "yes",
        "includeTBD": "yes",
    }
    if scope == "galway":
        params["city"] = "Galway"
    results = []
    for page in range(3):
        params["page"] = page
        response = requests.get(API, params=params, timeout=25, headers={"User-Agent": USER_AGENT})
        if response.status_code == 401:
            raise RuntimeError("Ticketmaster rejected TICKETMASTER_API_KEY (HTTP 401). Check the developer key in .env.")
        response.raise_for_status()
        payload = response.json()
        embedded = payload.get("_embedded") or {}
        events = embedded.get("events") or []
        results.extend(events)
        page_info = payload.get("page") or {}
        if page + 1 >= int(page_info.get("totalPages") or 1):
            break
    return results


def fetch_events(api_key):
    """Fetch next 12 months of Galway and Ireland events, deduplicated by TM id."""
    if not api_key:
        logging.warning("Ticketmaster integration disabled: TICKETMASTER_API_KEY is not set")
        return []
    now = datetime.now(timezone.utc)
    end = now + timedelta(days=365)
    now_iso = now.isoformat()
    collected = {}
    # One query returns at most ~600 events (3 pages of 200), nearest first, so Ireland is pulled in
    # date windows to reach far-future announcements such as next summer's stadium tours.
    windows = [("galway", now - timedelta(days=1), end)]
    edges = [now - timedelta(days=1)] + [now + timedelta(days=d) for d in (90, 180, 270)] + [end]
    windows += [("ireland", edges[i], edges[i + 1]) for i in range(len(edges) - 1)]
    for scope, window_start, window_end in windows:
        try:
            items = _query(api_key, scope, window_start, window_end)
            records = [_event_record(item, scope, now_iso) for item in items]
            for event in records:
                # The local Galway query is authoritative for local classification.
                if scope == "galway" or event["fingerprint"] not in collected:
                    collected[event["fingerprint"]] = event
            logging.info("Ticketmaster %s query %s..%s: %d raw / %d normalised", scope,
                         window_start.date(), window_end.date(), len(items), len(records))
        except Exception:
            logging.exception("Ticketmaster %s query failed", scope)
    return list(collected.values())
