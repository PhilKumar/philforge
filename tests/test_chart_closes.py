"""The NIFTY 50's last closes on the Charts watchlist, and how little they may ask of Dhan."""

import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine import chart_closes as cc  # noqa: E402

THU, FRI = date(2026, 12, 31), date(2027, 1, 1)
NAMES = ("RELIANCE", "TCS", "INFY", "ITC", "LT")


class TheCloses(unittest.TestCase):
    def setUp(self):
        self.day, self.asked, self.slept = FRI, [], []
        self.bars = [(THU, 100.0), (FRI, 102.0)]

    def _closes(self, fetch=None, start=lambda work: work()):
        def asked(name):
            self.asked.append(name)
            return fetch(name) if fetch else self.bars

        return cc.DayCloses(NAMES, asked, lambda: self.day, start, self.slept.append)

    def test_each_stock_is_asked_for_once_with_a_pause_between(self):
        closes = self._closes()
        closes.read()
        for _ in range(3):
            got = closes.read()
        self.assertEqual(got["TCS"], {"price": 102.0, "change": 2.0, "pct": 2.0})
        self.assertEqual((self.asked, len(got)), (list(NAMES), 5))
        self.assertEqual(self.slept, [cc.PAUSE_SEC] * 5)
        self.assertFalse(closes.busy)

    def test_reading_never_waits_and_one_round_runs_at_a_time(self):
        rounds = []
        closes = self._closes(start=rounds.append)
        self.assertEqual([closes.read(), closes.read()], [{}, {}])
        self.assertEqual((len(rounds), self.asked, closes.busy), (1, [], True))

    def test_while_nse_trades_nothing_is_asked(self):
        self.day = None
        self.assertEqual(self._closes().read(), {})
        self.assertEqual(self.asked, [])

    def test_the_open_ends_a_round(self):
        def fetch(name):
            self.day = None
            return self.bars

        self._closes(fetch).read()
        self.assertEqual(self.asked, ["RELIANCE"])

    def test_the_first_refusal_ends_the_round_for_a_while(self):
        closes = self._closes(mock.Mock(side_effect=RuntimeError("429")))
        for _ in range(5):
            closes.read()
        self.assertEqual(self.asked, ["RELIANCE"])

    def test_yesterdays_close_is_not_passed_off_as_todays(self):
        self.bars = self.bars[:1] * 2
        closes = self._closes()
        closes.read()
        self.assertEqual((closes.read(), len(self.asked)), ({}, 3))

    def test_a_name_dhan_does_not_list_is_passed_over(self):
        closes = self._closes(lambda name: [] if name == "TCS" else self.bars)
        closes.read()
        self.assertEqual(list(closes.read()), ["RELIANCE", "INFY", "ITC", "LT"])

    def test_what_was_streamed_is_kept_and_not_asked_for(self):
        closes = self._closes()
        closes.keep(FRI, {name: 205.0 for name in NAMES[:4]}, {name: 200.0 for name in NAMES[:3]})
        closes.read()
        self.assertEqual(self.asked, ["ITC", "LT"])  # ITC had no close to measure from
        self.assertEqual(closes.read()["INFY"]["pct"], 2.5)
        self.day = date(2027, 1, 4)
        self.assertEqual(closes.read(), {})


if __name__ == "__main__":
    unittest.main()
