import sqlite3
import sys
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.modules.setdefault('feedparser', types.SimpleNamespace(parse=lambda *a, **k: types.SimpleNamespace(entries=[])))
if 'galway_events.ai_providers' not in sys.modules:
    sys.modules['galway_events.ai_providers'] = types.SimpleNamespace(generate_json=lambda *a, **k: None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from galway_events import database
from galway_events.config import TZ
from galway_events.mail.tickets import _ticket_alerts_block, new_listings

NOW = datetime(2026, 12, 21, 9, 0, tzinfo=TZ)
RECENT = (NOW - timedelta(days=2)).isoformat()
OLD = '1970-01-01T00:00:00+00:00'


def listing(fp, title='Gig at Monroes', source='Eventbrite Ireland events', **extra):
    return {'fingerprint': fp, 'source_fingerprints': [fp], 'title': title, 'source': source, 'sources': [source],
            'url': f'https://www.eventbrite.ie/e/{fp}', 'event_date': '2027-01-15T20:00:00', 'location': 'Monroes, Galway',
            'venue': 'Monroes, Galway', **extra}


class NewListingTests(unittest.TestCase):
    def pick(self, events, seen):
        return [e['fingerprint'] for e in new_listings(events, seen, NOW)]

    def test_includes_a_new_galway_ticketed_listing(self):
        self.assertEqual(self.pick([listing('a')], {'a': RECENT}), ['a'])

    def test_excludes_everything_that_is_not_a_new_ticketed_galway_listing(self):
        events = [
            listing('old'),
            listing('baseline'),
            listing('tm', source='Ticketmaster Galway', sources=['Ticketmaster Galway']),
            listing('merged', sources=['Eventbrite Ireland events', 'Ticketmaster Ireland']),
            listing('dublin', location='The Sound House, Dublin 1', venue='The Sound House'),
            listing('weekly', recurrence='Weekly'),
            listing('past', event_date='2026-12-01T20:00:00'),
            listing('news', source='Galway Bay FM news', sources=['Galway Bay FM news'], url='https://news.example.ie/x'),
            listing('unseen'),
        ]
        seen = {'old': (NOW - timedelta(days=30)).isoformat(), 'baseline': OLD, 'tm': RECENT, 'merged': RECENT,
                'dublin': RECENT, 'weekly': RECENT, 'past': RECENT, 'news': RECENT}
        self.assertEqual(self.pick(events, seen), [])

    def test_caps_at_five(self):
        events = [listing(str(i), title=f'Show {i}') for i in range(8)]
        self.assertEqual(len(self.pick(events, {str(i): RECENT for i in range(8)})), 5)

    def test_block_shows_a_new_in_galway_list_beneath_ticketmaster_rows(self):
        html = _ticket_alerts_block([listing('a', title='Fresh Gig')], NOW, {'a': RECENT})
        self.assertIn('New in Galway this week', html)
        self.assertIn('Fresh Gig', html)
        self.assertNotIn('New in Galway this week', _ticket_alerts_block([], NOW, {}))


class ListingSeenTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(database.LISTING_SEEN_SQL)

    def test_first_run_of_a_source_is_baselined_then_later_listings_are_new(self):
        database.note_listings(self.conn, [{'fingerprint': 'a', 'source': 'Eventbrite Ireland events'}], now='2026-12-14T00:00:00+00:00')
        database.note_listings(self.conn, [{'fingerprint': 'a', 'source': 'Eventbrite Ireland events'},
                                           {'fingerprint': 'b', 'source': 'Eventbrite Ireland events'}], now='2026-12-21T00:00:00+00:00')
        seen = database.listing_first_seen(self.conn)
        self.assertLess(seen['a'], '2000')                      # baselined, never "new"
        self.assertEqual(seen['b'], '2026-12-21T00:00:00+00:00')  # genuinely new on the second run


if __name__ == '__main__':
    unittest.main()
