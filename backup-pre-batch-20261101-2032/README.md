# Galway Briefing — Seven-day planner + weekend golf

This edition keeps the Raspberry Pi, SQLite, RSS, Ticketmaster, Open-Meteo and Gmail SMTP workflow, and adds:

- Structured local discovery from This is Galway, Galway Tourism, Discover Ireland, Visit Galway, Flirt FM, Marrow and Town Hall Theatre. Broad Eventbrite search results are excluded because they previously mislabelled unrelated online and overseas events as Galway listings.
- A **seven-day Galway planner**: one section for each date Monday through Sunday of the upcoming briefing week, with up to four curated event recommendations per day.
- Strict date validation: an item can only appear under the date in its structured event record. Article publication dates are never treated as event dates. Upcoming events and ticket-sale records remain in SQLite beyond the initial discovery month, so advance announcements are not forgotten.
- No filler: days without enough verified events are explicitly shown as quieter days.
- Separate sections for genuinely new Galway announcements and major Irish ticket-sale alerts.
- Compact weekend weather and activity-specific outdoor recommendations.
- **Weekend golf discovery**: checks eight Galway-area visitor booking portals independently of weather, then ranks any verified two-ball slots by forecast suitability. It only displays a time when the public data exposes the date, time, availability signal, two-player rate and price together.
- The LLM selects and edits supplied event evidence. It cannot invent candidate IDs, event dates or booking URLs.

## Important note on tee-time availability

Golf clubs use different booking systems. BRS documents a public visitor availability URL pattern (`visitor_availability_month.php`) as well as visitor booking pages. Some newer BRS booking portals require JavaScript, and some club booking systems do not expose public tee-sheet data to a simple Python HTTP request. The golf module therefore checks the documented public availability pages where possible, but will not pretend it found slots when it cannot read the live tee sheet. In that case the email explains which part of the public booking data was unavailable; it does not imply that a tee time exists.

The current configured Galway-area courses are Galway Golf Club, Galway Bay, Oughterard, Athenry, Gort, Loughrea, Ballinasloe and Bearna.

## Upgrade an existing installation

Back up the current folder and database first:

```bash
cd /srv/server/appdata
cp -a galway-events galway-events-backup-$(date +%F)
```

Copy the updated project files over the existing installation. **Keep your existing `.env` and `data/events.db`**. Do not replace either with the example file or an empty database.

Install dependencies:

```bash
cd /srv/server/appdata/galway-events
.venv/bin/pip install -r requirements.txt
```

Keep your existing Gmail settings and SQLite database. Choose an AI provider in `.env`; Groq is the default:

```ini
AI_PROVIDER=groq
AI_MODEL=openai/gpt-oss-20b
GROQ_API_KEY=your_groq_api_key
MAX_AI_INPUT_CANDIDATES=30
TICKETMASTER_API_KEY=your_ticketmaster_developer_key
FORECAST_DAYS=10
SEND_EMPTY_DIGEST=1
```

## Interchangeable AI providers

The editorial layer is provider-independent. It calls `ai_providers.py`, which returns JSON text; the same validation in `ai_editor.py` is then applied regardless of vendor.

Supported settings:

- **Groq (default):** `AI_PROVIDER=groq`, `GROQ_API_KEY=...`, `AI_MODEL=openai/gpt-oss-20b`. Groq uses its OpenAI-compatible Chat Completions endpoint and JSON mode. The GPT-OSS 20B model supports Groq structured outputs; the current adapter uses JSON mode plus local validation for compatibility. Free-tier quotas and model availability are controlled by Groq and can change.
- **OpenAI:** `AI_PROVIDER=openai`, `OPENAI_API_KEY=...`, `AI_MODEL=gpt-4o-mini`.
- **Gemini:** `AI_PROVIDER=gemini`, `GEMINI_API_KEY=...`, `AI_MODEL=gemini-2.5-flash`, using Google's OpenAI-compatible endpoint.
- **Claude:** `AI_PROVIDER=anthropic`, `ANTHROPIC_API_KEY=...`, and set `AI_MODEL` to a currently available Claude model. This uses Anthropic's native Messages API.
- **Other OpenAI-compatible services:** `AI_PROVIDER=openai_compatible`, `AI_BASE_URL=...`, `AI_API_KEY=...`, `AI_MODEL=...`.

