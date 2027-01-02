"""The US indices on the Charts page (Phil, 2027-01-02: "can we have US indexes added to the watchlist?").

Upstox is never asked here: its answers are made up in its documented shape.
"""

import asyncio
import gzip
import json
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


def _upstox(stamps, start=6900.0, volume=100):
    """Newest first and in India's time, as Upstox sends them."""
    rows = []
    for i, stamp in enumerate(stamps):
        o = start + i
        rows.append([datetime.fromtimestamp(stamp, us.IST).isoformat(), o, o + 3, o - 2, o + 1, volume, 0])
    return rows[::-1]


def _reply(data=None, status=200):
    return mock.Mock(status_code=status, json=lambda: {"status": "success", "data": data})


def _sessions(*days, step=5):
    return [_ny(d, 9, 30) + i * step * 60 for d in days for i in range(390 // step)]


WED, THU = date(2026, 12, 30), date(2026, 12, 31)


class Bars(unittest.TestCase):
    def test_a_session_over_midnight_in_india_is_one_day_in_winter_and_summer(self):
        for day, india_open in ((WED, "20:00"), (date(2026, 7, 8), "19:00")):
            bars = us.bars_of(_upstox(_sessions(day)), "5")
            self.assertEqual(len(bars), 78)
            self.assertEqual({datetime.fromtimestamp(b["t"], us.IST).date() for b in bars}, {day})
            real = datetime.fromtimestamp(us.to_real(bars[0]["t"]), us.IST)
            self.assertEqual(real.strftime("%H:%M"), india_open)
            last = datetime.fromtimestamp(us.to_real(bars[-1]["t"]), us.IST)
            self.assertEqual(last.date(), day + timedelta(days=1))

    def test_the_newest_price_and_the_close_join_the_bar_they_fall_in(self):
        got = us.bars_of(_upstox([_ny(WED, 15, 50), _ny(WED, 15, 55), _ny(WED, 15, 57, 12), _ny(WED, 16, 0)]), "5")
        self.assertEqual(len(got), 2)
        self.assertEqual((got[1]["o"], got[1]["h"], got[1]["l"], got[1]["c"]), (6901.0, 6906.0, 6899.0, 6904.0))

    def test_an_empty_bar_and_one_outside_the_session_are_left_out(self):
        saturday = date(2027, 1, 2)
        sent = _upstox([_ny(WED, 8, 0), _ny(WED, 9, 30), _ny(WED, 9, 35), _ny(WED, 18, 0), _ny(saturday, 11, 0)])
        sent[2][4] = None
        self.assertEqual(len(us.bars_of(sent, "5")), 1)

    def test_a_daily_candle_is_the_day_it_is_dated(self):
        sent = [["2026-12-31T00:00:00+05:30", 2, 5, 1, 4, 9, 0], ["2026-12-30T00:00:00+05:30", 1, 3, 1, 2, 8, 0]]
        got = us.bars_of(sent + sent[:1], "D")
        self.assertEqual(
            [(us.to_real(b["t"]), b["c"], b["v"]) for b in got], [(_ny(WED, 9, 30), 2, 8), (_ny(THU, 9, 30), 4, 9)]
        )

    def test_an_hour_is_built_from_quarters_and_starts_at_half_past_nine(self):
        got = us.bars_of(_upstox(_sessions(WED, step=15)), "60")
        self.assertEqual([us.to_real(b["t"]) for b in got][:2], [_ny(WED, 9, 30), _ny(WED, 10, 30)])
        self.assertEqual((len(got), got[0]["v"], got[0]["o"], got[0]["c"]), (7, 400, 6900, 6904))


class Names(unittest.TestCase):
    def test_the_three_are_found_on_upstoxs_list_under_either_name(self):
        rows = [
            {"instrument_key": "GLOBAL_INDEX|^GSPC", "name": "S&P", "trading_symbol": "S&P"},
            {"instrument_key": "GLOBAL_INDEX|UST", "name": "US Tech 100", "trading_symbol": "US TECH 100"},
            {"instrument_key": "GLOBAL_INDEX|US30", "name": "US 30", "trading_symbol": "US30"},
            {"instrument_key": "GLOBAL_INDEX|^DJI", "name": "Dow Jones", "trading_symbol": "^DJI"},
            {"instrument_key": "GLOBAL_INDEX|SGX NIFTY", "name": "GIFT NIFTY"},
            {"instrument_key": "GLOBAL_INDICATOR|SPX", "name": "SPX"},
        ]
        want = {"S&P 500": "GLOBAL_INDEX|^GSPC", "NASDAQ 100": "GLOBAL_INDEX|UST", "DOW JONES": "GLOBAL_INDEX|^DJI"}
        self.assertEqual(us.pick_keys(rows), want)
        self.assertEqual(us.pick_keys(rows[2:3]), {"DOW JONES": "GLOBAL_INDEX|US30"})

    def test_the_list_is_read_packed_and_kept_when_a_later_read_fails(self):
        self.addCleanup(setattr, us, "_keys", {})
        self.addCleanup(setattr, us, "_keys_at", float("-inf"))
        us._keys, us._keys_at = {}, float("-inf")
        packed = gzip.compress(json.dumps([{"instrument_key": "GLOBAL_INDEX|^DJI", "name": "Dow Jones"}]).encode())
        with mock.patch.object(us.requests, "get", return_value=mock.Mock(content=packed)):
            self.assertEqual(us.instrument_keys(), {"DOW JONES": "GLOBAL_INDEX|^DJI"})
        us._keys_at = float("-inf")
        with mock.patch.object(us.requests, "get", side_effect=OSError("down")):
            self.assertEqual(us.instrument_keys(), {"DOW JONES": "GLOBAL_INDEX|^DJI"})
            with self.assertRaisesRegex(us.Unavailable, "does not list S&P 500"):
                us._key("S&P 500")


KEYS = {name: f"GLOBAL_INDEX|{i}" for i, name in enumerate(us.INDICES)}


class Login(unittest.TestCase):
    def setUp(self):
        for name, value in (("_paused_until", 0.0), ("_login_at", float("-inf"))):
            setattr(us, name, value)
            self.addCleanup(setattr, us, name, value)
        env = mock.patch.dict(os.environ, {"UPSTOX_ACCESS_TOKEN": "old"})
        env.start()
        self.addCleanup(env.stop)

    def test_a_dead_login_is_renewed_once_and_asked_again(self):
        with (
            mock.patch.object(us.requests, "get", side_effect=[_reply(status=401), _reply({"a": 1})]) as get,
            mock.patch("upstox_token_manager.ensure_fresh_token", return_value="new"),
        ):
            self.assertEqual(us._get("/x"), {"a": 1})
        self.assertEqual(get.call_args.kwargs["headers"]["Authorization"], "Bearer new")

    def test_no_login_says_so_and_is_not_tried_again_at_once(self):
        os.environ["UPSTOX_ACCESS_TOKEN"] = ""
        with (
            mock.patch.object(us.requests, "get") as get,
            mock.patch("upstox_token_manager.ensure_fresh_token", return_value=None) as login,
        ):
            for _ in range(3):
                with self.assertRaisesRegex(us.Unavailable, "needs a new login"):
                    us._get("/x")
        self.assertEqual((get.call_count, login.call_count), (0, 1))

    def test_too_many_requests_stops_every_ask_for_a_while(self):
        with mock.patch.object(us.requests, "get", return_value=_reply(status=429)) as get:
            for _ in range(3):
                with self.assertRaisesRegex(us.Unavailable, "wait a minute"):
                    us._get("/x")
        self.assertEqual(get.call_count, 1)


class Prices(unittest.TestCase):
    def test_reading_never_waits_and_one_refresh_runs_at_a_time(self):
        queued = []
        asked = []
        quotes = us.Quotes(
            fetch=lambda: asked.append(1) or {n: {"price": 1.0} for n in us.INDICES}, start=queued.append
        )
        self.assertEqual(quotes.read(), {})
        self.assertEqual(quotes.read(), {})
        self.assertEqual((len(queued), asked), (1, []))
        queued.pop()()
        self.assertEqual(asked, [1])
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

    def test_one_request_brings_all_three_with_the_change_from_the_close_before(self):
        sent = {
            f"GLOBAL_INDEX:{i}": {"instrument_token": f"GLOBAL_INDEX|{i}", "last_price": price, "cp": 6900.0}
            for i, price in enumerate((6930.5, 6865.5, 0))
        }
        with (
            mock.patch.object(us, "instrument_keys", return_value=KEYS),
            mock.patch.object(us, "_get", return_value=sent) as get,
        ):
            got = us.last_quotes()
        self.assertEqual(get.call_count, 1)
        self.assertEqual(
            got,
            {
                "S&P 500": {"price": 6930.5, "change": 30.5, "pct": 0.44},
                "NASDAQ 100": {"price": 6865.5, "change": -34.5, "pct": -0.5},
            },
        )


class TheChart(unittest.TestCase):
    def setUp(self):
        for store in (app_module._market_chart_series, app_module._market_chart_failed, us._past):
            store.clear()
            self.addCleanup(store.clear)

    def _ask(self, now, stamps, daily=(), intraday=(), **kw):
        """Upstox's history is `stamps`, its daily candles `daily`, today's bars `intraday`."""

        def upstox(path, params=None):
            sent = intraday if "/intraday/" in path else daily if "/days/" in path else stamps
            if sent is None:
                raise us.Unavailable("Upstox answered with error 400")
            sent = sent if "/intraday/" in path or f"/{datetime.fromtimestamp(now, us.IST).date()}/" in path else ()
            return {"candles": _upstox(sent)}

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.fromtimestamp(now, tz)

        dhan = mock.AsyncMock(side_effect=AssertionError("asked the broker"))
        with (
            mock.patch.object(us, "_get", side_effect=upstox) as get,
            mock.patch.object(us, "instrument_keys", return_value=KEYS),
            mock.patch.object(app_module, "datetime", Clock),
            mock.patch.object(us, "datetime", Clock),
            mock.patch.object(app_module, "_request_broker_context", dhan),
        ):
            got = asyncio.run(app_module.market_chart_candles(None, symbol="s&p 500", **kw))
        return got, [call.args[0] for call in get.call_args_list]

    def test_the_levels_are_the_session_before_and_the_times_are_real(self):
        stamps = _sessions(WED) + _sessions(THU)[:20]
        past, today = _sessions(WED), _sessions(THU)[:20]
        got, _ = self._ask(_ny(THU, 11, 8), past, intraday=today, studies="EMA_20,RSI_14", cpr="60")
        self.assertEqual([b["t"] for b in got["candles"]], stamps)
        self.assertEqual((got["exchange"], got["market_open"], got["candle_source"]), ("US", True, "upstox"))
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
        for tf, asked in (("1m", 1), ("3m", 1), ("15m", 15), ("30m", 15), ("1h", 15)):
            app_module._market_chart_series.clear()  # 1m and 3m are one request
            us._past.clear()
            stamps = _sessions(date(2026, 12, 28), date(2026, 12, 29), WED, THU, step=asked)
            got, paths = self._ask(_ny(THU, 18, 0), stamps, timeframe=tf)
            self.assertIn(f"/historical-candle/GLOBAL_INDEX%7C0/minutes/{asked}/", paths[0])
            self.assertEqual(got["candles"][0]["t"], stamps[0], tf)
        app_module._market_chart_failed.clear()
        us._past.clear()
        days = [date(2026, 1, 5) + timedelta(days=i) for i in range(360) if (i % 7) < 5]
        for tf in ("1d", "1w"):
            got, paths = self._ask(_ny(THU, 18, 0), (), daily=[_ny(d, 0, 0) for d in days], timeframe=tf)
            self.assertEqual(got["last_day"], _ny(days[-1], 9, 30))

    def test_with_only_todays_minutes_the_levels_come_from_the_daily_candles(self):
        daily = [_ny(date(2026, 12, d), 0, 0) for d in (28, 29, 30)]
        got, _ = self._ask(_ny(THU, 11, 8), None, daily=daily, intraday=_sessions(THU)[:20], cpr="day")
        self.assertEqual(len(got["candles"]), 20)
        levels = got["sessions"][-1]["levels"]
        self.assertEqual((levels["PDH"], levels["PDL"]), (6905, 6900))

    def test_a_refusal_gives_its_reason_and_waits(self):
        refused = us.Unavailable("Upstox needs a new login")
        with (
            mock.patch.object(us, "_get", side_effect=refused) as get,
            mock.patch.object(us, "instrument_keys", return_value=KEYS),
        ):
            for _ in range(2):
                with self.assertRaises(app_module.HTTPException) as caught:
                    asyncio.run(app_module.market_chart_candles(None, symbol="DOW JONES"))
        self.assertEqual(caught.exception.status_code, 424)
        self.assertIn("DOW JONES candles did not load: Upstox needs a new login", caught.exception.detail)
        self.assertEqual(get.call_count, 2)  # history and today, once each


if __name__ == "__main__":
    unittest.main()
