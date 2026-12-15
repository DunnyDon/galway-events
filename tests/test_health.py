import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from galway_events.health import RunHealth


def health():
    return RunHealth(retries=1, delay=0, sleep=lambda s: None)


class GuardTests(unittest.TestCase):
    def test_returns_items_and_reports_nothing_when_source_works(self):
        h = health()
        self.assertEqual(h.guard('RSS a', lambda: [1, 2]), [1, 2])
        self.assertEqual(h.problems, [])

    def test_retries_once_then_succeeds_silently(self):
        calls = []
        def flaky():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError('boom')
            return [1]
        h = health()
        self.assertEqual(h.guard('Sport', flaky), [1])
        self.assertEqual(len(calls), 2)
        self.assertEqual(h.problems, [])

    def test_failing_twice_returns_empty_and_names_the_source_and_error(self):
        def broken():
            raise RuntimeError('503 from host')
        h = health()
        self.assertEqual(h.guard('Ticketmaster', broken), [])
        self.assertEqual(len(h.problems), 1)
        self.assertIn('Ticketmaster', h.problems[0])
        self.assertIn('503 from host', h.problems[0])

    def test_zero_items_is_a_problem_without_retrying(self):
        calls = []
        h = health()
        self.assertEqual(h.guard('Town Hall Theatre', lambda: calls.append(1) or []), [])
        self.assertEqual(len(calls), 1)
        self.assertIn('Town Hall Theatre', h.problems[0])
        self.assertIn('0', h.problems[0])


class AssessTests(unittest.TestCase):
    OK = dict(week_events=10, ai_enabled=True, golf={'enabled': True, 'verified_slots': 5}, forecasts=[{'x': 1}], min_week_events=5)

    def test_healthy_run_has_no_problems(self):
        h = health()
        h.assess(**self.OK)
        self.assertEqual(h.problems, [])

    def test_each_degradation_is_reported(self):
        h = health()
        h.assess(week_events=2, ai_enabled=False, golf={'enabled': True, 'verified_slots': 0}, forecasts=[], min_week_events=5)
        text = ' '.join(h.problems).lower()
        for word in ('date-only', 'only 2', 'golf', 'weather'):
            self.assertIn(word, text)

    def test_golf_not_enabled_is_not_a_problem(self):
        h = health()
        h.assess(**{**self.OK, 'golf': {'enabled': False}})
        self.assertEqual(h.problems, [])


class AlertTests(unittest.TestCase):
    def test_alert_goes_to_owner_only_and_lists_every_problem(self):
        from unittest import mock
        from galway_events.mail import send
        sent = []
        with mock.patch.multiple(send, SMTP_HOST='h', SMTP_USERNAME='u', SMTP_PASSWORD='p', EMAIL_FROM='me@x.ie',
                                 EMAIL_TO=['friend@x.ie', 'me@x.ie'], ALERT_TO=['me@x.ie'], _deliver=sent.append):
            send.send_alert(['Sport returned 0 items', 'Weather forecast came back empty'])
        msg = sent[0]
        self.assertEqual(msg['To'], 'me@x.ie')
        self.assertIn('2 problems', msg['Subject'])
        body = msg.get_content()
        self.assertIn('Sport returned 0 items', body)
        self.assertIn('Weather forecast came back empty', body)


if __name__ == '__main__':
    unittest.main()
