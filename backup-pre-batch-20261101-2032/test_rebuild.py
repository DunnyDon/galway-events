import sys
import types
import unittest
try:
    import feedparser  # noqa: F401
except ImportError:
    # Lightweight test environments may omit the RSS dependency; these tests
    # exercise parser/editor logic only and do not call feedparser.
    sys.modules['feedparser'] = types.SimpleNamespace(parse=lambda *a, **k: types.SimpleNamespace(entries=[]))
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bs4 import BeautifulSoup
from sources.web_events import _clean_event_title, _occurrence_dates, _card_events
from golf import _parse_slot_nodes
from weather import next_weekend_dates
from emailer import _golf_block
from ai_editor import _select_ai_candidates, _is_galway_announcement_lead, _is_national_ticket_lead
from config import TZ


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
        dates = _occurrence_dates('Generation Fleadh runs 4-8 November 2026')
        self.assertEqual(dates, [date(2026, 11, d) for d in range(4, 9)])

    def test_taxonomy_links_are_not_events(self):
        html = '''<div><a href="https://thisisgalway.ie/events-type/galway-film-fleadh-2027/">'
                 'Galway Film Fleadh 2027 FESTIVAL, FILM Jul 06, 2027</a><span>04 Nov 2026</span></div>'''
        self.assertEqual(
            _card_events(BeautifulSoup(html, 'html.parser'), 'This is Galway events',
                         'https://thisisgalway.ie/events-galway/', '2026-11-01T00:00:00+00:00'),
            []
        )

    def test_golf_requires_explicit_two_ball_rate(self):
        html = '<table><tr><td>Saturday 07 November 2026 10:20 Available 2-ball € 42.50 Book Now</td></tr></table>'
        slots = _parse_slot_nodes(html, date(2026, 11, 7), booking_url='https://visitors.brsgolf.com/example')
        self.assertEqual(len(slots), 1)
        self.assertEqual(slots[0]['players'], 2)
        self.assertEqual(slots[0]['price_eur'], 42.5)
        no_party_size = '<tr><td>Saturday 07 November 2026 10:20 Available €42.50 Book Now</td></tr>'
        self.assertEqual(_parse_slot_nodes(no_party_size, date(2026, 11, 7)), [])

    def test_sunday_digest_targets_next_weekend(self):
        self.assertEqual(next_weekend_dates(), {date(2026, 11, 7), date(2026, 11, 8)})

    def test_announcement_leads_are_reserved_for_ai(self):
        now = datetime.now(TZ).isoformat()
        local = {
            'fingerprint': 'l1', 'source': 'Galway announced events',
            'title': 'Galway announces new comedy festival', 'description': 'Tickets go on sale soon',
            'location': 'Galway search result (venue unverified)', 'first_seen': now,
            'published_at': now, 'event_date': None, 'url': 'https://example.com/a'
        }
        national = {
            'fingerprint': 'n1', 'source': 'Ireland announced concerts and tours',
            'title': 'Irish tour announced', 'description': 'Tickets go on sale next week',
            'location': 'National search result (location unverified)', 'first_seen': now,
            'published_at': now, 'event_date': None, 'url': 'https://example.com/b'
        }
        self.assertTrue(_is_galway_announcement_lead(local))
        self.assertTrue(_is_national_ticket_lead(national))
        selected = _select_ai_candidates([local, national], [date(2026, 11, 2) + timedelta(days=i) for i in range(7)])
        self.assertEqual({x['fingerprint'] for x in selected}, {'l1', 'n1'})

    def test_golf_email_explains_js_limitation(self):
        block = _golf_block({
            'enabled': True, 'courses_checked': 8, 'pages_checked': 4,
            'results': [{'status': 'javascript_portal_no_public_data'}]
        })
        self.assertIn('JavaScript', block)
        self.assertIn('No time or green fee', block)


if __name__ == '__main__':
    unittest.main(verbosity=2)
