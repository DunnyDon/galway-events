# Galway Briefing

A weekly email for Galway: a day-by-day planner for the coming Monday–Sunday week, new Galway announcements, notable Irish events, weekend weather and outdoor ideas, and verified weekend two-ball golf tee times.

It runs on a Raspberry Pi (SQLite, Gmail SMTP) but works anywhere Python 3.13 does. An AI model only *selects and words* items from collected evidence; dates, venues, prices and links always come from the source records, and every item the model returns is validated against them.

## Setup

```bash
uv sync                                   # installs the galway_events package and its dependencies
uv run playwright install --with-deps chromium   # golf and St Nicholas' need a headless browser
cp .env.example .env                      # then fill in the values
```

Keep your real `.env` and `data/events.db` when upgrading; never replace them with the examples.

**Project root.** The code lives in `src/galway_events/`. Everything you edit or that is created at run time stays in the project root, the directory you run the command from: `.env`, `data/events.db`, `logs/`, `output/`, `local_series.json` and `indoor_ideas.json`. Set `GALWAY_HOME=/path/to/project` to run from somewhere else.

**macOS note.** If `uv run` fails with `ModuleNotFoundError: No module named 'galway_events'` and the project is under `~/Desktop` or `~/Documents`, macOS (iCloud) is flagging the virtualenv's `.pth` files as hidden and Python 3.13 skips them. Keep the virtualenv outside the synced folder: `export UV_PROJECT_ENVIRONMENT=$HOME/.venvs/galway-events` (add it to your shell profile), then `uv sync`. `tests/test_package.py` fails when the install is broken like this. The Raspberry Pi is not affected.

`.env` essentials: Gmail SMTP settings (`SMTP_*`, `EMAIL_FROM`, `EMAIL_TO`), `TICKETMASTER_API_KEY` (free from developer.ticketmaster.com), and an AI provider (`AI_PROVIDER`, `AI_MODEL`, and the matching key). Everything else is optional and documented in `.env.example`.

**New-listing alerts:** the Tickets block also lists up to 5 Galway ticketed events (Eventbrite, Town Hall Theatre, Marrow) first listed in the last 7 days. The first run after deploying only records what exists, so these start appearing from the second run.

**Run health:** each source is retried once on error. On a real `--send` run, problems (a source failing or returning 0 items, AI fallback, fewer than `HEALTH_MIN_WEEK_EVENTS` (default 5) events this week, no golf tee times, empty weather) and crashes are emailed to the owner only (`ALERT_TO`, default `EMAIL_FROM`), never to `EMAIL_TO`. A preview run prints them instead.

## Running

```bash
uv run galway-briefing          # preview only: writes output/galway-briefing-preview.html, sends nothing
uv run galway-briefing --send   # sends the email
uv run python -m unittest discover -s tests   # tests
```

The briefing covers Monday–Sunday. Run on a Monday it covers that week; run any other day it previews the following week. A run takes about four minutes, mostly pacing between AI requests.

Weekly cron on the Pi (the server timezone should be Europe/Dublin; check with `timedatectl`):

```cron
55 6 * * 1 cd /srv/server/appdata/galway-events && scripts/pi-update.sh >> logs/update.log 2>&1 || .venv/bin/galway-briefing --alert "Pi update failed: the previous version will run"
0 7 * * 1 cd /srv/server/appdata/galway-events && .venv/bin/galway-briefing --send >> logs/cron.log 2>&1
```

Progress and failures are logged to `logs/events.log`.

**CI and deploys.** GitHub Actions runs the unit tests on every pull request and every push to `main` (`.github/workflows/tests.yml`). At 06:55 on Mondays the Pi runs `scripts/pi-update.sh` (`git pull --ff-only` then `uv sync --frozen`); if that fails you get an owner alert (`ALERT_TO`) and the previously installed version still sends the briefing at 07:00. The Pi must have been set up with a clone of this repository (it is public, so HTTPS works) and `uv` installed. For a one-off move of an existing Pi to this layout, run `scripts/pi-cutover-wizard.sh` on the Pi (it backs up, installs `uv`, clones, restores your data, previews, tests the alert and switches the cron after confirming each step); delete it afterwards.

## How it works

Module names in this section are relative to `src/galway_events/`.

| Stage | Code | Notes |
|---|---|---|
| Collect | `src/galway_events/sources/` | Local calendars (This is Galway, Galway Tourism, Flirt FM, Marrow, Town Hall Theatre, Dangan House, Visit Galway), Eventbrite Ireland, Ticketmaster API, Google News RSS searches, local media (This is Galway, Galway Daily, and Galway Bay FM, Connacht Tribune and Galway Advertiser via site-restricted Google News), St Nicholas' Collegiate Church calendar, Sheridans Cheesemongers wine tastings, tracked-team sport fixtures, plus `local_series.json` |
| Store | `database.py` | SQLite `data/events.db`, additive migrations, junk records quarantined not deleted |
| Merge | `event_identity.py` | Collapses the same event seen on several sources |
| Weather and golf | `weather.py`, `golf.py` | Both target the Saturday/Sunday of the briefing week |
| Edit | `editorial/`, `ai_split.py`, `ai_providers.py` | Candidate selection (`classify`, `pools`), AI picks (`pipeline`, `payload`, `prompts`), validation (`validate`), Python fallback (`fallback`) |
| Render and send | `mail/`, `cli.py` | HTML email sections (`planner`, `sections`, `tickets`, `cards`), `render`, Gmail SMTP (`send`) |

