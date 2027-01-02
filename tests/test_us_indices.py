"""The US indices on the Charts page (Phil, 2027-01-02: "can we have US indexes added to the watchlist?").

Yahoo is never asked here: its answers are made up in its own shape.
"""

import asyncio
import os
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

os.environ.setdefault("PHILFORGE_SKIP_STARTUP_JOBS", "1")
os.environ.setdefault("PHILFORGE_STARTUP_ENGINE_RESTORE", "0")

import app as app_module  # noqa: E402
import us_indices as us  # noqa: E402

NY = us.NEW_YORK


def _ny(day, hour, minute, second=0):
    return int(datetime(day.year, day.month, day.day, hour, minute, second, tzinfo=NY).timestamp())


def _yahoo(stamps, start=6900.0, volume=100):
    opens = [start + i for i in range(len(stamps))]
    quote = {
        "open": opens,
        "high": [o + 3 for o in opens],
        "low": [o - 2 for o in opens],
        "close": [o + 1 for o in opens],
    }
    return {"timestamp": stamps, "indicators": {"quote": [{**quote, "volume": [volume] * len(stamps)}]}, "meta": {}}


def _sessions(*days, step=5):
    return [_ny(d, 9, 30) + i * step * 60 for d in days for i in range(390 // step)]


WED, THU = date(2026, 12, 30), date(2026, 12, 31)


class Bars(unittest.TestCase):
    def test_a_session_over_midnight_in_india_is_one_day_in_winter_and_summer(self):
        for day, india_open in ((WED, "20:00"), (date(2026, 7, 8), "19:00")):
            bars = us.bars_of(_yahoo(_sessions(day)), "5")
            self.assertEqual(len(bars), 78)
            self.assertEqual({datetime.fromtimestamp(b["t"], us.IST).date() for b in bars}, {day})
            real = datetime.fromtimestamp(us.to_real(bars[0]["t"]), us.IST)
            self.assertEqual(real.strftime("%H:%M"), india_open)
            last = datetime.fromtimestamp(us.to_real(bars[-1]["t"]), us.IST)
            self.assertEqual(last.date(), day + timedelta(days=1))

    def test_the_newest_price_and_the_close_join_the_bar_they_fall_in(self):
        got = us.bars_of(_yahoo([_ny(WED, 15, 50), _ny(WED, 15, 55), _ny(WED, 15, 57, 12), _ny(WED, 16, 0)]), "5")
        self.assertEqual(len(got), 2)
        self.assertEqual((got[1]["o"], got[1]["h"], got[1]["l"], got[1]["c"]), (6901.0, 6906.0, 6899.0, 6904.0))

    def test_an_empty_bar_and_one_outside_the_session_are_left_out(self):
        sent = _yahoo([_ny(WED, 8, 0), _ny(WED, 9, 30), _ny(WED, 9, 35)])
        sent["indicators"]["quote"][0]["close"][2] = None
        self.assertEqual(len(us.bars_of(sent, "5")), 1)

    def test_a_day_sent_twice_is_one_daily_bar(self):
        got = us.bars_of(_yahoo([_ny(WED, 9, 30), _ny(THU, 9, 30), _ny(THU, 13, 5)]), "D")
        self.assertEqual([b["v"] for b in got], [100, 100])
        self.assertEqual(got[1]["c"], 6903.0)


class Prices(unittest.TestCase):
    def test_reading_never_waits_and_one_refresh_runs_at_a_time(self):
        queued = []
        asked = []
        quotes = us.Quotes(fetch=lambda t: asked.append(t) or {"price": 1.0}, start=queued.append)
        self.assertEqual(quotes.read(), {})
        self.assertEqual(quotes.read(), {})
        self.assertEqual((len(queued), asked), (1, []))
        queued.pop()()
        self.assertEqual(asked, ["^GSPC", "^NDX", "^DJI"])
        self.assertEqual(list(quotes.read()), ["S&P 500", "NASDAQ 100", "DOW JONES"])
        self.assertEqual(queued, [])

    def test_a_refusal_slows_it_down_and_old_prices_go(self):
        quotes = us.Quotes(fetch=mock.Mock(side_effect=RuntimeError("429")), start=lambda work: work())
        quotes._rows["S&P 500"] = (us.time.monotonic() - 5000, {"price": 1.0})
        self.assertEqual(quotes.read(), {})
        first = quotes._next - us.time.monotonic()
        quotes._next = 0
        quotes.read()
        self.assertGreater(quotes._next - us.time.monotonic(), first * 1.5)

    def test_too_many_requests_stops_every_ask_for_a_while(self):
        self.addCleanup(setattr, us, "_paused_until", 0.0)
        refused = mock.Mock(status_code=429, raise_for_status=mock.Mock(side_effect=RuntimeError("429")))
        with mock.patch.object(us.requests, "get", return_value=refused) as get:
            for _ in range(3):
                with self.assertRaises(RuntimeError):
                    us.last_quote("^GSPC")
        self.assertEqual(get.call_count, 1)

    def test_the_change_is_from_the_close_before(self):
        meta = {"regularMarketPrice": 6930.5, "chartPreviousClose": 6900.0}
        with mock.patch.object(us, "_ask", return_value={"meta": meta}):
            self.assertEqual(us.last_quote("^GSPC"), {"price": 6930.5, "change": 30.5, "pct": 0.44})


class TheChart(unittest.TestCase):
    def setUp(self):
        for store in (app_module._market_chart_series, app_module._market_chart_failed):
            store.clear()
            self.addCleanup(store.clear)

    def _ask(self, now, stamps, **kw):
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.fromtimestamp(now, tz)

        dhan = mock.AsyncMock(side_effect=AssertionError("asked the broker"))
        with (
            mock.patch.object(us, "_ask", return_value=_yahoo(stamps)) as yahoo,
            mock.patch.object(app_module, "datetime", Clock),
            mock.patch.object(app_module, "_request_broker_context", dhan),
        ):
            got = asyncio.run(app_module.market_chart_candles(None, symbol="s&p 500", **kw))
        return got, yahoo

    def test_the_levels_are_the_session_before_and_the_times_are_real(self):
        stamps = _sessions(WED) + _sessions(THU)[:20]
        got, yahoo = self._ask(_ny(THU, 11, 8), stamps, studies="EMA_20,RSI_14", cpr="60")
        self.assertEqual([b["t"] for b in got["candles"]], stamps)
        self.assertEqual((got["exchange"], got["market_open"], got["candle_source"]), ("US", True, "yahoo"))
        (today,) = got["sessions"]
        self.assertEqual((today["start"], today["end"]), (_ny(THU, 9, 30), _ny(THU, 15, 59)))
        self.assertEqual((today["levels"]["PDH"], today["levels"]["PDL"]), (6900 + 77 + 3, 6898))
        self.assertEqual(
            [(o["id"], o["start"]) for o in got["openings"]], [("ib1", _ny(WED, 9, 30)), ("ib1", _ny(THU, 9, 30))]
        )
        self.assertIsNone(got["next_session"])
        self.assertEqual(len(got["studies"]["RSI_14"]["line"]), len(stamps))
        self.assertEqual(got["supertrend"][-1]["t"], stamps[-1])
        # The page's own clock for it: 11:08 in New York, on that day.
        wall = datetime.fromtimestamp(_ny(THU, 11, 8) + got["session"]["shift"], us.IST)
        self.assertEqual(wall.strftime("%Y-%m-%d %H:%M"), "2026-12-31 11:08")

    def test_after_the_close_the_next_weekday_gets_its_levels(self):
        friday = date(2027, 1, 8)
        got, _ = self._ask(_ny(friday, 17, 0), _sessions(date(2027, 1, 7), friday))
        self.assertFalse(got["market_open"])
        self.assertEqual(got["next_session"]["start"], _ny(date(2027, 1, 11), 9, 30))
        self.assertEqual(got["next_session"]["end"], _ny(date(2027, 1, 11), 16, 0))

    def test_an_american_holiday_is_shut(self):
        got, _ = self._ask(_ny(date(2027, 1, 1), 11, 0), _sessions(WED, THU))
        self.assertFalse(got["market_open"])

    def test_every_timeframe_loads(self):
        for tf, asked in (("1m", "1m"), ("3m", "1m"), ("15m", "15m"), ("30m", "15m"), ("1h", "60m")):
            app_module._market_chart_series.clear()  # 1m and 3m are one request
            stamps = _sessions(date(2026, 12, 28), date(2026, 12, 29), WED, THU, step=int(asked[:-1]))
            got, yahoo = self._ask(_ny(THU, 18, 0), stamps, timeframe=tf)
            self.assertEqual(yahoo.call_args.args[1]["interval"], asked)
            self.assertEqual(got["candles"][0]["t"], stamps[0], tf)
        days = [date(2026, 1, 5) + timedelta(days=i) for i in range(360) if (i % 7) < 5]
        for tf in ("1d", "1w"):
            got, yahoo = self._ask(_ny(THU, 18, 0), [_ny(d, 9, 30) for d in days], timeframe=tf)
            self.assertEqual(yahoo.call_args.args[1]["interval"], "1d")
            self.assertEqual(got["last_day"], _ny(days[-1], 9, 30))

    def test_yahoo_down_says_so_and_waits(self):
        with mock.patch.object(us, "_ask", side_effect=RuntimeError("no")) as yahoo:
            for _ in range(2):
                with self.assertRaises(app_module.HTTPException) as caught:
                    asyncio.run(app_module.market_chart_candles(None, symbol="DOW JONES"))
        self.assertIn("DOW JONES candles did not load", caught.exception.detail)
        self.assertEqual(yahoo.call_count, 1)


if __name__ == "__main__":
    unittest.main()