To switch providers, change `AI_PROVIDER`, the matching provider key, and `AI_MODEL` in `.env`. No changes to event collection, the database, golf, weather or Gmail code are required. Never commit `.env` or share API keys. The Python fallback remains available if the selected provider is unconfigured or unavailable.

Groq documentation: https://console.groq.com/docs/models and https://console.groq.com/docs/rate-limits. Check your account's current limits rather than assuming the free tier is unlimited.

Golf checks visitor-facing booking pages, not private/member tee sheets. It only reports a slot when the page exposes the target date, time, availability, explicit two-player rate and price together. Modern BRS/GolfNow pages may render the tee sheet in JavaScript; if no public data is available to the HTTP reader, the email reports that limitation instead of inventing availability. Weather is used to rank verified times, not to suppress the search. Scores are planning heuristics, not course-condition or safety ratings.

Ticketmaster requires a developer API key. Create one at https://developer.ticketmaster.com/ and add it as `TICKETMASTER_API_KEY` in `.env`. The app queries Galway separately from the Ireland-wide feed. If the key is absent or rejected, the log now states this explicitly.

`SEND_EMPTY_DIGEST=1` ensures the daily email still arrives on quiet event days, with the full seven-day planner and any weather/golf opportunities.

## Weekly Monday schedule

The briefing is designed to be sent once a week on Monday morning and always
covers Monday through Sunday. If you run it manually between Tuesday and Sunday,
it previews the following Monday-Sunday week.

Example cron entry for Monday at 07:00 (Europe/Dublin server timezone):

```cron
0 7 * * 1 cd /srv/server/appdata/galway-events && uv run main.py >> logs/cron.log 2>&1
```

Check the server timezone with `timedatectl`. If the Pi is not set to
`Europe/Dublin`, configure the system timezone or use an appropriate cron
timezone setting supported by your cron implementation.

## Test

```bash
cd /srv/server/appdata/galway-events
.venv/bin/python -m compileall .
.venv/bin/python main.py
```

Inspect logs:

```bash
tail -n 120 logs/events.log
```

Cron can remain daily at 07:00:

```cron
0 7 * * 1 cd /srv/server/appdata/galway-events && uv run main.py >> logs/cron.log 2>&1
```

## Current discovery limitations

The LLM is an editor, not a source of truth. It selects from RSS, Ticketmaster and the configured event-calendar pages collected by the script. The daily planner can only place an event on a specific day when a source provides a structured event date. The current source coverage still needs expansion to official venue, organiser, theatre, sports and recurring weekly listings to reliably fill more days. The script intentionally shows quiet days rather than making up events.

The weekend golf module currently supports public BRS visitor-availability pages plus direct visitor booking links. It does not log into member accounts, bypass booking controls, reserve a tee time or submit payment. Availability must be reconfirmed on the club's official booking page.

Weather recommendations are planning aids only. They do not include official ferry status, tides, surf forecasts, course closures, mountain conditions or safety warnings. Check the relevant operator/club and official safety advice before travelling.


## OpenRouter as the second provider

OpenRouter is available as an alternative to the default Groq provider. It uses
the OpenAI-compatible endpoint `https://openrouter.ai/api/v1`.

Create an API key at https://openrouter.ai/keys, then set:

```ini
AI_PROVIDER=openrouter
AI_MODEL=openrouter/free
OPENROUTER_API_KEY=your_openrouter_key
```

The `openrouter/free` model ID routes each request to an available free model.
Free model availability and rate limits vary. You can instead choose a specific
model ID from https://openrouter.ai/models (including a `:free` variant where
available). Do not assume that every free model supports every response format.

