import json
import sqlite3
import sys
import tempfile
import types
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

try:
    import feedparser  # noqa: F401
except ImportError:
    sys.modules['feedparser'] = types.SimpleNamespace(parse=lambda *a, **k: types.SimpleNamespace(entries=[]))
if 'galway_events.ai_providers' not in sys.modules:
    sys.modules['galway_events.ai_providers'] = types.SimpleNamespace(generate_json=lambda *a, **k: None)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from bs4 import BeautifulSoup
from galway_events import database
from galway_events.editorial.classify import _is_galway_announcement_lead, _is_national_ticket_lead, _is_national_event, _is_national_announcement_lead, _published_recently, _is_bad_event, _is_local_event
from galway_events.editorial.dates import _week_dates, _event_day
from galway_events.editorial.pools import _pool_candidates, _select_ai_candidates
from galway_events.editorial.validate import validate_editorial, _source_grounded_pick
from galway_events.config import TZ
from galway_events.mail import render_email
from galway_events.mail.sections import _golf_block
from galway_events.event_identity import canonicalize_events
from galway_events.golf import _check_course, _slots_from_teesheet
from galway_events.sources.ticketmaster import _event_record
from galway_events.sources.web_events import _clean_event_title, _occurrence_dates, _card_events
from galway_events.weather import next_weekend_dates, weekend_opportunities


