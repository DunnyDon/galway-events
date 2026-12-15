import sys
import types
import unittest
from datetime import date
from pathlib import Path

sys.modules.setdefault('feedparser', types.SimpleNamespace(parse=lambda *a, **k: types.SimpleNamespace(entries=[])))
if 'galway_events.ai_providers' not in sys.modules:
    sys.modules['galway_events.ai_providers'] = types.SimpleNamespace(generate_json=lambda *a, **k: None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

import sqlite3
from datetime import datetime, timedelta

from galway_events import database
from galway_events.config import TZ
from galway_events.mail.planner import _daily_planner
from galway_events.mail.sections import _ongoing_block

WEEK = (date(2026, 12, 21), date(2026, 12, 27))


def event(fp, title, start, end, **extra):
    return {'fingerprint': fp, 'title': title, 'source': 'Galway Tourism events calendar', 'location': 'Salthill, Galway',
            'url': f'https://example.ie/{fp}', 'event_date': start, 'event_end_date': end,
            'description': 'Open daily.', **extra}


class OngoingTests(unittest.TestCase):
    def block(self, events, exclude=()):
        return _ongoing_block(events, *WEEK, exclude=set(exclude))

    def test_lists_a_local_event_whose_range_covers_the_week(self):
        html = self.block([event('a', 'Ice skating in Galway', '2026-11-06', '2027-01-03')])
        self.assertIn('Ongoing this week', html)
        self.assertIn('Ice skating in Galway', html)

    def test_ignores_single_day_recurring_out_of_week_and_already_picked(self):
        events = [
            event('one', 'One night only', '2026-12-26', '2026-12-26'),
            event('two', 'Two night concert', '2026-12-21', '2026-12-22'),
            event('rec', 'Weekly quiz', '2026-11-01', '2027-02-01', recurrence='Weekly'),
            event('past', 'Finished fair', '2026-11-01', '2026-12-10'),
            event('later', 'Starts next year', '2027-01-05', '2027-02-01'),
            event('used', 'Already in the planner', '2026-11-06', '2027-01-03'),
        ]
        self.assertEqual(self.block(events, exclude={'used'}), '')

    def test_caps_at_four(self):
        events = [event(str(i), f'Exhibition {i}', '2026-11-01', '2027-01-31') for i in range(7)]
        self.assertEqual(self.block(events).count('Exhibition '), 4)

    def test_empty_day_points_to_ongoing_only_when_there_is_some(self):
        day = [{'date': '2026-12-26', 'picks': []}]
        with_ongoing = _daily_planner(day, {}, has_ongoing=True)
        without = _daily_planner(day, {}, has_ongoing=False)
        self.assertIn('Ongoing this week', with_ongoing)
        self.assertNotIn('Ongoing this week', without)


    def test_event_already_running_survives_a_long_list_of_upcoming_ones(self):
        conn = sqlite3.connect(':memory:')
        conn.row_factory = sqlite3.Row
        conn.execute("""CREATE TABLE events (id INTEGER PRIMARY KEY, title TEXT, event_date TEXT, event_end_date TEXT,
            sale_date TEXT, general_sale_date TEXT, presale_date TEXT, published_at TEXT, first_seen TEXT,
            quality_status TEXT DEFAULT 'active')""")
        now = datetime.now(TZ)
        for i in range(30):
            conn.execute('INSERT INTO events (title, event_date, first_seen) VALUES (?,?,?)',
                         (f'Upcoming {i}', (now + timedelta(days=i + 1)).date().isoformat(), now.isoformat()))
        conn.execute('INSERT INTO events (title, event_date, event_end_date, first_seen) VALUES (?,?,?,?)',
                     ('Ice rink', (now - timedelta(days=30)).date().isoformat(), (now + timedelta(days=20)).date().isoformat(),
                      (now - timedelta(days=30)).isoformat()))
        titles = [r['title'] for r in database.candidate_events(conn, days=10, dated_limit=5, lead_limit=5)]
        self.assertIn('Ice rink', titles)


if __name__ == '__main__':
    unittest.main()
