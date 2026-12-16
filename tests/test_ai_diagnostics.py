import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from galway_events import ai_providers, ai_split


def response(content, finish_reason='stop', completion_tokens=100):
    return types.SimpleNamespace(
        choices=[types.SimpleNamespace(finish_reason=finish_reason, message=types.SimpleNamespace(content=content))],
        usage=types.SimpleNamespace(completion_tokens=completion_tokens, total_tokens=completion_tokens + 500))


class ReadChoiceTests(unittest.TestCase):
    def test_complete_response_is_returned_stripped(self):
        self.assertEqual(ai_providers._read_choice(response(' {"a":1} ')), '{"a":1}')

    def test_output_cut_off_at_the_token_cap_is_an_error_naming_the_reason(self):
        with self.assertRaises(RuntimeError) as ctx:
            ai_providers._read_choice(response('{"picks": [', finish_reason='length', completion_tokens=750))
        self.assertIn('finish_reason=length', str(ctx.exception))
        self.assertIn('750', str(ctx.exception))

    def test_empty_response_reports_finish_reason(self):
        with self.assertRaises(RuntimeError) as ctx:
            ai_providers._read_choice(response('', finish_reason='length'))
        self.assertIn('finish_reason=length', str(ctx.exception))


class CallFailureTests(unittest.TestCase):
    pacer = types.SimpleNamespace(wait=lambda tokens: 0, sleep=lambda s: None)

    def test_failed_call_returns_none_and_records_label_and_real_error(self):
        problems = []
        with mock.patch.object(ai_split, 'generate_json', side_effect=Exception('Error code: 400 - json_validate_failed')):
            self.assertIsNone(ai_split._call('overview', 'ins', {}, 1300, self.pacer, problems))
        self.assertEqual(len(problems), 1)
        self.assertIn('overview', problems[0])
        self.assertIn('json_validate_failed', problems[0])

    def test_successful_call_records_nothing(self):
        problems = []
        with mock.patch.object(ai_split, 'generate_json', return_value='{"picks": []}'):
            self.assertEqual(ai_split._call('day 2026-12-21', 'ins', {}, 1200, self.pacer, problems), {'picks': []})
        self.assertEqual(problems, [])

    def test_rate_limit_that_never_clears_is_recorded(self):
        problems = []
        with mock.patch.object(ai_split, 'generate_json', side_effect=Exception('429 rate limit')):
            self.assertIsNone(ai_split._call('overview', 'ins', {}, 1300, self.pacer, problems))
        self.assertIn('rate', problems[0].lower())


if __name__ == '__main__':
    unittest.main()
