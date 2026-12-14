"""Galway visitor tee-time discovery.

Most Galway-area clubs use BRS's modern visitor portal, a JavaScript app. It is read with
Playwright: the page itself requests the tee-sheet JSON for the chosen day, and that JSON
is kept. A time is reported only when it has at least two free places and a green fee
for two golfers. Clubs without a readable tee sheet are listed with a booking link and
never described as having availability.
"""
from datetime import datetime
import logging

from galway_events.config import TZ

# Public visitor booking portals, verified from the clubs' own websites. "modern" portals
# are read through Playwright; "manual" clubs only get a booking link.
COURSES = [
    {"course": "Galway Golf Club", "area": "Salthill", "slug": "galway", "booking_url": "https://www.brsgolf.com/galway/visitor_menu.php", "portal": "manual"},
    {"course": "Galway Bay Golf Resort", "area": "Oranmore", "slug": "galwaybay", "booking_url": "https://visitors.brsgolf.com/galwaybay", "portal": "modern"},
    {"course": "Oughterard Golf Club", "area": "Oughterard", "slug": "oughterard", "booking_url": "https://visitors.brsgolf.com/oughterard", "portal": "modern"},
    {"course": "Athenry Golf Club", "area": "Oranmore", "slug": "athenry", "booking_url": "https://visitors.brsgolf.com/athenry", "portal": "modern"},
    {"course": "Gort Golf Club", "area": "Gort", "slug": "gort", "booking_url": "https://visitors.brsgolf.com/gort", "portal": "modern"},
    {"course": "Loughrea Golf Club", "area": "Loughrea", "slug": "loughrea", "booking_url": "https://visitors.brsgolf.com/loughrea", "portal": "modern"},
    {"course": "Ballinasloe Golf Club", "area": "Ballinasloe", "slug": "ballinasloe", "booking_url": "https://visitors.brsgolf.com/ballinasloe", "portal": "modern"},
    {"course": "Bearna Golf Club", "area": "Bearna", "slug": "bearna", "booking_url": "https://www.bearnagolfclub.com/book-a-tee-time/", "portal": "manual"},
]


def _weekend_dates():
    from galway_events.weather import next_weekend_dates
    return sorted(next_weekend_dates())


def _select_portal_date(page, day):
    """Pick `day` in the portal's calendar widget (the ?date= URL parameter is ignored)."""
    page.locator("#desktop-teesheet-filter-datepicker").click()
    cell = page.locator(f".vc-day.id-{day.isoformat()} span").first
    for _ in range(3):
        if cell.count():
            break
        page.locator(".vc-arrow.is-right").first.click()
        page.wait_for_timeout(400)
    cell.click(timeout=5000)


def _fetch_modern_teesheets(courses, dates, timeout_ms=30000):
    """Drive each modern BRS visitor portal in a headless browser and keep the
    tee-sheet JSON the page itself requests. Returns {(slug, iso_date): sheet|error}."""
    out = {}
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {(c["slug"], d.isoformat()): {"error": "playwright_not_installed"} for c in courses for d in dates}
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                for course in courses:
                    page = browser.new_page()
                    caught = {}

                    def on_response(resp, caught=caught):
                        if "/api/casualBooking/teesheet" in resp.url and resp.status == 200:
                            try:
                                data = (resp.json() or {}).get("data") or {}
                                if data.get("tee_date"):
                                    caught[data["tee_date"]] = data
                            except Exception:
                                pass

                    page.on("response", on_response)
                    try:
                        page.goto(course["booking_url"], wait_until="networkidle", timeout=timeout_ms)
                        for day in dates:
                            iso = day.isoformat()
                            if iso not in caught:
                                try:
                                    _select_portal_date(page, day)
                                    for _ in range(20):
                                        if iso in caught:
                                            break
                                        page.wait_for_timeout(250)
                                except Exception as exc:
                                    logging.info("Golf date select failed %s %s: %s", course["course"], iso, type(exc).__name__)
                            out[(course["slug"], iso)] = caught.get(iso) or {"error": "teesheet_not_returned"}
                    except Exception as exc:
                        logging.info("Golf portal load issue %s: %s", course["course"], type(exc).__name__)
                        for day in dates:
                            out.setdefault((course["slug"], day.isoformat()), caught.get(day.isoformat()) or {"error": f"portal_{type(exc).__name__}"})
                    finally:
                        page.close()
            finally:
                browser.close()
    except Exception as exc:
        logging.exception("Playwright tee-sheet fetch failed")
        for c in courses:
            for d in dates:
                out.setdefault((c["slug"], d.isoformat()), {"error": f"playwright_{type(exc).__name__}"})
    return out


