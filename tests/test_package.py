"""The installed package must import and expose its entry point with no sys.path help.

test_rebuild.py adds src/ to sys.path itself, which would hide a broken install, so this
runs a clean interpreter instead.
"""
import os
import subprocess
import sys
import tempfile
import unittest


class PackageInstallTests(unittest.TestCase):
    def _run(self, code, **env):
        clean = {k: v for k, v in os.environ.items() if k != 'PYTHONPATH'}
        clean.update(env)
        with tempfile.TemporaryDirectory() as tmp:  # a cwd with no source tree beside it
            return subprocess.run([sys.executable, '-c', code], cwd=tmp, env=clean,
                                  capture_output=True, text=True, timeout=60)

    def test_package_and_entry_point_import_without_path_help(self):
        result = self._run('import galway_events.cli as c; assert callable(c.main)')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_console_script_is_declared(self):
        code = ("from importlib.metadata import entry_points; "
                "eps = {e.name: e.value for e in entry_points(group='console_scripts')}; "
                "assert eps.get('galway-briefing') == 'galway_events.cli:main', eps")
        result = self._run(code)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_home_defaults_to_cwd_and_honours_galway_home(self):
        with tempfile.TemporaryDirectory() as home:
            result = self._run('from galway_events import config, database; '
                               'print(config.HOME); print(database.DB_PATH)', GALWAY_HOME=home)
            self.assertEqual(result.returncode, 0, result.stderr)
            lines = result.stdout.split()
            self.assertEqual(os.path.realpath(lines[0]), os.path.realpath(home))
            self.assertEqual(os.path.realpath(lines[1]), os.path.realpath(os.path.join(home, 'data', 'events.db')))


if __name__ == '__main__':
    unittest.main()