### Recurring local events and repeat suggestions

`local_series.json` lists known weekly events that have no scrapeable calendar (currently Celtic Tales storytelling at The Crane Bar, Thursdays 19:30, confirmed on its Eventbrite page). Each entry has a `weekday`, `time`, optional `until` date (the last date of a run; Celtic Tales runs March to December), venue, description and URL, and is expanded into dated occurrences. Entries with `fallback_for` are only used if that live source returns nothing (the Sheridans wine nights are read live from their events page, with real dates, themes and prices).

Recurring events get no default boost and are **not suggested every week**: when you send a briefing, the recurring events it featured are remembered (table `briefing_history`; previews don't count), and for the next three weeks they are ranked down and flagged to the AI so they only appear if clearly better than the alternatives.

St Nicholas' Collegiate Church is read from stnicholas.ie/events with Playwright (the site blocks plain HTTP clients); Fever's Galway Candlelight pages are the fallback.

### Weather-linked planning

Each day in the planner shows its Galway City forecast. The AI is told each day's weather so it favours plausibly indoor events on wet or windy days (it may not claim a venue is indoors unless the listing says so). A day is "wet" at 60% or more rain probability, or 3 mm or more, and gets one **Wet day idea**. The idea varies: live sport or a TV event that day, the day's own best indoor event, two films at Eye Cinema (linked to its showtimes), or an indoor attraction. The choice rotates by date, so consecutive days and weeks differ.

`indoor_ideas.json` is yours to edit:

- `tv`: shown on its `date` in any weather, and under "On TV soon" for three weeks beforehand. The **Late Late Toy Show** is there with `date: null` because RTÉ had not confirmed the 2026 date; set it (usually a Friday in late November or early December) and it will appear.
- `attractions`: rotated as indoor ideas. Keep descriptions general; nothing is checked against opening hours.

Tracked fixtures that name a broadcaster (for example "Live on TG4") also count as TV ideas. Pálás and Odeon block automated clients, and only Eye Cinema's now-playing list (not times) is read.

### Tickets

The Tickets section lists sales that opened in the last 7 days and sales opening in the next 21, from the sale dates in Ticketmaster's event records (a top-level `sales` field; the 1900-01-01 placeholder for "always on sale" is ignored). A tour or multi-night run is one row, and Galway venues come first. Ticketmaster is pulled in four date windows so far-future tours (for example next summer's stadium dates) are included.

### Sport

`sources/sport.py` reads fixtures for the teams the briefing follows and shows them in a dedicated **Sport** section from today to the end of the briefing week. They are structured records rather than AI picks, so a tracked fixture cannot be dropped.

| Team | Source |
|---|---|
| Salthill-Knocknacarra and other Galway GAA (club and county) | HoganStand's fixtures page, filtered to Galway-tagged teams |
| Connacht Rugby (men) | connachtrugby.ie/fixtures; the women's page is read too and is currently empty |
| Ireland Rugby men and women | irishrugby.ie fixture lists (ids 91 and 106) |
| Galway United | galwayunitedfc.ie/fixtures. The season has ended, so the layout of upcoming rows is unverified; results are skipped |

To follow another team, add a parser or a filter in `src/galway_events/sources/sport.py`.

### Golf

Most clubs use BRS's JavaScript visitor portal. `golf.py` opens each portal with Playwright, selects the day in the page's calendar and keeps the tee-sheet JSON the page itself requests. A time is shown only with at least two free places and a green fee for two. Galway Golf Club and Bearna have no readable tee sheet and get a booking link only. Nothing is ever booked or paid for, and availability must be rechecked on the club's site.

### AI providers

Set `AI_PROVIDER` to `groq` (default), `openrouter`, `openai`, `gemini`, `anthropic` or `openai_compatible`, plus `AI_MODEL` and the key. If no key is set, or every request fails, the email falls back to a Python-only selection.

- **Split mode** (`AI_SPLIT_CALLS=1`, default): one small request per day with listings plus one overview request, paced under `AI_TPM_LIMIT`. This is what makes Groq's free 8,000 tokens-per-minute tier workable.
- **Single request** (`AI_SPLIT_CALLS=0`): one prompt trimmed to `AI_MAX_REQUEST_CHARS`, with a smaller retry on HTTP 413. Use with a provider that has a large limit.

## Known limits

- The model is an editor, not a source of truth. Quiet days stay quiet rather than being padded.
- Ticket alerts only cover sale dates published in Ticketmaster records; other sellers (for example Eventbrite or club websites) are not covered, and on-sale news from the press appears as announcement leads instead.
- Fever and some calendars list only the next date of a run; Discover Ireland loads its events client-side and is not read.
- The Connacht Tribune blocks automated clients, so only its headlines arrive (through Google News). News articles carry no event date, so they appear as announcements, not on a specific day.
- Weather scores are planning aids, not safety advice. Check official mountain, marine and ferry information before travelling.