To switch back to Groq, set `AI_PROVIDER=groq` and configure `GROQ_API_KEY`.
No Python code changes are needed. Only one provider key is required for the
provider selected in `.env`.


## Groq GPT-OSS compatibility fix

The Groq adapter intentionally does not send `reasoning_format=hidden` because
the installed OpenAI Python SDK rejects that parameter locally with
`TypeError: Completions.create() got an unexpected keyword argument
'reasoning_format'`. It sends `reasoning_effort=low` for GPT-OSS instead.
The application logs the selected provider, model and endpoint (never the API key).


## Low-token AI prompt sizing

The full local candidate pool remains available to the email renderer. Only the
AI evidence payload is capped separately by `MAX_AI_INPUT_CANDIDATES` (default
20, allowed 12-32). The selector round-robins dated events across the seven
planner days, then fills remaining capacity with other recent leads. Descriptions
and metadata are shortened before transmission. The log reports the full count,
AI count, and prompt character count. The output budget is 1,800 tokens.


## Galway local discovery rebuild (November 2026)

The broad Eventbrite Galway search page has been removed from the source list.
It previously surfaced German-language and online-only events which were
incorrectly assigned a Galway location. Historical records from that source
are rejected by the editorial quality gate.

Additional local sources now include:
- Visit Galway's events calendar and live-show listings
- Flirt FM's Galway community events calendar
- Marrow's Galway live-gig listings
- Town Hall Theatre's current-month programme
- The dedicated Celtic Tales / Crane Bar listing
- Dangan House's What's On and Tearooms pages
- Existing This is Galway and Galway Tourism calendars

The Flirt FM parser reads the page's day-grouped listings and carries the
visible weekday/date into each event. Other sources still require explicit
dates or a source-supported recurring schedule. The system does not turn an
article's publication date into an event date.

The AI editor now receives source names as evidence, ranks events using
source quality and local venue context, and rejects online-only, foreign,
generic category-page and low-value generic listings before selection.
The full local email database is retained; only editorial candidates are
filtered. The fallback uses the same local-event checks.

Dangan House is included as a venue watchlist source. Its public Tearooms page
confirms evening events including classic film screenings, but does not by
itself confirm a dated screening or current ticket price. The email therefore
labels it as a watchlist lead unless a dated event is actually found.

The golf reader now checks both documented legacy BRS availability pages and current BRS/GolfNow visitor portals. It still cannot read every JavaScript-rendered tee sheet through plain HTTP; those courses are clearly reported as not machine-readable rather than being treated as available. It does not log into member accounts, bypass booking controls, reserve a tee time or submit payment.

## 2026-11 discovery and golf rebuild

- Ticketmaster Discovery API now queries Galway and Ireland separately, paginates results, captures public on-sale dates, and logs an actionable error when the API key is missing or invalid. Add `TICKETMASTER_API_KEY=...` to `.env` (never paste the key into chat). A free developer key is obtained from the Ticketmaster Developer Portal.
- Galway and Ireland announcement RSS searches are separate from the weekly event-calendar feeds. The AI evidence selector reserves capacity for fresh local and national announcement leads so they are not crowded out by routine listings.
- The event-card parser rejects taxonomy/category URLs and no longer interprets two unrelated dates in a calendar wrapper as a multi-day event. It prefers event-specific title metadata and the closest card container.
- Weekend weather/outdoor recommendations now target the next Saturday and Sunday. A Sunday digest no longer mixes today's weather with next Saturday.
- Golf now checks eight Galway-area visitor booking portals, including BRS legacy availability pages and modern BRS/GolfNow visitor portals. It reports a two-ball only when the public data explicitly exposes a date, time, availability signal, two-player rate and price. Modern BRS pages are JavaScript-rendered; where their public tee sheet is not exposed to the HTTP reader, the digest says so rather than fabricating slots. Booking pages are retained as sources, not presented as availability.