class RebuildTests(unittest.TestCase):
    def test_title_cleanup_removes_taxonomy_and_duplicate(self):
        anchor = BeautifulSoup(
            '<a href="https://thisisgalway.ie/events/galway-film-fleadh-2027/">'
            'Galway Film Fleadh 2027 Galway Film Fleadh 2027 FESTIVAL , FILM Jul 06, 2027</a>',
            'html.parser'
        ).a
        self.assertEqual(_clean_event_title(anchor), 'Galway Film Fleadh 2027')

    def test_unrelated_dates_are_not_a_multi_day_range(self):
        dates = _occurrence_dates('Listing updated 04 Nov 2026. Galway Film Fleadh 2027 runs 06 Jul 2027.')
        self.assertEqual(dates, [date(2027, 7, 6)])

    def test_explicit_date_range_is_preserved(self):
        dates = _occurrence_dates('Generation Fleadh runs 4-8 November 2027')
        self.assertEqual(dates, [date(2027, 11, d) for d in range(4, 9)])

    def test_taxonomy_links_are_not_events(self):
        html = '''<div><a href="https://thisisgalway.ie/events-type/galway-film-fleadh-2027/">Galway Film Fleadh 2027 FESTIVAL, FILM Jul 06, 2027</a><span>04 Nov 2026</span></div>'''
        self.assertEqual(
            _card_events(BeautifulSoup(html, 'html.parser'), 'This is Galway events',
                         'https://thisisgalway.ie/events-galway/', '2026-11-01T00:00:00+00:00'),
            []
        )

    def test_multiday_calendar_card_becomes_one_record(self):
        html = '''<div class="event-card"><a href="/events/generation-fleadh">Generation Fleadh</a><p>Generation Fleadh runs 4-8 November 2027</p></div>'''
        events = _card_events(BeautifulSoup(html, 'html.parser'), 'This is Galway events',
                              'https://thisisgalway.ie/events-galway/', '2026-11-01T00:00:00+00:00')
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['event_date'][:10], '2027-11-04')
        self.assertEqual(events[0]['event_end_date'], '2027-11-08')

    def test_canonicaliser_merges_old_expanded_multiday_occurrences(self):
        rows = []
        for day in range(4, 9):
            rows.append({
                'fingerprint': f'old-{day}', 'title': 'Generation Fleadh',
                'event_date': f'2026-11-{day:02d}', 'raw_date_text': '2026-11-04 to 2026-11-08',
                'url': 'https://example.ie/generation-fleadh', 'source': 'This is Galway events',
                'location': 'Galway City / County (local calendar)',
            })
        result = canonicalize_events(rows)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['event_date'][:10], '2026-11-04')
        self.assertEqual(result[0]['event_end_date'], '2026-11-08')
        self.assertEqual(len(result[0]['source_fingerprints']), 5)

    def test_canonicaliser_merges_minor_title_variation_with_same_event(self):
        rows = [
            {'fingerprint': 'a', 'title': 'The Generation Fleadh', 'event_date': '2026-11-04',
             'url': 'https://example.ie/a', 'location': 'Galway, Ireland'},
            {'fingerprint': 'b', 'title': 'Generation Fleadh', 'event_date': '2026-11-04',
             'url': 'https://example.ie/b', 'location': 'Galway, Ireland'},
        ]
        self.assertEqual(len(canonicalize_events(rows)), 1)

    def test_same_title_same_day_different_times_remain_distinct(self):
        rows = [
            {'fingerprint': 'a', 'title': 'The Same Show', 'event_date': '2026-11-04T18:00:00',
             'url': 'https://example.ie/a', 'location': 'Town Hall Theatre, Galway'},
            {'fingerprint': 'b', 'title': 'The Same Show', 'event_date': '2026-11-04T21:00:00',
             'url': 'https://example.ie/b', 'location': 'Town Hall Theatre, Galway'},
        ]
        result = canonicalize_events(rows)
        self.assertEqual(len(result), 2)
        self.assertEqual(len({x['fingerprint'] for x in result}), 2)

    def test_canonicaliser_does_not_merge_different_dates_or_locations(self):
        rows = [
            {'fingerprint': 'a', 'title': 'The Same Show', 'event_date': '2026-11-04',
             'url': 'https://one.ie/a', 'location': 'Galway, Ireland'},
            {'fingerprint': 'b', 'title': 'The Same Show', 'event_date': '2026-11-14',
             'url': 'https://two.ie/b', 'location': 'Dublin, Ireland'},
        ]
        self.assertEqual(len(canonicalize_events(rows)), 2)


    def test_canonicaliser_groups_repeated_occurrences_as_one_recurring_listing(self):
        rows = [
            {'fingerprint': 'r1', 'title': 'Weekly Trad Session', 'event_date': '2026-11-03T20:00:00',
             'url': 'https://example.ie/whats-on', 'source': 'Flirt FM Galway events',
             'location': 'The Crane Bar, Galway'},
            {'fingerprint': 'r2', 'title': 'Weekly Trad Session', 'event_date': '2026-11-10T20:00:00',
             'url': 'https://example.ie/whats-on', 'source': 'Flirt FM Galway events',
             'location': 'The Crane Bar, Galway'},
        ]
        result = canonicalize_events(rows)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['recurrence'], 'Multiple dates')
        self.assertIsNone(result[0].get('event_end_date'))
        self.assertEqual(result[0]['occurrence_dates'], ['2026-11-03', '2026-11-10'])

    def test_multiday_event_that_overlaps_week_is_assigned_once_to_monday(self):
        dates = _week_dates()
        if dates[0].day > 1:
            previous = dates[0] - timedelta(days=2)
            event = {'event_date': previous.isoformat(), 'event_end_date': (dates[0] + timedelta(days=1)).isoformat()}
            self.assertEqual(_event_day(event), dates[0])

    def test_outdoor_recommendations_never_use_galway_city(self):
        target = next(iter(next_weekend_dates())).isoformat()
        forecasts = [
            {'location': 'Galway City', 'days': [{'date': target, 'max': 12, 'rain_probability': 5, 'rain_mm': 0, 'wind_kmh': 5, 'gust_kmh': 10, 'code': 1}]},
            {'location': 'Connemara', 'days': [{'date': target, 'max': 11, 'rain_probability': 10, 'rain_mm': 0, 'wind_kmh': 8, 'gust_kmh': 15, 'code': 1}]},
        ]
        recommendations = weekend_opportunities(forecasts)
        self.assertTrue(recommendations)
        self.assertTrue(all(x['location'] != 'Galway City' for x in recommendations))

    def test_golf_slots_need_two_free_places_and_a_two_ball_fee(self):
        def tee(time_, free, fees):
            places = {str(i + 1): {'status': 'Available' if i < free else 'Booked'} for i in range(4)}
            return {'time': time_, 'slots': places, 'green_fees': fees}
        standard = [{'type': 'Standard', 'num_holes': '18', 'green_fee1_ball': '42.50', 'green_fee2_ball': '85.00', 'package_enabled': False}]
        package = [{'type': 'Reduced', 'num_holes': '18', 'green_fee1_ball': '10.00', 'green_fee2_ball': '20.00', 'package_enabled': True}]
        sheet = {'tee_times': [tee('10:20', 4, standard), tee('10:30', 1, standard), tee('10:40', 2, []), tee('10:50', 2, package)]}
        slots = _slots_from_teesheet(sheet, 'https://visitors.brsgolf.com/example')
        self.assertEqual([x['time'] for x in slots], ['10:20'])      # one free place, no fee, package-only: all rejected
        self.assertEqual((slots[0]['players'], slots[0]['price_eur'], slots[0]['price_total_eur']), (2, 42.5, 85.0))

    def test_golf_course_status_reflects_what_was_read(self):
        modern = {'course': 'Gort', 'area': 'Gort', 'slug': 'gort', 'booking_url': 'https://x', 'portal': 'modern'}
        manual = dict(modern, portal='manual')
        day = date(2026, 11, 21)
        self.assertEqual(_check_course(manual, day, {})['status'], 'manual_booking_only')
        self.assertEqual(_check_course(modern, day, {('gort', '2026-11-21'): {'error': 'teesheet_not_returned'}})['status'], 'source_error')
        empty = _check_course(modern, day, {('gort', '2026-11-21'): {'tee_times': []}})
        self.assertEqual((empty['status'], empty['availability_checked']), ('checked_no_verifiable_two_ball', True))

    def test_golf_email_summarises_verified_slots_per_club_and_day(self):
        slots = [{'players': 2, 'time': f'{8+i:02d}:00', 'price_eur': 40+i, 'verified_at': '2026-11-01T10:00:00+00:00'} for i in range(12)]
        block = _golf_block({'pages_checked': 1, 'courses_checked': 1,
                             'results': [{'course': 'Test Golf Club', 'date': '2026-11-07',
                                          'slots': slots, 'booking_url': 'https://example.ie/book',
                                          'weather_score': 80}]})
        # One compact row per club/day, reporting the full count rather than listing every slot.
        self.assertEqual(block.count('<li'), 1)
        self.assertIn('12 two-ball times', block)
        self.assertIn('from €40.00 pp', block)

    def _weekend_for(self, today_iso):
        from galway_events import weather
        real = weather.datetime
        class Fixed(real):
            @classmethod
            def now(cls, tz=None):
                return real.fromisoformat(today_iso).replace(tzinfo=tz)
        weather.datetime = Fixed
        try:
            return next_weekend_dates()
        finally:
            weather.datetime = real

    def test_sunday_digest_targets_next_weekend(self):
        self.assertEqual(self._weekend_for('2026-11-01T09:00:00'), {date(2026, 11, 7), date(2026, 11, 8)})

    def test_midweek_and_monday_runs_target_the_briefing_weekend(self):
        # Friday 13 Nov previews Mon 16 - Sun 22 Nov; a Monday run covers its own week.
        self.assertEqual(self._weekend_for('2026-11-13T09:00:00'), {date(2026, 11, 21), date(2026, 11, 22)})
        self.assertEqual(self._weekend_for('2026-11-16T07:00:00'), {date(2026, 11, 21), date(2026, 11, 22)})

    def test_announcement_leads_are_reserved_for_ai(self):
        now = datetime.now(TZ).isoformat()
        local = {
            'fingerprint': 'l1', 'source': 'Galway announced events',
            'title': 'Galway announces new comedy festival', 'description': 'Tickets go on sale soon',
            'location': 'Galway search result (venue unverified)', 'first_seen': now,
            'published_at': now, 'event_date': None, 'url': 'https://example.com/a'
        }
        national = {
            'fingerprint': 'n1', 'source': 'Ticketmaster Ireland',
            'title': 'Irish tour announced', 'description': 'Tickets on sale',
            'location': '3Arena, Dublin, Ireland', 'first_seen': now,
            'published_at': now, 'event_date': None, 'url': 'https://www.ticketmaster.ie/event/123',
            'general_sale_date': (datetime.now(TZ) + timedelta(days=4)).isoformat()
        }
        self.assertTrue(_is_galway_announcement_lead(local))
        self.assertTrue(_is_national_ticket_lead(national))
        selected = _select_ai_candidates([local, national], _week_dates())
        self.assertEqual({x['fingerprint'] for x in selected}, {'l1', 'n1'})

    def test_first_seen_does_not_count_as_announcement_date(self):
        now = datetime.now(TZ).isoformat()
        self.assertFalse(_published_recently({'first_seen': now, 'published_at': None}))

    def test_national_ticketmaster_events_are_selected(self):
        event = {'fingerprint': 'tm1', 'source': 'Ticketmaster Ireland', 'title': 'Ireland Rugby International',
                 'category': 'Sports', 'event_date': (datetime.now(TZ) + timedelta(days=30)).date().isoformat(),
                 'location': 'Aviva Stadium, Dublin, Ireland', 'url': 'https://ticketmaster.ie/event/1'}
        self.assertTrue(_is_national_event(event))
        result = validate_editorial({
            'intro': '', 'daily_schedule': [], 'national_events': [
                {'candidate_id': 'tm1', 'summary': 'International rugby fixture.', 'why_pick': 'Major sport.', 'status': 'confirmed_listing'}
            ], 'new_announcements': [], 'national_ticket_alerts': [], 'weekend_note': ''
        }, [event])
        self.assertEqual(len(result['national_events']), 1)

    def test_ticketmaster_extracts_presale_general_sale_and_price(self):
        now = datetime.now(TZ).isoformat()
        item = {
            'id': '123', 'name': 'Example Dublin Concert', 'url': 'https://ticketmaster.ie/event/123',
            'dates': {
                'start': {'localDate': '2027-05-01', 'localTime': '19:30'},
                'sales': {
                    'public': {'startDateTime': '2026-11-10T09:00:00Z'},
                    'presales': [{'name': 'Artist Presale', 'startDateTime': '2026-11-08T09:00:00Z'}],
                }
            },
            '_embedded': {'venues': [{'name': '3Arena', 'city': {'name': 'Dublin'}, 'country': {'name': 'Ireland'}}]},
            'priceRanges': [{'currency': 'EUR', 'min': 45, 'max': 85}],
        }
        event = _event_record(item, 'ireland', now)
        self.assertEqual(event['presale_name'], 'Artist Presale')
        self.assertTrue(event['presale_date'].startswith('2026-11-08'))
        self.assertTrue(event['general_sale_date'].startswith('2026-11-10'))
        self.assertEqual(event['ticket_price'], '€45–€85')
        self.assertEqual(event['venue'], '3Arena')

    def test_ticket_alerts_render_structured_sale_details(self):
        now = datetime.now(TZ)
        event = {
            'fingerprint': 'tm2', 'source': 'Ticketmaster Ireland', 'title': 'Example Dublin Concert',
            'url': 'https://ticketmaster.ie/event/2', 'event_date': '2027-05-01T19:30:00',
            'location': '3Arena, Dublin, Ireland', 'venue': '3Arena', 'ticket_price': '€45–€85',
            'presale_name': 'Artist Presale', 'presale_date': (now + timedelta(days=2)).isoformat(),
            'general_sale_date': (now + timedelta(days=4)).isoformat(), 'verified_at': now.isoformat(),
        }
        html = render_email({'daily_schedule': [], 'national_events': [], 'new_announcements': [],
                             'national_ticket_alerts': []}, [event], [], [], ai_enabled=False)
        self.assertIn('Artist Presale', html)
        self.assertIn('General sale', html)
        self.assertIn('€45–€85', html)
        self.assertNotIn('Where everything is', html)
        self.assertNotIn('Source coverage', html)
        self.assertNotIn('Local favourites on our watchlist', html)

    def test_golf_email_explains_when_no_times_were_found(self):
        block = _golf_block({
            'enabled': True, 'courses_checked': 8, 'pages_checked': 6,
            'results': [{'status': 'manual_booking_only'}]
        })
        self.assertIn('none had a time with two free places', block)
        self.assertIn('book those directly', block)
        self.assertIn('No time or green fee', block)

    def test_database_additive_migration_preserves_existing_rows(self):
        original_path = database.DB_PATH
        with tempfile.TemporaryDirectory() as tmp:
            database.DB_PATH = Path(tmp) / 'events.db'
            # Simulate the user's existing pre-migration SQLite schema and row.
            legacy = sqlite3.connect(database.DB_PATH)
            legacy.execute('''CREATE TABLE events (
                id INTEGER PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, title TEXT NOT NULL,
                description TEXT, url TEXT, source TEXT, location TEXT, category TEXT,
                event_date TEXT, sale_date TEXT, published_at TEXT, first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL, raw_date_text TEXT)''')
            now = datetime.now(TZ).isoformat()
            legacy.execute('''INSERT INTO events (fingerprint,title,description,url,source,location,category,
                event_date,sale_date,published_at,first_seen,last_seen,raw_date_text)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                ('legacy-row', 'Legacy Event', 'Existing row', 'https://example.ie/legacy', 'Test',
                 'Galway', 'Music', '2027-01-01', None, None, now, now, None))
            legacy.commit()
            legacy.close()
            conn = database.connect()
            legacy_row = conn.execute("SELECT * FROM events WHERE fingerprint='legacy-row'").fetchone()
            self.assertEqual(legacy_row['title'], 'Legacy Event')
            database.upsert_event(conn, {
                'fingerprint': 'keep-me', 'title': 'Existing Event', 'description': 'Old record',
                'url': 'https://example.ie/event', 'source': 'Test', 'location': 'Galway',
                'category': 'Music', 'event_date': '2027-01-01', 'sale_date': None,
                'published_at': None, 'first_seen': now, 'last_seen': now,
                'event_end_date': '2027-01-03', 'occurrence_dates': ['2027-01-01', '2027-01-02'],
            })
            conn.commit()
            conn.close()
            conn = database.connect()
            row = conn.execute("SELECT * FROM events WHERE fingerprint='keep-me'").fetchone()
            columns = {x['name'] for x in conn.execute('PRAGMA table_info(events)')}
            self.assertEqual(row['title'], 'Existing Event')
            self.assertEqual(row['event_end_date'], '2027-01-03')
            self.assertIn('presale_date', columns)
            self.assertEqual(json.loads(row['occurrence_dates']), ['2027-01-01', '2027-01-02'])
            conn.close()
        database.DB_PATH = original_path


    def test_announcement_without_structured_sale_date_is_not_ticket_alert(self):
        now = datetime.now(TZ).isoformat()
        event = {'fingerprint': 'n2', 'source': 'Ireland announced concerts and tours',
                 'title': 'Irish tour announced', 'description': 'Tickets on sale soon',
                 'published_at': now, 'url': 'https://example.ie/news'}
        self.assertFalse(_is_national_ticket_lead(event))

    def test_candidate_selection_reserves_two_per_day_before_other_sections(self):
        dates = _week_dates()
        rows = []
        for day in dates:
            for n in (1, 2):
                rows.append({'fingerprint': f'{day.isoformat()}-{n}', 'title': f'Galway concert {n}',
                             'description': 'Live music concert', 'source': 'This is Galway events',
                             'location': 'Galway City', 'event_date': day.isoformat(),
                             'url': f'https://example.ie/{day.isoformat()}/{n}'})
        selected = _select_ai_candidates(rows, dates)
        selected_ids = {x['fingerprint'] for x in selected}
        self.assertEqual(len(selected), 14)
        self.assertTrue(all(f'{day.isoformat()}-{n}' in selected_ids for day in dates for n in (1, 2)))

    def test_database_quarantines_clear_junk_without_deleting_rows(self):
        original_path = database.DB_PATH
        with tempfile.TemporaryDirectory() as tmp:
            database.DB_PATH = Path(tmp) / 'events.db'
            conn = database.connect()
            conn.execute("INSERT INTO events (fingerprint,title,first_seen,last_seen,event_date) VALUES (?,?,?,?,?)",
                         ('junk', 'Read more/Add to my Calendar', '2026-11-01', '2026-11-01', '2026-11-04'))
            conn.execute("INSERT INTO events (fingerprint,title,first_seen,last_seen,event_date) VALUES (?,?,?,?,?)",
                         ('future', 'Galway Film Fleadh 2027', '2026-11-01', '2026-11-01', '2026-11-04'))
            conn.execute("INSERT INTO events (fingerprint,title,first_seen,last_seen,event_date) VALUES (?,?,?,?,?)",
                         ('good', 'Total Stone Roses', '2026-11-01', '2026-11-01', '2026-11-06'))
            count = database.quarantine_bad_legacy_events(conn)
            self.assertEqual(count, 2)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM events').fetchone()[0], 3)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM events WHERE quality_status='quarantined'").fetchone()[0], 2)
            conn.close()
            database.DB_PATH = original_path

    def test_run_defaults_to_preview_not_email(self):
        import inspect
        from galway_events import cli
        self.assertFalse(inspect.signature(cli.run).parameters['send_message'].default)

    def test_realistic_galway_eventbrite_listing_is_not_blanket_rejected(self):
        event = {
            'fingerprint': 'eb1', 'source': 'Eventbrite Galway',
            'title': 'David Bushman: Live in Galway', 'description': 'A live comedy show.',
            'url': 'https://www.eventbrite.ie/e/david-bushman-galway-tickets-123',
            'location': 'Roisin Dubh, Galway', 'event_date': '2026-11-05T20:00:00',
        }
        self.assertFalse(_is_bad_event(event))
        self.assertTrue(_is_local_event(event))

    def test_category_page_is_rejected_as_event(self):
        event = {'title': 'CHRISTMAS', 'source': 'This is Galway events',
                 'url': 'https://thisisgalway.ie/events/christmas/',
                 'location': 'Galway City', 'event_date': '2026-11-06'}
        self.assertTrue(_is_bad_event(event))

    def test_same_event_url_merges_title_variants(self):
        rows = [
            {'fingerprint': 'a', 'title': 'Galway Ceili Club', 'event_date': '2026-11-02T19:30:00',
             'url': 'https://www.galwaytourism.ie/event/galway-ceili-club/', 'source': 'Galway Tourism events calendar',
             'location': 'Kennedys Bar, Galway'},
            {'fingerprint': 'b', 'title': 'Irish Dancing Galway', 'event_date': '2026-11-02T19:30:00',
             'url': 'https://www.galwaytourism.ie/event/galway-ceili-club/', 'source': 'Galway Tourism events calendar',
             'location': 'Kennedys Bar, Galway'},
        ]
        self.assertEqual(len(canonicalize_events(rows)), 1)


    def test_national_news_lead_has_its_own_announcement_section(self):
        now = datetime.now(TZ).isoformat()
        lead = {'fingerprint': 'national-lead', 'source': 'Ireland announced concerts and tours',
                'title': 'Irish band announces 2027 national tour',
                'description': 'Concert dates across Dublin, Cork and Limerick.',
                'published_at': now, 'first_seen': now, 'url': 'https://news.example.ie/story',
                'event_date': None, 'location': 'Ireland'}
        self.assertTrue(_is_national_announcement_lead(lead))
        result = validate_editorial({
            'intro': '', 'daily_schedule': [], 'national_events': [], 'new_announcements': [],
            'national_announcements': [{'candidate_id': 'national-lead', 'summary': 'Irish tour announced.',
                                        'why_pick': 'Worth checking for dates.', 'status': 'announcement_lead'}],
            'national_ticket_alerts': [], 'weekend_note': ''
        }, [lead])
        self.assertEqual(len(result['national_announcements']), 1)

    def test_model_cannot_add_unverified_free_entry_claim(self):
        event = {'title': 'Songwriters Open Mic', 'description': 'At Monroe’s Live, Galway.',
                 'location': 'Monroe’s Live, Galway', 'event_date': '2026-11-03T20:00:00'}
        pick = {'candidate_id': 'x', 'summary': 'Free entry at 8pm.', 'why_pick': 'A great free night.',
                'status': 'confirmed_listing'}
        clean = _source_grounded_pick(pick, event)
        self.assertNotIn('free', clean['summary'].lower())
        self.assertNotIn('8pm', clean['summary'].lower())

    def test_model_cannot_add_unverified_ticket_price(self):
        event = {'title': 'Live show', 'description': 'Venue details TBC.', 'event_date': '2026-11-03'}
        pick = {'candidate_id': 'x', 'summary': 'Tickets cost €25.', 'why_pick': 'Great value at €25.',
                'status': 'confirmed_listing'}
        clean = _source_grounded_pick(pick, event)
        self.assertNotIn('€25', clean['summary'])

    def test_town_hall_theatre_listing_parser(self):
        from galway_events.sources.venues import parse_tht_listing, parse_tht_dates
        today = date(2026, 12, 1)
        self.assertEqual(parse_tht_dates('29th Dec - 10th Jan', today), (date(2026, 12, 29), date(2027, 1, 10)))
        markup = ('<ul><li><div><div class="genre MUSIC">MUSIC</div><div class="title"><a href="/4861/mary-coughlan">Mary Coughlan</a></div>'
                  '<div class="date">3<sup>rd</sup> Dec</div><div class="summary"><p>A jazz and blues night.</p></div></div></li>'
                  '<li class="cancelled"><div class="title"><s><a href="/4868/paul-doran">Paul Doran</a></s></div><div class="date">3<sup>rd</sup> Dec</div></li>'
                  '<li><div class="title"><a href="/1/old">Old show</a></div><div class="date">1st Nov</div></li></ul>')
        events = parse_tht_listing(markup, today, 'now')
        self.assertEqual([e['title'] for e in events], ['Mary Coughlan'])
        self.assertEqual(events[0]['url'], 'https://tht.ie/4861/mary-coughlan')
        self.assertIn('Town Hall Theatre', events[0]['location'])

    def test_university_events_keep_public_talks_and_drop_club_training(self):
        from galway_events.sources.venues import parse_university
        def item(title, source, kind, start='2026-12-04T13:30'):
            return {'eventDetailsID': 1, 'title': title, 'calendarSource': source, 'ownerTitle': 'History',
                    'start': start, 'className': f'bg-color-x {kind}   '}
        events = parse_university([item('Public lecture on medieval Galway', 'Staff', 'Seminar'),
                                   item('Int Training', 'Clubs', 'Training'),
                                   item('DJ Soc Weekly Meeting', 'Societies', 'Gatherings'),
                                   item('Past talk', 'Staff', 'Seminar', '2026-11-01T10:00')], date(2026, 12, 1), 'now')
        self.assertEqual([e['title'] for e in events], ['Public lecture on medieval Galway'])

    def test_advertiser_section_and_summary_parsers(self):
        from galway_events.sources.advertiser import parse_section, parse_article_summary, build_item
        page = ('<a href="/galway/article/153593/christmas-back-the-west">Christmas back the west</a>'
                '<a href="/galway/article/153401/film-premiere">Film premiere written by Tuam playwright</a>'
                '<a href="/galway/article/153593/christmas-back-the-west">Christmas back the west</a><a href="/galway/news">News</a>')
        self.assertEqual([i for i, _, _ in parse_section(page)], [153593, 153401])
        summary = parse_article_summary('<meta property="og:description" content="Galway&rsquo;s Westend trees" />')
        self.assertEqual(summary, 'Galway’s Westend trees')
        item = build_item('Christmas back the west', 'https://www.advertiser.ie/x', summary, 'now')
        self.assertIsNone(item['event_date'])
        self.assertEqual(item['source'], 'Galway Advertiser news')


if __name__ == '__main__':
    unittest.main(verbosity=2)

class FinalReleaseTests(unittest.TestCase):
    def test_taxonomy_title_and_archive_url_rejected(self):
        from galway_events.editorial.classify import _is_bad_event
        self.assertTrue(_is_bad_event({'title': 'YOUTH EVENTS', 'url': 'https://thisisgalway.ie/events/youth-events/'}))
        self.assertTrue(_is_bad_event({'title': 'CHRISTMAS', 'url': 'https://thisisgalway.ie/events/christmas/'}))

    def test_national_jsonld_event_requires_explicit_date_and_event_url(self):
        from galway_events.sources.national_discovery import parse_jsonld_events
        html = '''<script type="application/ld+json">{"@context":"https://schema.org","@type":"MusicEvent","name":"Dublin Test Concert","startDate":"2027-02-12T20:00:00+00:00","url":"https://tickets.example.ie/dublin-test","location":{"@type":"Place","name":"3Arena","address":{"@type":"PostalAddress","addressLocality":"Dublin","addressCountry":"Ireland"}}}</script>'''
        events = parse_jsonld_events(html, 'Test national source', 'https://example.ie/events')
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['title'], 'Dublin Test Concert')
        self.assertEqual(events[0]['event_date'][:10], '2027-02-12')
        self.assertIn('Dublin', events[0]['location'])

    def test_national_jsonld_does_not_invent_event_date(self):
        from galway_events.sources.national_discovery import parse_jsonld_events
        html = '''<script type="application/ld+json">{"@type":"Event","name":"Undated event","url":"https://example.ie/event"}</script>'''
        self.assertEqual(parse_jsonld_events(html, 'Test', 'https://example.ie'), [])

    def test_national_announcement_is_separate_from_ticket_alert(self):
        from galway_events.editorial.classify import _is_national_announcement_lead, _is_national_ticket_lead
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat()
        lead = {'source': 'Ireland announced concerts and tours', 'title': 'Irish band announces Dublin tour dates',
                'description': 'Concert tour announced for Ireland', 'published_at': now,
                'url': 'https://news.example.ie/story', 'event_date': None}
        self.assertTrue(_is_national_announcement_lead(lead))
        self.assertFalse(_is_national_ticket_lead(lead))

    def test_golf_no_slots_still_shows_official_booking_links(self):
        from galway_events.mail.sections import _golf_block
        html = _golf_block({'courses_checked': 1, 'pages_checked': 1, 'results': [
            {'course': 'Athenry Golf Club', 'status': 'checked_no_verifiable_two_ball',
             'booking_url': 'https://visitors.brsgolf.com/athenry', 'slots': []}
        ]})
        self.assertIn('Athenry Golf Club', html)
        self.assertIn('visitor booking page', html)
        self.assertIn('https://visitors.brsgolf.com/athenry', html)

    def test_weather_note_does_not_render_model_generated_forecast_claim(self):
        html = render_email({'intro': 'Hi', 'daily_schedule': [], 'national_events': [], 'new_announcements': [],
                             'national_announcements': [], 'national_ticket_alerts': [],
                             'weekend_note': 'It will be sunny and 20 degrees everywhere'}, [], [], [])
        self.assertNotIn('20 degrees', html)

    def test_recurring_series_expands_to_the_right_weekday(self):
        from galway_events.sources.local_series import expand_series
        config = {'horizon_days': 14, 'series': [{
            'title': 'Wine night', 'weekday': 2, 'time': '19:30', 'venue': 'Sheridans, Galway',
            'description': 'Weekly tasting', 'url': 'https://example.ie/wine'}]}
        events = expand_series(config, today=date(2026, 11, 13))
        self.assertEqual([e['event_date'][:16] for e in events], ['2026-11-18T19:30', '2026-11-25T19:30'])
        self.assertTrue(all(_is_local_event(e) for e in events))

    def test_fever_candlelight_page_becomes_a_dated_event(self):
        from galway_events.sources.local_series import parse_fever_plan
        ld = json.dumps({'@type': 'Event', 'name': 'Candlelight: Queen vs. ABBA', 'startDate': '2026-12-11T18:30:00+00:00',
                         'location': {'address': {'addressLocality': 'Galway'}}, 'offers': {'price': 30}})
        html = ('<meta name="description" content="Saint Nicholas\' Collegiate Church is hosting this concert">'
                f'<script type="application/ld+json">{ld}</script>')
        event = parse_fever_plan(html, 'https://feverup.com/m/1', '2026-11-13T00:00:00+00:00')
        self.assertEqual(event['event_date'][:16], '2026-12-11T18:30')
        self.assertIn("St Nicholas' Collegiate Church", event['title'])
        self.assertTrue(_is_local_event(event))
        self.assertIsNone(parse_fever_plan(html.replace('Galway', 'Dublin'), 'https://feverup.com/m/2', ''))

    def test_summary_about_a_different_event_is_replaced(self):
        event = {'title': 'Gearoid McCarthy In Concert', 'description': '', 'location': 'Screeney, Galway'}
        pick = {'candidate_id': 'x', 'summary': 'Guns N Roses tribute rock band', 'why_pick': 'Loud', 'status': 'confirmed_listing'}
        self.assertNotIn('Roses', _source_grounded_pick(pick, event)['summary'])

    def test_generic_exhibition_title_is_rejected(self):
        self.assertTrue(_is_bad_event({'title': 'EXHIBITION', 'url': 'https://thisisgalway.ie/events/exhibition/', 'source': 'This is Galway events'}))


    def test_st_nicholas_calendar_json_ld_becomes_dated_events(self):
        from galway_events.sources.local_series import parse_st_nicholas
        ld = json.dumps([{'@type': 'Event', 'name': 'Candlelight Concert: Queen vs. ABBA', 'startDate': '2026-11-14T20:30:00+00:00',
                          'endDate': '2026-11-14T21:30:00+00:00', 'url': 'https://stnicholas.ie/event/q/'},
                         {'@type': 'Event', 'name': 'Coffee Concert with A &#038; B', 'startDate': '2026-11-07T11:00:00+00:00',
                          'url': 'https://stnicholas.ie/event/c/'}])
        events = parse_st_nicholas(f'<script type="application/ld+json">{ld}</script>', '2026-11-13T00:00:00+00:00')
        self.assertEqual(len(events), 2)
        self.assertIn('Coffee Concert with A & B', events[1]['title'])
        self.assertEqual(events[0]['event_date'][:16], '2026-11-14T20:30')
        self.assertTrue(all(_is_local_event(e) for e in events))

    def test_series_respects_until_date(self):
        from galway_events.sources.local_series import expand_series
        config = {'horizon_days': 60, 'series': [{'title': 'Celtic Tales', 'weekday': 3, 'time': '19:30', 'until': '2026-12-03',
                                                  'venue': 'The Crane Bar, Galway', 'url': 'https://example.ie/t'}]}
        days = [e['event_date'][:10] for e in expand_series(config, today=date(2026, 11, 13))]
        self.assertEqual(days, ['2026-11-19', '2026-11-26', '2026-12-03'])

    def test_news_leads_are_not_crowded_out_by_a_large_dated_feed(self):
        conn = sqlite3.connect(':memory:')
        conn.row_factory = sqlite3.Row
        conn.execute("""CREATE TABLE events (id INTEGER PRIMARY KEY, title TEXT, event_date TEXT, event_end_date TEXT,
            sale_date TEXT, general_sale_date TEXT, presale_date TEXT, published_at TEXT, first_seen TEXT,
            quality_status TEXT DEFAULT 'active')""")
        now = datetime.now(TZ)
        for i in range(30):
            conn.execute('INSERT INTO events (title, event_date, first_seen) VALUES (?,?,?)',
                         (f'Dated {i}', (now + timedelta(days=i + 1)).date().isoformat(), now.isoformat()))
        conn.execute('INSERT INTO events (title, event_date, published_at, first_seen) VALUES (?,?,?,?)',
                     ('Garth Brooks tickets on sale', None, now.isoformat(), now.astimezone(None).strftime('%Y-%m-%d %H:%M:%S')))
        rows = database.candidate_events(conn, days=60, dated_limit=5, lead_limit=10)
        self.assertIn('Garth Brooks tickets on sale', [r['title'] for r in rows])


    def test_token_pacer_waits_for_the_rolling_window(self):
        from galway_events.ai_split import TokenPacer
        clock = {'t': 0.0}
        sleeps = []
        def fake_sleep(seconds):
            sleeps.append(seconds)
            clock['t'] += seconds
        pacer = TokenPacer(1000, window=60, clock=lambda: clock['t'], sleep=fake_sleep)
        self.assertEqual(pacer.wait(600), 0)          # first request goes straight through
        clock['t'] = 10
        waited = pacer.wait(600)                      # 1200 > 1000: must wait for the first to age out
        self.assertGreater(waited, 49)
        self.assertEqual(len(sleeps), 1)
        self.assertEqual(pacer.wait(0), 0)

    def test_split_mode_makes_one_call_per_busy_day_and_validates_picks(self):
        from galway_events import ai_split
        dates = _week_dates()
        day0, day2 = dates[0], dates[2]
        def ev(fp, day, title):
            return {'fingerprint': fp, 'title': title, 'description': title + ' live', 'source': 'Marrow Galway gigs',
                    'location': 'Monroes, Galway', 'event_date': f'{day.isoformat()}T20:00:00+00:00',
                    'url': 'https://example.ie/' + fp, 'category': 'Music'}
        candidates = [ev('a', day0, 'Alpha Band'), ev('b', day2, 'Beta Band')]
        calls = []
        def fake_generate(instructions, text, max_output_tokens=0):
            payload = json.loads(text)
            calls.append(payload.get('date') or 'overview')
            ids = [c['id'] for c in payload['candidates']]
            if 'date' in payload:
                return json.dumps({'picks': [{'candidate_id': ids[0], 'summary': 'Alpha Band live music night',
                                              'why_pick': 'Good gig', 'status': 'confirmed_listing'},
                                             {'candidate_id': 'invented', 'summary': 'x', 'why_pick': 'y', 'status': 'confirmed_listing'}]})
            return json.dumps({'intro': 'Hello', 'national_events': [], 'new_announcements': [],
                               'national_announcements': [], 'national_ticket_alerts': [], 'weekend_note': ''})
        class NoWait:
            def wait(self, tokens): return 0
            def sleep(self, s): pass
        original = ai_split.generate_json
        ai_split.generate_json = fake_generate
        try:
            result = ai_split.analyse_split(candidates, [], [], [], dates, pacer=NoWait())
        finally:
            ai_split.generate_json = original
        self.assertEqual(calls, [day0.isoformat(), day2.isoformat()])   # empty days cost no call
        monday = result['daily_schedule'][0]['picks']
        self.assertEqual([p['candidate_id'] for p in monday], ['a'])     # invented id rejected
        self.assertEqual(len(result['daily_schedule']), 7)


    def test_hoganstand_gaa_fixture_for_salthill_knocknacarra(self):
        from galway_events.sources.sport import parse_hoganstand
        html = ('<h2>Fixtures</h2><p><strong>Saturday 14 November</strong></p>'
                '<p>Connacht Club SFC semi-final<br /> Fulham Irish (London) v Castlebar Mitchels (Mayo), McGovern Park, Ruislip, 1pm</p>'
                '<p><br /> <strong>Sunday 15 November</strong></p>'
                '<p>Connacht Club SFC semi-final<br /> Salthill-Knocknacarra (Galway) v St Brigid\'s (Roscommon), Pearse Stadium, 3.15pm -<em><strong> TG4</strong></em><br /> <br />'
                ' Leinster Club SFC quarter-finals<br /> Wolfe Tones (Meath) v An Tochar (Wicklow), Ashbourne, 1.30pm</p>')
        events = parse_hoganstand(BeautifulSoup(html, 'html.parser'), date(2026, 11, 14), '2026-11-14T00:00:00+00:00')
        self.assertEqual(len(events), 1)                                    # only the Galway fixture is kept
        event = events[0]
        self.assertEqual(event['event_date'][:16], '2026-11-15T15:15')
        self.assertEqual(event['venue'], 'Pearse Stadium')
        self.assertIn('Salthill-Knocknacarra', event['title'])
        self.assertIn('Live on TG4', event['description'])
        self.assertIn('Connacht Club SFC semi-final', event['description'])

    def test_irish_rugby_cards_handle_both_date_formats_and_skip_past(self):
        from galway_events.sources.sport import parse_irish_rugby
        def card(team_b, date_text, clock, venue):
            return ('<div class="m-fixture m-fixture--fixture"><span class="m-fixture__team-name">Ireland Men</span>'
                    f'<span class="m-fixture__team-name">{team_b}</span><span class="m-fixture__date">{date_text}</span>'
                    f'<span class="m-fixture__match-time">{clock}</span><span class="m-fixture__competition">Nations Championship</span>'
                    f'<span class="m-fixture__venue">{venue}</span><a href="https://www.irishrugby.ie/fixture/view/1">Match Centre</a></div>')
        html = card('Fiji', 'Sat 14th Nov', '20:10', 'Aviva Stadium') + card('South Africa', '21/11/2026', '16:40', 'Aviva Stadium') + card('Japan', '01/11/2026', '14:00', 'Tokyo')
        events = parse_irish_rugby(BeautifulSoup(html, 'html.parser'), date(2026, 11, 14), '2026-11-14T00:00:00+00:00')
        self.assertEqual([(e['title'], e['event_date'][:16]) for e in events],
                         [('Ireland Men vs Fiji', '2026-11-14T20:10'), ('Ireland Men vs South Africa', '2026-11-21T16:40')])

    def test_connacht_rugby_home_and_away_titles(self):
        from galway_events.sources.sport import parse_connacht_rugby
        def card(cls, grounds, left, right, when, clock, place):
            return (f'<div class="fixture-container {cls}"><div class="fixture-column" title="{left}"></div>'
                    f'<div class="fixture-column" title="{right}"></div><p class="game-grounds">{grounds}</p>'
                    f'<li class="game-date"><p>{when}</p></li><li class="game-time"><p>{clock}</p></li>'
                    f'<li class="game-location"><p>{place}</p></li><a href="fixtures/x/s1/">Match Centre</a></div>')
        html = (card('ground-home', 'home', 'Connacht Rugby', 'Edinburgh Rugby', '19 December 2026', '19:45', 'Dexcom Stadium')
                + card('ground-away', 'away', 'Scarlets', 'Connacht Rugby', '5 December 2026', '17:15', 'Parc y Scarlets'))
        events = parse_connacht_rugby(BeautifulSoup(html, 'html.parser'), 'Connacht Rugby', 'https://www.connachtrugby.ie/fixtures/',
                                      date(2026, 11, 14), '2026-11-14T00:00:00+00:00')
        self.assertEqual({e['title'] for e in events}, {'Connacht Rugby vs Edinburgh Rugby', 'Scarlets vs Connacht Rugby'})
        self.assertTrue(all(e['url'].startswith('https://www.connachtrugby.ie/fixtures/x/') for e in events))

    def test_galway_united_skips_results_and_reads_upcoming_rows(self):
        from galway_events.sources.sport import parse_galway_united
        def row(home, mid, away, when):
            return (f'<div class="fixture__row"><div class="team__det"><div class="text-block-9">{home}</div></div>'
                    f'<div class="score__box"><div class="text-block-10">{mid}</div></div>'
                    f'<div class="team__det"><div class="text-block-9">{away}</div></div><div>{when}</div></div>')
        html = row('Galway United', '2-2', 'Shelbourne', 'Sat Oct 24th') + row('galway united', 'v', 'bohemian fc', 'Fri Mar 5th 19:45')
        events = parse_galway_united(BeautifulSoup(html, 'html.parser'), date(2026, 11, 14), '2026-11-14T00:00:00+00:00')
        self.assertEqual([(e['title'], e['event_date'][:16]) for e in events], [('Galway United v Bohemian Fc', '2027-03-05T19:45')])

    def test_sport_section_lists_this_week_and_is_kept_out_of_the_ai_pool(self):
        from galway_events.mail.sections import _sport_block
        from galway_events.sources.sport import SPORT_SOURCE
        now = datetime.now(TZ).isoformat()
        def fixture(fp, when, title):
            return {'fingerprint': fp, 'source': SPORT_SOURCE, 'title': title, 'event_date': when, 'venue': 'Pearse Stadium',
                    'description': 'Connacht Club SFC semi-final. Live on TG4.', 'url': 'https://example.ie/' + fp,
                    'location': 'Pearse Stadium', 'category': 'Sport', 'first_seen': now}
        events = [fixture('a', '2026-11-15T15:15:00+00:00', 'Salthill-Knocknacarra v St Brigids'),
                  fixture('b', '2027-03-01T15:15:00+00:00', 'Far future fixture')]
        block = _sport_block(events, date(2026, 11, 14), date(2026, 11, 22))
        self.assertIn('Salthill-Knocknacarra', block)
        self.assertIn('Live on TG4', block)
        self.assertNotIn('Far future', block)
        self.assertIn('No fixtures found', _sport_block([], date(2026, 11, 14), date(2026, 11, 22)))
        pools = _pool_candidates(events, [date(2026, 11, 15)])
        self.assertEqual(pools['by_day']['2026-11-15'], [])


    def test_sheridans_event_page_is_parsed_and_online_events_skipped(self):
        from galway_events.sources.local_series import parse_sheridans_event
        page = ('HOME\nGalway Wine Bar - Wines from Austria\n€60,00\nper ticket\nOnly 14 seats remaining\nDate\nWed, 18 November 2026\n'
                'Time\n7.30PM – 9.30PM\nLocation\nGalway Wine Bar\nAbout this Event\nWednesday 18th November 2026\nA tasting of Austrian wines.\n')
        event = parse_sheridans_event('Galway Wine Bar - Wines from Austria', page, 'https://sheridanscheesemongers.com/products/x', '2026-11-13T00:00:00+00:00')
        self.assertEqual(event['event_date'][:16], '2026-11-18T19:30')
        self.assertEqual(event['title'], 'Sheridans Wine Bar: Wines from Austria')
        self.assertIn('€60', event['description'])
        self.assertIn('14 seats remaining', event['description'])
        self.assertTrue(_is_local_event(event))
        online = page.replace('Galway Wine Bar\nAbout', 'Online\nAbout')
        self.assertIsNone(parse_sheridans_event('Cheese & Wine Virtual Evening', online, 'u', ''))

    def test_cinema_now_playing_keeps_only_cards_with_a_runtime(self):
        from galway_events.sources.cinema import parse_now_playing
        films = parse_now_playing([
            {'title': 'Ebenezer', 'href': '/movies/1-ebenezer/', 'text': 'Ebenezer 12A • 1 hr 56 min • Drama NEW'},
            {'title': 'Coming Soon Film', 'href': '/movies/2-x/', 'text': 'Coming Soon Film'},
            {'title': 'Ebenezer', 'href': '/movies/1-ebenezer/', 'text': 'duplicate'},
        ])
        self.assertEqual(len(films), 1)
        self.assertEqual((films[0]['rating'], films[0]['runtime'], films[0]['new']), ('12A', '1 hr 56 min', True))
        self.assertEqual(films[0]['url'], 'https://www.eyecinema.ie/movies/1-ebenezer/')

    def test_wet_day_gets_weather_and_a_film_idea_dry_day_does_not(self):
        from galway_events.mail.planner import _daily_planner
        from galway_events.weather import is_wet, describe_day
        wet = {'date': '2026-11-16', 'max': 9, 'min': 6, 'rain_probability': 85, 'rain_mm': 6, 'wind_kmh': 20, 'code': 63}
        dry = {'date': '2026-11-17', 'max': 12, 'min': 7, 'rain_probability': 10, 'rain_mm': 0, 'wind_kmh': 10, 'code': 1}
        self.assertTrue(is_wet(wet))
        self.assertFalse(is_wet(dry))
        self.assertIn('rain 85%', describe_day(wet))
        films = [{'title': 'Ebenezer', 'url': 'https://www.eyecinema.ie/movies/1/', 'rating': '12A', 'runtime': '1 hr 56 min', 'new': True},
                 {'title': 'Wicker', 'url': 'https://www.eyecinema.ie/movies/2/', 'rating': '15A', 'runtime': '1 hr 45 min', 'new': False}]
        schedule = [{'date': '2026-11-16', 'picks': []}, {'date': '2026-11-17', 'picks': []}]
        html = _daily_planner(schedule, {}, {'2026-11-16': wet, '2026-11-17': dry}, films)
        self.assertEqual(html.count('Wet day idea'), 1)
        self.assertIn('Eye Cinema', html)
        self.assertIn('rain 85%', html)
        self.assertNotIn('Wet day idea', _daily_planner(schedule, {}, {'2026-11-16': dry, '2026-11-17': dry}, films))

    def test_recurring_event_featured_recently_loses_its_default_place(self):
        from galway_events.editorial import series_key, featured_series_keys
        from galway_events.editorial.classify import _candidate_score
        from galway_events.editorial.fallback import _top_up_daily
        day = _week_dates()[2]
        weekly = {'fingerprint': 'w', 'title': 'Irish Dancing Galway', 'source': 'Local recurring events', 'recurrence': 'Weekly',
                  'location': 'Eyre Square, Galway', 'category': 'Music', 'url': 'https://example.ie/w',
                  'event_date': f'{day.isoformat()}T19:30:00+00:00', 'description': 'ceili session'}
        self.assertEqual(series_key(weekly), 'irish-dancing-galway')
        self.assertIsNone(series_key({'title': 'One-off gig', 'source': 'Marrow Galway gigs'}))
        fresh = _candidate_score(dict(weekly))
        tired = _candidate_score(dict(weekly, recently_featured=True))
        self.assertEqual(fresh - tired, 20)
        result = {'daily_schedule': [{'date': day.isoformat(), 'picks': []}]}
        _top_up_daily(result, [dict(weekly, recently_featured=True)])
        self.assertEqual(result['daily_schedule'][0]['picks'], [])          # not added by default
        self.assertEqual(featured_series_keys({'daily_schedule': [{'date': 'x', 'picks': [{'candidate_id': 'w'}]}]}, [weekly]),
                         {'irish-dancing-galway'})

    def test_featured_history_is_remembered_for_three_weeks(self):
        conn = sqlite3.connect(':memory:')
        conn.row_factory = sqlite3.Row
        conn.execute('CREATE TABLE briefing_history (series_key TEXT NOT NULL, week_start TEXT NOT NULL, PRIMARY KEY (series_key, week_start))')
        database.record_featured(conn, {'irish-dancing-galway'}, date(2026, 11, 2))
        database.record_featured(conn, {'old-series'}, date(2026, 9, 28))
        self.assertEqual(database.recent_featured(conn, date(2026, 11, 16)), {'irish-dancing-galway'})
        self.assertEqual(database.recent_featured(conn, date(2026, 12, 14)), set())     # forgotten after three weeks
        database.record_featured(conn, {'irish-dancing-galway'}, date(2026, 11, 2))      # idempotent

    def test_local_media_headlines_count_as_announcement_leads_without_saying_galway(self):
        now = datetime.now(TZ).isoformat()
        base = {'source': 'Galway Advertiser news', 'location': 'x', 'url': 'https://advertiser.ie/a', 'published_at': now, 'description': ''}
        self.assertTrue(_is_galway_announcement_lead(dict(base, title='The 50 Plus Show returns to the Salthill Hotel - Galway Advertiser')))
        self.assertFalse(_is_galway_announcement_lead(dict(base, title='Council approves new bin collection times - Galway Advertiser')))
        self.assertFalse(_is_galway_announcement_lead(dict(base, source='Ireland ticket on-sales', title='The 50 Plus Show returns to the Salthill Hotel')))

    def test_fallback_series_entry_only_used_when_the_live_source_failed(self):
        from galway_events.sources.local_series import expand_series
        config = {'horizon_days': 14, 'series': [{'title': 'Wine night', 'weekday': 2, 'time': '19:30', 'fallback_for': 'sheridans',
                                                  'venue': 'Sheridans, Galway', 'url': 'https://example.ie/w'}]}
        self.assertEqual(expand_series(config, today=date(2026, 11, 13)), [])
        self.assertEqual(len(expand_series(config, today=date(2026, 11, 13), fallbacks={'sheridans'})), 2)


    def test_indoor_and_weather_claims_must_come_from_the_listing(self):
        event = {'title': 'Irish Dancing Galway', 'description': 'Every Monday ceili session at Eyre Square', 'location': 'Eyre Square, Galway'}
        pick = {'candidate_id': 'x', 'summary': 'Ceili session at Eyre Square, indoors', 'why_pick': 'Perfect for a rainy night', 'status': 'confirmed_listing'}
        cleaned = _source_grounded_pick(pick, event)
        self.assertNotIn('indoor', cleaned['summary'].lower())
        self.assertNotIn('rainy', cleaned['why_pick'].lower())
        hall = dict(event, description='Held in the indoor hall. Ceili session')
        kept = _source_grounded_pick({'candidate_id': 'x', 'summary': 'Ceili session in the indoor hall', 'why_pick': 'Cosy indoor night', 'status': 'confirmed_listing'}, hall)
        self.assertIn('indoor', kept['why_pick'])


    def test_ticketmaster_sale_dates_are_read_from_the_top_level_sales_object(self):
        item = {'id': '1', 'name': 'Garth Brooks - the Irish Tour 2027', 'url': 'https://www.ticketmaster.ie/e/1',
                'dates': {'start': {'localDate': '2027-05-29', 'localTime': '19:00:00'}, 'status': {'code': 'onsale'}},
                'sales': {'public': {'startDateTime': '2026-11-12T08:00:00Z'},
                          'presales': [{'name': 'Fan presale', 'startDateTime': '2026-11-11T09:00:00Z'}]},
                '_embedded': {'venues': [{'name': 'ECC Pearse Stadium', 'city': {'name': 'Galway'}}]}}
        record = _event_record(item, 'galway', '2026-11-13T00:00:00+00:00')
        self.assertEqual(record['general_sale_date'], '2026-11-12T08:00:00Z')
        self.assertEqual((record['presale_date'], record['presale_name']), ('2026-11-11T09:00:00Z', 'Fan presale'))
        placeholder = dict(item, sales={'public': {'startDateTime': '1900-01-01T06:00:00Z'}})
        self.assertIsNone(_event_record(placeholder, 'galway', '')['general_sale_date'])

    def test_ticket_alerts_group_a_tour_and_cover_recent_and_upcoming_sales(self):
        from galway_events.mail.tickets import ticket_alert_groups, _ticket_alerts_block
        now = datetime(2026, 11, 14, 12, 0, tzinfo=TZ)
        def show(fp, title, venue, when_show, public, **extra):
            return dict({'fingerprint': fp, 'source': 'Ticketmaster Galway', 'title': title, 'venue': venue, 'location': venue + ', Galway',
                         'event_date': when_show, 'general_sale_date': public, 'url': 'https://www.ticketmaster.ie/' + fp}, **extra)
        events = [show('a', 'Garth Brooks', 'ECC Pearse Stadium', '2027-05-29', '2026-11-12T08:00:00Z'),
                  show('b', 'Garth Brooks', 'ECC Pearse Stadium', '2027-05-30', '2026-11-12T08:00:00Z'),
                  show('c', 'Soon Band', 'Monroes', '2027-01-10', '2026-11-20T09:00:00Z'),
                  show('d', 'Old Sale', 'Monroes', '2027-02-01', '2026-10-01T09:00:00Z'),       # opened weeks ago: not news
                  show('e', 'Far Away', 'Monroes', '2027-03-01', '2027-02-01T09:00:00Z'),        # opens in months
                  show('f', 'Past Show', 'Monroes', '2026-11-01', '2026-11-12T08:00:00Z'),       # event already happened
                  show('g', 'Dublin Act', '3Arena', '2027-04-01', '2026-11-13T09:00:00Z', location='3Arena, Dublin')]
        groups = ticket_alert_groups(events, now)
        titles = [g['events'][0]['title'] for g in groups]
        self.assertEqual(titles, ['Soon Band', 'Garth Brooks', 'Dublin Act'])      # Galway first; opening soon before already open
        self.assertEqual(len(next(g for g in groups if g['events'][0]['title'] == 'Garth Brooks')['events']), 2)
        self.assertNotIn('Old Sale', titles + ['Far Away', 'Past Show'][:0])
        self.assertTrue(all(t not in titles for t in ('Old Sale', 'Far Away', 'Past Show')))
        self.assertIn('2 shows', _ticket_alerts_block([events[0], events[1]], now))

    def test_wet_day_ideas_vary_between_days_and_prefer_tv(self):
        from galway_events.ideas import choose_wet_day_idea, tv_for_day, upcoming_tv, is_indoor
        films = [{'title': f'Film {i}', 'url': f'https://x/{i}', 'rating': '12A', 'runtime': '1 hr', 'new': False} for i in range(6)]
        attractions = [{'name': 'Museum', 'url': 'https://m'}, {'name': 'Aquarium', 'url': 'https://a'}]
        indoor = [{'title': 'Gig', 'venue': 'Black Box Theatre', 'location': 'Galway'}]
        days = ['2026-11-16', '2026-11-17', '2026-11-18', '2026-11-19', '2026-11-20', '2026-11-21']
        kinds = [choose_wet_day_idea(d, indoor, films, [], attractions)['kind'] for d in days]
        self.assertGreaterEqual(len(set(kinds)), 3)                                  # not always the cinema
        self.assertNotEqual(kinds[0], kinds[1])
        ideas = {'tv': [{'title': 'The Late Late Toy Show', 'date': '2026-12-04', 'channel': 'RTÉ One', 'time': '21:35'},
                        {'title': 'Undated', 'date': None}]}
        tv = tv_for_day('2026-12-04', ideas, [])
        self.assertEqual(choose_wet_day_idea('2026-12-04', indoor, films, tv, attractions)['kind'], 'tv')
        self.assertEqual([e['title'] for e in upcoming_tv(ideas, date(2026, 11, 20))], ['The Late Late Toy Show'])
        self.assertEqual(upcoming_tv(ideas, date(2026, 10, 1)), [])                  # more than three weeks away
        live = [{'title': 'SK v St Brigids', 'description': 'Connacht Club SFC semi-final. Live on TG4.', 'event_date': '2026-11-15T15:15:00+00:00', 'url': 'u'}]
        self.assertEqual(tv_for_day('2026-11-15', {}, live)[0]['where'], 'live on TG4')
        self.assertTrue(is_indoor({'title': 'x', 'venue': 'Town Hall Theatre'}))
        self.assertFalse(is_indoor({'title': 'Irish Dancing', 'location': 'Eyre Square, Galway'}))

    def test_planner_shows_tv_highlight_on_its_day_even_when_dry(self):
        from galway_events.mail.planner import _daily_planner, _tv_soon_block
        dry = {'date': '2026-12-04', 'max': 10, 'min': 5, 'rain_probability': 10, 'rain_mm': 0}
        ideas = {'tv': [{'title': 'The Late Late Toy Show', 'date': '2026-12-04', 'channel': 'RTÉ One', 'time': '21:35', 'url': 'https://www.rte.ie/'}]}
        html = _daily_planner([{'date': '2026-12-04', 'picks': []}], {}, {'2026-12-04': dry}, [], ideas)
        self.assertIn('On TV', html)
        self.assertIn('Late Late Toy Show', html)
        self.assertNotIn('Wet day idea', html)
        self.assertIn('Toy Show', _tv_soon_block(ideas, date(2026, 11, 20)))
        self.assertEqual(_tv_soon_block(ideas, date(2026, 9, 1)), '')

    def test_far_future_tour_with_a_recent_sale_still_reaches_the_candidates(self):
        conn = sqlite3.connect(':memory:')
        conn.row_factory = sqlite3.Row
        conn.execute("""CREATE TABLE events (id INTEGER PRIMARY KEY, title TEXT, event_date TEXT, event_end_date TEXT,
            sale_date TEXT, general_sale_date TEXT, presale_date TEXT, published_at TEXT, first_seen TEXT,
            quality_status TEXT DEFAULT 'active')""")
        now = datetime.now(TZ)
        for i in range(30):
            conn.execute('INSERT INTO events (title, event_date, first_seen) VALUES (?,?,?)',
                         (f'Dated {i}', (now + timedelta(days=i + 1)).date().isoformat(), now.isoformat()))
        conn.execute('INSERT INTO events (title, event_date, general_sale_date, first_seen) VALUES (?,?,?,?)',
                     ('Garth Brooks 2027', '2027-05-29', (now - timedelta(days=2)).strftime('%Y-%m-%dT08:00:00Z'), now.isoformat()))
        rows = database.candidate_events(conn, days=60, dated_limit=5, lead_limit=5)
        self.assertIn('Garth Brooks 2027', [r['title'] for r in rows])


if __name__ == '__main__':
    unittest.main()
