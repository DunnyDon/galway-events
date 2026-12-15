import sys
import types
import unittest
from datetime import datetime
from pathlib import Path

sys.modules.setdefault('feedparser', types.SimpleNamespace(parse=lambda *a, **k: types.SimpleNamespace(entries=[])))
if 'galway_events.ai_providers' not in sys.modules:
    sys.modules['galway_events.ai_providers'] = types.SimpleNamespace(generate_json=lambda *a, **k: None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from galway_events.config import TZ
from galway_events.editorial.validate import validate_editorial
from galway_events.event_identity import canonicalize_events
from galway_events.mail.common import _safe


class EmailPolishTests(unittest.TestCase):
    def test_entities_already_in_source_text_are_not_escaped_twice(self):
        self.assertEqual(_safe('Tom &amp; Jerry&#x27;s'), 'Tom &amp; Jerry&#x27;s')
        self.assertEqual(_safe("It's a & b"), 'It&#x27;s a &amp; b')

    def test_same_series_from_three_sources_is_one_recurring_event(self):
        rows = [
            {'title': 'Celtic Tales Storytelling @ The Crane Bar', 'source': 'Visit Galway events', 'event_date': '2026-12-24T20:00:00+00:00',
             'url': 'https://www.visitgalway.ie/events/celtic-tales-storytelling-the-crane-bar/', 'location': 'The Crane Bar, Galway'},
            {'title': 'Celtic Tales Storytelling - Visit Galway', 'source': 'Visit Galway live shows', 'event_date': '2026-12-24',
             'url': 'https://www.visitgalway.ie/events/celtic-tales-storytelling-the-crane-bar/', 'location': 'Galway'},
            {'title': 'Celtic Tales storytelling night at The Crane Bar', 'source': 'Local recurring events', 'event_date': '2026-12-24T19:30:00+00:00',
             'url': 'https://www.eventbrite.ie/o/celtic-tales-26767243225', 'location': 'The Crane Bar, Galway'},
            {'title': 'Celtic Tales Storytelling @ The Crane Bar', 'source': 'Visit Galway events', 'event_date': '2026-12-31T20:00:00+00:00',
             'url': 'https://www.visitgalway.ie/events/celtic-tales-storytelling-the-crane-bar/', 'location': 'The Crane Bar, Galway'},
        ]
        merged = canonicalize_events(rows)
        self.assertEqual(len(merged), 1)
        self.assertEqual(len(merged[0]['sources']), 3)

    def test_two_outlets_covering_one_story_give_one_announcement(self):
        now = datetime.now(TZ).isoformat()
        def lead(fp, title):
            return {'fingerprint': fp, 'source': 'Ireland announced concerts and tours', 'title': title,
                    'description': 'Concert dates across Dublin, Cork and Limerick.', 'published_at': now,
                    'first_seen': now, 'url': f'https://news.example.ie/{fp}', 'event_date': None, 'location': 'Ireland'}
        leads = [lead('a', 'Acts announced for new Galway festival Momentum - RTE.ie'),
                 lead('b', 'All-Irish bill to open Galway’s Momentum Festival - Irish Independent')]
        pick = lambda cid: {'candidate_id': cid, 'summary': 'Momentum lineup.', 'why_pick': 'Headliners.', 'status': 'announcement_lead'}
        result = validate_editorial({'intro': '', 'daily_schedule': [], 'national_events': [], 'new_announcements': [],
                                     'national_announcements': [pick('a'), pick('b')], 'national_ticket_alerts': [],
                                     'weekend_note': ''}, leads)
        self.assertEqual(len(result['national_announcements']), 1)

    def test_merged_listing_drops_site_suffix_and_share_button_text(self):
        rows = [
            {'title': 'Celtic Tales Storytelling - Visit Galway', 'source': 'Visit Galway live shows', 'event_date': '2026-12-24',
             'url': 'https://www.visitgalway.ie/events/celtic/', 'location': 'Galway',
             'description': '17 December 2026 Celtic Tales Storytelling @ The Crane Bar Facebook Twitter Linkedin WhatsApp Email View Detail'},
            {'title': 'Celtic Tales storytelling night at The Crane Bar', 'source': 'Local recurring events', 'event_date': '2026-12-24T19:30:00+00:00',
             'url': 'https://www.eventbrite.ie/o/celtic', 'location': 'The Crane Bar, Galway', 'description': 'Weekly storytelling at The Crane Bar.'},
        ]
        merged = canonicalize_events(rows)[0]
        self.assertEqual(merged['title'], 'Celtic Tales Storytelling')
        self.assertEqual(merged['description'], 'Weekly storytelling at The Crane Bar.')
        solo = canonicalize_events([rows[0]])[0]
        self.assertNotIn('Facebook', solo['description'])


if __name__ == '__main__':
    unittest.main()
