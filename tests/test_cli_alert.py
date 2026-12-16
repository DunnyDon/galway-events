import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.modules.setdefault('feedparser', types.SimpleNamespace(parse=lambda *a, **k: types.SimpleNamespace(entries=[])))
if 'galway_events.ai_providers' not in sys.modules:
    sys.modules['galway_events.ai_providers'] = types.SimpleNamespace(generate_json=lambda *a, **k: None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from galway_events import cli


class AlertFlagTests(unittest.TestCase):
    def test_alert_flag_sends_the_message_to_the_owner_and_skips_the_run(self):
        with mock.patch.object(cli, 'send_alert') as alert, mock.patch.object(cli, 'run') as run, mock.patch.object(cli, '_setup_logging'):
            cli.main(['--alert', 'Pi update failed'])
        alert.assert_called_once_with(['Pi update failed'])
        run.assert_not_called()

    def test_without_the_flag_it_runs_the_briefing(self):
        with mock.patch.object(cli, 'send_alert') as alert, mock.patch.object(cli, 'run') as run, mock.patch.object(cli, '_setup_logging'):
            cli.main(['--send'])
        run.assert_called_once_with(send_message=True)
        alert.assert_not_called()


if __name__ == '__main__':
    unittest.main()
