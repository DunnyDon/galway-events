import json
import sys
import types
import unittest
from datetime import date
from pathlib import Path

sys.modules.setdefault('feedparser', types.SimpleNamespace(parse=lambda *a, **k: types.SimpleNamespace(entries=[])))
if 'galway_events.ai_providers' not in sys.modules:
    sys.modules['galway_events.ai_providers'] = types.SimpleNamespace(generate_json=lambda *a, **k: None)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from galway_events.sources.local_series import expand_series

CONFIG = json.loads((ROOT / 'local_series.json').read_text(encoding='utf-8'))


class LocalSeriesFileTests(unittest.TestCase):
    def test_every_entry_expands_to_dated_occurrences(self):
        for entry in CONFIG['series']:
            with self.subTest(entry['title']):
                for key in ('title', 'weekday', 'time', 'venue', 'url', 'description'):
                    self.assertTrue(entry.get(key) not in (None, ''), key)
                self.assertTrue(str(entry['url']).startswith('https://'))
                events = expand_series({'horizon_days': 14, 'series': [entry]}, today=date(2026, 12, 21),
                                       fallbacks={entry.get('fallback_for')})
                self.assertGreaterEqual(len(events), 1)

    def test_weekend_trad_sessions_are_listed(self):
        events = expand_series({**CONFIG, 'horizon_days': 6}, today=date(2026, 12, 21))
        weekend = {(e['event_date'][:10], e['event_date'][11:16]) for e in events if 'Tig Cóilí' in e['title']}
        self.assertEqual(weekend, {('2026-12-25', '21:30'), ('2026-12-26', '22:00'), ('2026-12-27', '14:30'), ('2026-12-27', '21:00')})


if __name__ == '__main__':
    unittest.main()