def _slots_from_teesheet(sheet, booking_url):
    """Two-ball slots from a BRS tee sheet: >=2 free places and an 18-hole standard fee."""
    slots = []
    for tt in sheet.get("tee_times") or []:
        places = tt.get("slots") or {}
        free = sum(1 for v in places.values() if str((v or {}).get("status", "")).lower() == "available")
        if free < 2 or not tt.get("time"):
            continue
        fees = [f for f in tt.get("green_fees") or [] if not f.get("package_enabled")]
        fees = [f for f in fees if str(f.get("num_holes") or "18") == "18"] or fees
        fee = next((f for f in fees if str(f.get("type", "")).lower() == "standard"), fees[0] if fees else None)
        if not fee:
            continue
        try:
            each, pair = float(fee["green_fee1_ball"]), float(fee["green_fee2_ball"])
        except (KeyError, TypeError, ValueError):
            continue
        slots.append({
            "time": str(tt["time"])[:5], "players": 2, "price_eur": round(each, 2),
            "price_total_eur": round(pair, 2), "booking_url": booking_url,
            "verified_at": datetime.now(TZ).isoformat(), "source": "BRS visitor portal tee sheet",
        })
    return sorted(slots, key=lambda x: x["time"])


def _check_course(course, target_date, teesheets):
    result = {
        "course": course["course"], "area": course["area"], "date": target_date.isoformat(),
        "slots": [], "booking_url": course["booking_url"], "availability_checked": False,
        "status": "manual_booking_only",
        "availability_note": "The club's tee sheet is not machine-readable; use the visitor booking page.",
    }
    if course["portal"] != "modern":
        return result
    sheet = teesheets.get((course["slug"], target_date.isoformat())) or {}
    if sheet.get("error"):
        result.update(status="source_error", availability_note=f"Visitor portal tee sheet could not be read ({sheet['error']}).")
        return result
    result["availability_checked"] = True
    result["slots"] = _slots_from_teesheet(sheet, course["booking_url"])
    if result["slots"]:
        result.update(status="verified_two_ball_slots", availability_note="Visitor portal tee sheet lists two-ball availability and price; recheck before booking.")
    else:
        result.update(status="checked_no_verifiable_two_ball", availability_note="Visitor portal tee sheet checked: no tee time with two free places on this date.")
    return result


def search_weekend_golf(forecasts):
    """Read every club's tee sheet for the briefing weekend, then attach weather scores."""
    from galway_events.weather import score_day

    dates = _weekend_dates()
    forecast_by_location = {f.get("location"): f for f in forecasts}
    teesheets = _fetch_modern_teesheets([c for c in COURSES if c["portal"] == "modern"], dates)
    results = []
    for day in dates:
        for course in COURSES:
            result = _check_course(course, day, teesheets)
            forecast = forecast_by_location.get("Galway City", {})
            if course["area"] in ("Oughterard", "Bearna"):
                forecast = forecast_by_location.get("Connemara", forecast)
            weather_day = next((d for d in forecast.get("days", []) if d.get("date") == day.isoformat()), None)
            result["weather_score"] = score_day(weather_day, "golf") if weather_day else None
            results.append(result)
            logging.info(
                "Golf course check: course=%s date=%s status=%s slots=%d note=%s",
                result["course"], result["date"], result["status"], len(result["slots"]), result["availability_note"],
            )
    verified = sum(len(x["slots"]) for x in results)
    checked = sum(1 for x in results if x["availability_checked"])
    logging.info("Golf discovery: dates=%s courses=%d checked=%d verified_two_ball_slots=%d",
                 ",".join(d.isoformat() for d in dates), len(COURSES), checked, verified)
    return {
        "enabled": True,
        "dates": [d.isoformat() for d in dates],
        "courses_checked": len(COURSES),
        "pages_checked": checked,
        "verified_slots": verified,
        "results": results,
    }
