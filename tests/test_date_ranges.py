import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from galway_events.sources.web_events import _extract_dates


class RangeYearTests(unittest.TestCase):
    def test_start_without_a_year_takes_the_end_s_year(self):
        # The old parser rolled an unyeared start that was >30 days past into next year: 1 Oct 2027.
        self.assertEqual(_extract_dates('1 October - 30 November 2026'), [date(2026, 10, 1), date(2026, 11, 30)])

    def test_month_first_form_and_en_dash(self):
        self.assertEqual(_extract_dates('Oct 1 – Nov 30, 2026'), [date(2026, 10, 1), date(2026, 11, 30)])

    def test_range_across_new_year_starts_in_the_previous_year(self):
        self.assertEqual(_extract_dates('20 December - 3 January 2027'), [date(2026, 12, 20), date(2027, 1, 3)])

    def test_explicit_years_and_single_dates_are_unchanged(self):
        self.assertEqual(_extract_dates('5 December 2026 - 17 January 2027'), [date(2026, 12, 5), date(2027, 1, 17)])
        self.assertEqual(_extract_dates('23 June 2027'), [date(2027, 6, 23)])


if __name__ == '__main__':
    unittest.main()
