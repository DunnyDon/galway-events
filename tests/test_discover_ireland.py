import sys
import types
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.modules.setdefault('feedparser', types.SimpleNamespace(parse=lambda *a, **k: types.SimpleNamespace(entries=[])))
if 'galway_events.ai_providers' not in sys.modules:
    sys.modules['galway_events.ai_providers'] = types.SimpleNamespace(generate_json=lambda *a, **k: None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from galway_events.sources import discover_ireland

TODAY = date(2026, 12, 16)


def card(title, when, path, place='Galway City', tag='Family fun'):
    return {'heading': {'headingText': title, 'headingURL': path},
            'relatedItemCtaData': {'firstText': place, 'secondText': 'Co. Galway'},
            'date': when, 'tag': {'tagText': tag}, 'type': 'listing_festival_event'}


CARDS = [
    card('Galway Christmas Market 2026', '16 November - 22 December 2026', '/galway/galway-christmas-market-2026'),
    card('Ed Byrne: No Dramas', '23 June 2027', '/galway/ed-byrne-no-dramas-tht'),
    card('Finished Fair', '1 October - 30 November 2026', '/galway/finished-fair'),
    card('No Date Given', '', '/galway/no-date'),
]


class ParseCardsTests(unittest.TestCase):
    def setUp(self):
        self.events = discover_ireland.parse_cards(CARDS, TODAY, '2026-12-16T00:00:00+00:00')
        self.by_title = {e['title']: e for e in self.events}

    def test_range_keeps_its_true_start_and_end(self):
        e = self.by_title['Galway Christmas Market 2026']
        self.assertEqual((e['event_date'], e['event_end_date']), ('2026-11-16', '2026-12-22'))

    def test_single_date_event_has_no_end(self):
        e = self.by_title['Ed Byrne: No Dramas']
        self.assertEqual((e['event_date'], e['event_end_date']), ('2027-06-23', None))

    def test_finished_and_undated_cards_are_dropped(self):
        self.assertEqual(sorted(self.by_title), ['Ed Byrne: No Dramas', 'Galway Christmas Market 2026'])

    def test_event_carries_source_link_and_galway_location(self):
        e = self.by_title['Ed Byrne: No Dramas']
        self.assertEqual(e['source'], 'Discover Ireland Galway events')
        self.assertEqual(e['url'], 'https://www.discoverireland.ie/galway/ed-byrne-no-dramas-tht')
        self.assertIn('Galway', e['location'])


class FetchTests(unittest.TestCase):
    def test_fetch_pages_until_a_short_page_and_parses_the_cards(self):
        pages = [{'cards': CARDS[:2]}]
        post = mock.Mock(return_value=mock.Mock(json=lambda: pages[0], raise_for_status=lambda: None))
        with mock.patch.object(discover_ireland.requests, 'post', post):
            events = discover_ireland.fetch_discover_ireland(today=TODAY)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(len(events), 2)


if __name__ == '__main__':
    unittest.main()
