import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from galway_events.health import RunHealth
from galway_events.sources import rss


def parsed(entries=(), status=200, bozo=False):
    return types.SimpleNamespace(entries=list(entries), status=status, bozo=bozo, get=lambda k, d=None: d)


ENTRY = {'title': 'A story', 'link': 'https://news.example.ie/a', 'summary': 'x'}


class FetchFeedTests(unittest.TestCase):
    def fetch(self, feed):
        with mock.patch.object(rss.feedparser, 'parse', return_value=feed):
            return rss.fetch_feed('Galway events', 'https://feed.example/rss')

    def test_http_error_raises_so_the_retry_runs(self):
        with self.assertRaises(RuntimeError):
            self.fetch(parsed(status=503))

    def test_unreadable_feed_with_no_entries_raises(self):
        with self.assertRaises(RuntimeError):
            self.fetch(parsed(bozo=True))

    def test_genuinely_empty_feed_is_not_an_error(self):
        self.assertEqual(self.fetch(parsed()), [])

    def test_malformed_feed_that_still_has_entries_is_kept(self):
        self.assertEqual(len(self.fetch(parsed([ENTRY], bozo=True))), 1)


class AllowEmptyTests(unittest.TestCase):
    def test_empty_search_feed_is_not_flagged_but_errors_still_are(self):
        h = RunHealth(retries=0, delay=0, sleep=lambda s: None)
        self.assertEqual(h.guard('RSS Galway events', lambda: [], allow_empty=True), [])
        self.assertEqual(h.problems, [])

        def broken():
            raise RuntimeError('HTTP 503')
        h.guard('RSS Galway events', broken, allow_empty=True)
        self.assertEqual(len(h.problems), 1)


if __name__ == '__main__':
    unittest.main()
