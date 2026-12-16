import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

import requests

from galway_events.sources import national_discovery

PAGES = [('Eventbrite Ireland events', 'https://www.eventbrite.ie/d/ireland/events/')]


class NationalRetryTests(unittest.TestCase):
    def test_every_page_failing_raises_so_the_health_retry_runs(self):
        session = mock.Mock()
        session.get.side_effect = requests.ReadTimeout('slow')
        with self.assertRaises(RuntimeError):
            national_discovery.fetch_national_events(session=session, pages=PAGES)

    def test_one_page_failing_still_returns_the_others(self):
        ok = mock.Mock(text='<html></html>', url=PAGES[0][1], raise_for_status=lambda: None)
        session = mock.Mock()
        session.get.side_effect = [requests.ReadTimeout('slow'), ok]
        pages = PAGES + [('Other', 'https://example.ie/')]
        self.assertEqual(national_discovery.fetch_national_events(session=session, pages=pages), [])


if __name__ == '__main__':
    unittest.main()
