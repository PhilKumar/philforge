"""The Charts page: its numbers are the books' numbers, and it never costs them a price.

Phil, 2026-12-31: "I need a page like a trading view app with only charts".
"""

import asyncio
import os
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import pandas as pd

os.environ.setdefault("PHILFORGE_SKIP_STARTUP_JOBS", "1")
os.environ.setdefault("PHILFORGE_STARTUP_ENGINE_RESTORE", "0")

import app as app_module  # noqa: E402
import market_charts as mc  # noqa: E402
from engine import indicators as ind  # noqa: E402
from engine.indicators import cpr, supertrend  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def _bars(days=3, step=5, start="2026-12-28"):
    out = []
    for d, day in enumerate(pd.bdate_range(start, periods=days)):
        for i in range(375 // step):
            stamp = (day + pd.Timedelta(hours=9, minutes=15 + i * step)).tz_localize("Asia/Kolkata")
            base = 25000 + d * 60 + 90 * (((i // 9) % 4) - 1.5) + (i % 5) * 4
            out.append({"t": int(stamp.timestamp()), "o": base, "h": base + 14, "l": base - 11, "c": base + 6})
    return out


def _frame(bars):
    index = pd.DatetimeIndex([pd.Timestamp(b["t"], unit="s", tz="Asia/Kolkata").tz_localize(None) for b in bars])
    return pd.DataFrame(
        [{"open": b["o"], "high": b["h"], "low": b["l"], "close": b["c"], "volume": 1} for b in bars], index=index
    )


class TheNumbersAreTheEngines(unittest.TestCase):
    def test_every_level_is_the_one_the_books_read(self):
        bars = _bars()
        frame = _frame(bars)
        engine = cpr(frame).iloc[-1]
        levels = mc.sessions(bars, (15, 30))[-1]["levels"]
        names = {"P": "pivot", "TC": "tc", "BC": "bc"}
        checked = 0
        for name, value in levels.items():
            if name in ("PDH", "PDL"):
                continue
            self.assertAlmostEqual(value, float(engine[names.get(name, name)]), delta=0.006, msg=name)
            checked += 1
        self.assertEqual(checked, 21)

    def test_the_levels_on_phils_own_screenshot(self):
        # 30-Dec-2026 on Phil's TradingView: PDH 25,428.95, PDL 25,141.80, and the
        # previous close its header implies (25,078.65 + 196.20).
        day = [{"t": 0, "o": 25200, "h": 25428.95, "l": 25141.80, "c": 25274.85}]
        got = mc.day_levels(day)
        shown = {
            "R5": 25989.22, "R4": 25849.15, "R3": 25709.08, "R2": 25569.02, "R1": 25421.93, "P": 25281.87,
            "S1": 25134.78, "S2": 24994.72, "S3": 24847.63, "S4": 24700.55, "S5": 24553.47,
        }  # fmt: skip
        for name, value in shown.items():
            self.assertAlmostEqual(got[name], value, delta=0.06, msg=name)

    def test_the_supertrend_is_the_engines_and_tags_each_turn(self):
        bars = _bars()
        got = mc.supertrend_points(bars, 10, 2.0)
        engine = supertrend(_frame(bars), 10, 2.0)
        self.assertEqual([p["d"] for p in got["points"]], [int(d) for d in engine["supertrend_dir"]][10:])
        turns = sum(1 for a, b in zip(got["points"], got["points"][1:]) if a["d"] != b["d"])
        self.assertGreater(turns, 0)
        self.assertEqual(len(got["flips"]), turns)

    def test_the_first_day_has_no_levels_and_today_runs_to_the_close(self):
        bars = _bars(days=3)[:-40]
        got = mc.sessions(bars, (15, 30))
        self.assertEqual(len(got), 2)
        self.assertEqual(datetime.fromtimestamp(got[-1]["end"], mc.IST).strftime("%H:%M"), "15:29")

    def test_the_daily_chart_gets_the_day_still_trading(self):
        five = _bars(days=2)
        out = mc.with_today([{"t": five[0]["t"], "o": 1, "h": 2, "l": 0, "c": 1}], five)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[-1]["c"], five[-1]["c"])
        self.assertEqual(mc.with_today(out, five), out)


class TheStudies(unittest.TestCase):
    """Phil, 2026-12-31: "Add indicators to chart like TV ... Mainly which we use as in other charts"."""

    def setUp(self):
        self.bars = _bars()
        for i, bar in enumerate(self.bars):
            bar["v"] = 1000 + (i * 37) % 900
        self.frame = _frame(self.bars).assign(volume=[b["v"] for b in self.bars])

    def _values(self, ids, bars=None, minutes=5):
        return mc.study_values(bars or self.bars, mc.parse_studies(ids), minutes)

    def test_each_line_is_the_one_a_strategy_reads(self):
        close, frame = self.frame["close"], self.frame
        bands, line, stoch = (
            ind.bollinger_bands(close, 20, 2),
            ind.macd(close, 12, 26, 9),
            ind.stochastic_rsi(close, 14),
        )
        trend, opening = ind.adx(frame, 14), ind.orb(frame, window_minutes=15, market_open_str="09:15")
        want = {
            ("EMA_20", "line"): ind.ema(close, 20), ("SMA_50", "line"): ind.sma(close, 50),
            ("BB_20_2", "upper"): bands["bb_upper"], ("BB_20_2", "lower"): bands["bb_lower"],
            ("VWAP", "line"): ind.vwap(frame), ("ORB_15", "high"): opening["ORB_High"], ("ORB_15", "low"): opening["ORB_Low"],
            ("RSI_14", "line"): ind.rsi(close, 14), ("ATR_14", "line"): ind.atr(frame, 14),
            ("MACD_12_26_9", "line"): line["macd_line"], ("MACD_12_26_9", "signal"): line["macd_signal"],
            ("MACD_12_26_9", "histogram"): line["macd_histogram"],
            ("StochRSI_14", "k"): stoch["stoch_rsi_k"], ("StochRSI_14", "d"): stoch["stoch_rsi_d"],
            ("ADX_14", "adx"): trend["ADX"], ("ADX_14", "plus"): trend["ADX_plus_di"], ("ADX_14", "minus"): trend["ADX_minus_di"],
        }  # fmt: skip
        got = self._values(",".join(dict.fromkeys(ident for ident, _ in want)))
        for (ident, key), series in want.items():
            values = got[ident][key]
            self.assertEqual(len(values), len(self.bars), ident)
            shown = [(a, float(b)) for a, b in zip(values, series) if a is not None]
            self.assertGreater(len(shown), 100, ident)
            for a, b in shown:
                self.assertAlmostEqual(a, b, delta=0.0001, msg=f"{ident} {key}")

    def test_nothing_is_drawn_where_there_is_nothing_honest_to_draw(self):
        index = [{**b, "v": 0} for b in self.bars]
        self.assertEqual(self._values("VWAP", index), {"VWAP": {}})
        self.assertEqual(self._values("ORB_15", minutes=60), {"ORB_15": {}})
        self.assertEqual(self._values("ORB_15,VWAP", minutes=1440), {"ORB_15": {}, "VWAP": {}})
        # No warm-up numbers, and no opening range before it is over.
        self.assertEqual(self._values("RSI_14")["RSI_14"]["line"][:14], [None] * 14)
        high = self._values("ORB_15")["ORB_15"]["high"]
        self.assertEqual(high[75:78], [None] * 3)
        self.assertEqual(high[78], max(b["h"] for b in self.bars[75:78]))

    def test_only_known_studies_with_sane_numbers(self):
        self.assertEqual(mc.parse_studies(""), [])
        self.assertEqual([x[0] for x in mc.parse_studies("EMA_20, EMA_20,EMA_50")], ["EMA_20", "EMA_50"])
        for bad in (
            "NOPE_1", "EMA", "EMA_1", "EMA_20.5", "EMA_nan", "EMA_x", "RSI_14_2", "MACD_26_12_9", "BB_20_9",
            ",".join(f"EMA_{n}" for n in range(2, 30)),
        ):  # fmt: skip
            with self.assertRaises(ValueError, msg=bad):
                mc.parse_studies(bad)


class PhilsOwnScript(unittest.TestCase):
    """The parts of My_Indicator/Indicator that need more than one day's bars.

    Phil, 2026-12-31: "Is all my indicator script added as well?"
    """

    CLOSE = (15, 30)

    def test_which_period_the_levels_come_from(self):
        got = {tf: mc.pivot_span(minutes) for tf, (_, minutes, _) in mc.TIMEFRAMES.items()}
        self.assertEqual(
            got,
            {
                "1m": "day",
                "3m": "day",
                "5m": "day",
                "15m": "day",
                "30m": "week",
                "1h": "week",
                "1d": "month",
                "1w": "year",
            },
        )

    def test_a_period_picked_by_hand_and_the_timeframes_own_where_it_cannot_fit(self):
        self.assertEqual(mc.chosen_span(5, "auto"), "day")
        self.assertEqual(mc.chosen_span(5, "month"), "month")
        self.assertEqual(mc.chosen_span(60, "day"), "day")
        self.assertEqual(mc.chosen_span(1440, "day"), "month")
        self.assertEqual(mc.chosen_span(10080, "week"), "year")
        self.assertEqual(mc.chosen_span(10080, "quarter"), "quarter")
        self.assertRaises(ValueError, mc.chosen_span, 5, "fortnight")
        self.assertEqual(mc.period_of(_bars(1, 375, "2026-12-31")[0]["t"], "quarter"), "2026-Q4")

    def test_last_months_levels_on_a_5_minute_chart_come_from_the_daily_candles(self):
        daily = [{"t": b["t"], "o": 1, "h": 10 + i, "l": 1, "c": 5} for i, b in enumerate(_bars(70, 375, "2026-09-10"))]
        five = _bars(days=2, start="2026-12-09")
        (got,) = mc.sessions(five, self.CLOSE, span="month", daily=daily)
        november = [b for b in daily if mc.day_of(b["t"]).startswith("2026-11")]
        self.assertEqual(got["levels"], mc.day_levels(november))
        self.assertEqual((got["start"], got["end"]), (five[0]["t"], five[-1]["t"] + 240))  # to 15:29

    def test_a_week_reads_the_whole_week_before_it(self):
        bars = _bars(days=13, step=15, start="2026-12-02")  # Wed 2 Dec to Fri 18 Dec
        weeks = {}
        for b in bars:
            weeks.setdefault(mc.period_of(b["t"], "week"), []).append(b)
        self.assertEqual(list(weeks), ["2026-11-30", "2026-12-07", "2026-12-14"])
        # The first week is cut short by where the candles start, so the week
        # after it gets nothing rather than levels from half a week.
        (only,) = mc.sessions(bars, self.CLOSE, span="week")
        self.assertEqual(only["levels"], mc.day_levels(weeks["2026-12-07"]))
        self.assertEqual(only["start"], weeks["2026-12-14"][0]["t"])

    def test_a_month_on_the_daily_chart(self):
        bars = [{"t": b["t"], "o": 1, "h": 10 + i, "l": 1, "c": 5} for i, b in enumerate(_bars(70, 375, "2026-09-10"))]
        got = mc.sessions(bars, self.CLOSE, span="month")
        self.assertEqual([mc.period_of(s["start"], "month") for s in got], ["2026-11", "2026-12"])
        october = [b for b in bars if mc.day_of(b["t"]).startswith("2026-10")]
        self.assertEqual(got[0]["levels"], mc.day_levels(october))

    def test_a_weekly_bar_is_its_days_and_the_week_still_trading_counts(self):
        days = _bars(days=7, step=375, start="2026-12-23")  # Wed 23 Dec to Thu 31 Dec
        for i, b in enumerate(days):
            b.update(o=100 + i, h=200 + i, l=50 - i, c=150 + i, v=10)
        got = mc.weekly(days)
        self.assertEqual([mc.day_of(b["t"]) for b in got], ["2026-12-23", "2026-12-28"])
        self.assertEqual({k: got[1][k] for k in "ohlcv"}, {"o": 103, "h": 206, "l": 44, "c": 156, "v": 40})

    def test_the_next_session_keeps_the_weeks_levels_until_the_week_ends(self):
        bars = _bars(days=13, step=15, start="2026-12-02")
        monday = int(pd.Timestamp("2026-12-21 09:15", tz="Asia/Kolkata").timestamp())
        friday = [b for b in bars if mc.period_of(b["t"], "week") == "2026-12-14"]
        self.assertEqual(mc.next_levels(bars, monday, "week"), mc.day_levels(friday))
        self.assertEqual(
            mc.next_levels(bars[:-25], friday[-1]["t"], "week"),
            mc.sessions(bars, self.CLOSE, span="week")[0]["levels"],
        )

    def test_the_opening_lines_wait_for_their_window_and_never_guess(self):
        bars = _bars(days=2)
        got = {(s["id"], mc.day_of(s["start"])): s for s in mc.openings(bars, 5, self.CLOSE)}
        self.assertEqual(len(got), 4)
        hour, first = bars[75:87], bars[75:78]
        for name, window in (("ib1", hour), ("ib4", first)):
            line = got[(name, "2026-12-29")]
            self.assertEqual((line["high"], line["low"]), (max(b["h"] for b in window), min(b["l"] for b in window)))
        # 10:10 is the hour's last bar: with nothing after it, it is still forming.
        still = mc.openings(bars[:87], 5, self.CLOSE)
        self.assertNotIn(("ib1", "2026-12-29"), {(s["id"], mc.day_of(s["start"])) for s in still})
        # A 30-minute bar runs over 09:30; two of them make the hour.
        self.assertEqual({s["id"] for s in mc.openings(_bars(days=2, step=30), 30, self.CLOSE)}, {"ib1"})
        self.assertEqual(mc.openings(bars, 1440, self.CLOSE), [])

    def test_the_cpr_of_each_hour_is_the_hour_before_its(self):
        bars = _bars(days=2)
        got = mc.extra_cpr(bars, 5, 60, (9, 15), self.CLOSE)
        self.assertEqual(len(got), 13)  # seven candles a day, the last of 15 minutes; the first has none before it
        want = mc.day_levels(bars[:12])
        self.assertEqual(got[0]["start"], bars[12]["t"])
        self.assertEqual(got[0]["levels"], {k: want[k] for k in got[0]["levels"]})
        self.assertEqual(len(got[0]["levels"]), 11)
        four = mc.extra_cpr(bars, 5, 240, (9, 15), self.CLOSE)
        self.assertEqual(
            [time.strftime("%H:%M", time.gmtime(s["start"] + 19800)) for s in four], ["13:15", "09:15", "13:15"]
        )
        self.assertEqual(mc.extra_cpr(bars, 60, 60, (9, 15), self.CLOSE), [])


class _Client:
    """Only candles exist here: asking this broker for a quote is an error."""

    def __init__(self, bars, fail=False):
        self.bars, self.fail, self.asked = bars, fail, []

    def get_historical_data(self, **kw):
        self.asked.append(kw)
        if self.fail:
            raise RuntimeError("429")
        return _frame(self.bars)


class WhatItAsksDhanFor(unittest.TestCase):
    def setUp(self):
        for store in (app_module._market_chart_series, app_module._market_chart_failed):
            store.clear()
            self.addCleanup(store.clear)

    def _ask(self, client, *requests, spec=None):
        spec = spec or {"scrip": 13, "seg": "IDX_I", "label": "NIFTY 50", "kind": "index"}

        async def run():
            return await asyncio.gather(
                *(app_module.market_chart_candles(None, **kw) for kw in requests), return_exceptions=True
            )

        with (
            mock.patch.object(app_module, "_request_broker_context", mock.AsyncMock(return_value=({}, client, "user"))),
            mock.patch.object(app_module._ob, "underlying_spec", lambda name, exp="": spec),
            mock.patch.object(app_module, "_is_scalp_underlying", lambda name: name != "NOPE"),
            mock.patch.object(app_module, "_user_zerodha_client", side_effect=RuntimeError("no login")),
        ):
            return asyncio.run(run())

    def test_many_pages_and_settings_share_one_request(self):
        client = _Client(_bars())
        out = self._ask(client, *({"symbol": "nifty", "ema": n} for n in (9, 20, 50, 100)))
        self.assertEqual([o["status"] for o in out], ["ok"] * 4)
        self.assertEqual(len(client.asked), 1)
        self.assertEqual(client.asked[0]["candle_type"], "5")

    def test_after_a_refusal_it_waits_and_shows_the_old_candles(self):
        good = _Client(_bars())
        self._ask(good, {"symbol": "NIFTY"})
        key = next(iter(app_module._market_chart_series))
        stamp, candles, source = app_module._market_chart_series[key]
        app_module._market_chart_series[key] = (stamp - 10_000, candles, source)
        bad = _Client([], fail=True)
        first, second = self._ask(bad, {"symbol": "NIFTY"}, {"symbol": "NIFTY"})
        self.assertTrue(first["stale"] and second["stale"])
        self.assertEqual(len(first["candles"]), len(candles))
        self.assertEqual(len(bad.asked), 1)

    def test_a_first_load_that_fails_says_so(self):
        (out,) = self._ask(_Client([], fail=True), {"symbol": "NIFTY"})
        self.assertEqual(out.status_code, 424)  # a 5xx would lose its reason in error_handlers.py
        self.assertIn("did not load", out.detail)

    def test_bad_asks_never_reach_the_broker(self):
        client = _Client(_bars())
        out = self._ask(
            client, {"symbol": "NOPE"}, {"symbol": "NIFTY", "ema": 9999}, {"symbol": "NIFTY", "st_period": 0}
        )
        self.assertEqual([o.status_code for o in out], [422] * 3)
        self.assertEqual(client.asked, [])

    def test_3m_and_30m_are_built_from_what_dhan_serves(self):
        client = _Client(_bars(step=1))
        (three,) = self._ask(client, {"symbol": "NIFTY", "timeframe": "3m"})
        self.assertEqual(client.asked[-1]["candle_type"], "1")
        self.assertEqual(len(three["candles"]), 375)
        client = _Client(_bars(step=15))
        (half,) = self._ask(client, {"symbol": "NIFTY", "timeframe": "30m"})
        self.assertEqual(client.asked[-1]["candle_type"], "15")
        self.assertEqual(len(half["candles"]), 39)

    def test_the_studies_and_the_volume_come_with_the_candles(self):
        client = _Client(_bars())
        five, half_hour, bad = self._ask(
            client,
            {"symbol": "NIFTY", "studies": "RSI_14,SMA_50"},
            {"symbol": "NIFTY", "timeframe": "30m", "studies": "RSI_14"},
            {"symbol": "NIFTY", "studies": "RSI_0"},
        )
        self.assertEqual(sorted(five["studies"]), ["RSI_14", "SMA_50"])
        self.assertEqual(len(five["studies"]["RSI_14"]["line"]), len(five["candles"]))
        self.assertEqual({b["v"] for b in five["candles"]}, {1})
        self.assertEqual(half_hour["candles"][0]["v"], 6)  # the six 5-minute bars it was built from
        self.assertEqual(bad.status_code, 422)

    def test_the_levels_name_their_period_and_the_extra_cpr_is_only_sent_when_asked_for(self):
        plain, asked, hourly = self._ask(
            _Client(_bars()),
            {"symbol": "NIFTY"},
            {"symbol": "NIFTY", "cpr": "60,240,7"},
            {"symbol": "NIFTY", "timeframe": "1h"},
        )
        self.assertEqual((plain["pivot_span"], plain["extra_cpr"]), ("day", {}))
        self.assertEqual(sorted(asked["extra_cpr"]), ["240", "60"])
        self.assertTrue(asked["extra_cpr"]["60"] and plain["openings"])
        self.assertEqual(hourly["pivot_span"], "week")

    def test_the_period_picked_for_the_levels(self):
        client = _Client(_bars(days=40, step=375, start="2026-11-02"))
        ask = {"symbol": "NIFTY", "pivots": "week"}
        week, again, back, bad = self._ask(client, ask, ask, {**ask, "pivots_back": 2}, {**ask, "pivots": "x"})
        self.assertEqual((week["pivot_span"], again["pivot_span"]), ("week", "week"))
        self.assertEqual(sorted(a["candle_type"] for a in client.asked), ["5", "D"])
        self.assertEqual(len(back["sessions"]), 2)
        self.assertGreater(len(week["sessions"]), 2)
        self.assertEqual(bad.status_code, 422)

    def test_the_weekly_chart(self):
        days = [
            {"t": b["t"], "o": 100, "h": 200 + i, "l": 50, "c": 100 + i}
            for i, b in enumerate(_bars(days=560, step=375, start="2024-11-07"))
        ]
        client = _Client(days)
        week, day = self._ask(client, {"symbol": "NIFTY", "timeframe": "1w"}, {"symbol": "NIFTY", "timeframe": "1d"})
        self.assertEqual(sorted(a["candle_type"] for a in client.asked), ["5", "D", "D"])
        self.assertEqual(len(week["candles"]), len({mc.period_of(b["t"], "week") for b in days}))
        # The price's move is the day's, and the newest day says the week is this one.
        for key in ("price", "change", "pct", "last_day"):
            self.assertEqual(week[key], day[key], key)
        self.assertEqual(week["last_day"], days[-1]["t"])
        self.assertEqual((week["pivot_span"], week["next_session"], week["openings"]), ("year", None, []))
        last_year = [b for b in days if mc.day_of(b["t"]).startswith("2025")]
        self.assertEqual(week["sessions"][-1]["levels"], mc.day_levels(last_year))

    def test_the_next_day_starts_where_the_axis_carries_on(self):
        (out,) = self._ask(_Client(_bars(start="2026-12-21")), {"symbol": "NIFTY"})
        nxt = out["next_session"]
        self.assertEqual(nxt["start"], nxt["future_t0"])
        self.assertEqual(nxt["end"] - nxt["start"], 375 * 60)


class TheLivePrices(unittest.TestCase):
    def setUp(self):
        # The page's own stream has its tests in test_chart_stream.py.
        none = mock.Mock(return_value={})
        self.stream = mock.Mock(prices=none, closes=mock.Mock(return_value={}), stock_prices=mock.Mock(return_value={}))
        patched = mock.patch.object(app_module, "_market_chart_stream", self.stream)
        patched.start()
        self.addCleanup(patched.stop)
        # And the US indices theirs, in test_us_indices.py.
        american = mock.patch.object(app_module, "_us_quotes", mock.Mock(read=none, busy=False))
        american.start()
        self.addCleanup(american.stop)
        self.closes = mock.Mock(read=mock.Mock(return_value={}), busy=False)
        closes = mock.patch.object(app_module, "_market_chart_closes", self.closes)
        closes.start()
        self.addCleanup(closes.stop)

    def test_the_pages_own_stream_wins_and_the_books_is_only_read(self):
        class Feed:
            """Only reading exists: subscribing or starting is an error."""

            is_running = True

            def get_all_ltp(self):
                now = datetime.now(app_module.IST).replace(tzinfo=None)
                return {13: {"ltp": 25100.0, "time": now}, 25: {"ltp": 62000.0, "time": now}}

        self.stream.prices.return_value = {"NIFTY": 25101.0, "SENSEX": 82000.0}
        self.stream.closes.return_value = {"SENSEX": 81900.0}
        with mock.patch.object(app_module, "_market_feed", Feed()):
            got = asyncio.run(app_module.market_chart_prices(None))
        self.assertEqual(got["prices"], {"NIFTY": 25101.0, "BANKNIFTY": 62000.0, "SENSEX": 82000.0})
        self.assertEqual((got["closes"], got["fast"]), ({"SENSEX": 81900.0}, True))
        self.stream.want.assert_called_once_with()

    def test_only_fresh_ticks_already_streamed(self):
        now = datetime.now(app_module.IST).replace(tzinfo=None)

        class Feed:
            is_running = True

            def get_all_ltp(self):
                return {13: {"ltp": 25100.5, "time": now}, 25: {"ltp": 62000.0, "time": now - timedelta(seconds=60)}}

        with mock.patch.object(app_module, "_market_feed", Feed()):
            got = asyncio.run(app_module.market_chart_prices(None))
        self.assertEqual(got["prices"], {"NIFTY": 25100.5})

    def test_the_nifty_50_ride_on_the_same_stream_and_are_kept_for_after_the_close(self):
        self.stream.stock_prices.return_value = {"RELIANCE": 1500.0}
        self.stream.closes.return_value = {"RELIANCE": 1490.0}
        self.closes.read.return_value = {"TCS": {"price": 1.0}}
        self.closes.busy = True
        with mock.patch.object(app_module, "_market_feed", None):
            got = asyncio.run(app_module.market_chart_prices(None))
        self.assertEqual((got["prices"], got["fast"]), ({"RELIANCE": 1500.0}, False))
        self.assertEqual((got["shut"], got["more"]), ({"TCS": {"price": 1.0}}, True))
        today = datetime.now(app_module.IST).date()
        self.closes.keep.assert_called_once_with(today, {"RELIANCE": 1500.0}, {"RELIANCE": 1490.0})

    def test_the_page_and_the_server_have_the_same_fifty(self):
        script = (ROOT / "static" / "market-charts.js").read_text("utf-8")
        listed = script.split("var NIFTY50 = (")[1].split(").split")[0]
        page = "".join(listed.split("'")[1::2]).split()
        self.assertEqual(page, list(mc.NIFTY_50))
        self.assertEqual((len(set(page)), "BSE" in page, "WIPRO" in page), (50, True, False))

    def test_the_last_finished_session(self):
        for now, want in (
            ("2026-12-31 11:00", None),
            ("2026-12-31 15:36", "2026-12-31"),
            ("2026-12-31 08:00", "2026-12-30"),
            ("2027-01-02 12:00", "2027-01-01"),
            ("2026-12-25 12:00", "2026-12-24"),  # Christmas
        ):
            moment = datetime.fromisoformat(now).replace(tzinfo=app_module.IST)

            class Clock(datetime):
                @classmethod
                def now(cls, tz=None):
                    return moment.astimezone(tz)

            with mock.patch.object(app_module, "datetime", Clock):
                got = app_module._market_chart_finished_day()
            self.assertEqual(got and got.isoformat(), want, now)

    def test_no_stream_no_price(self):
        with mock.patch.object(app_module, "_market_feed", None):
            self.assertEqual(asyncio.run(app_module.market_chart_prices(None))["prices"], {})

    def test_the_top_bars_ticker_is_read_never_asked_for(self):
        rows = {"status": "ok", "nifty": {"price": 25105.0}, "atmCE": {"price": 90.0}}
        asked = mock.AsyncMock(side_effect=AssertionError("asked the broker"))
        for age, want in ((10, {"nifty": {"price": 25105.0}}), (600, None)):
            held = {"data": rows, "timestamp": time.time() - age, "ttl": 30}
            with (
                mock.patch.object(app_module, "_market_feed", None),
                mock.patch.object(app_module, "_ticker_cache", held),
                mock.patch.object(app_module, "_request_broker_context", asked),
            ):
                got = asyncio.run(app_module.market_chart_prices(None))["ticker"]
            self.assertEqual(got and got["rows"], want)
        self.assertNotIn("/api/ticker", (ROOT / "static" / "market-charts.js").read_text("utf-8"))


class ThePage(unittest.TestCase):
    def test_signed_out_gets_the_login_page(self):
        from fastapi.testclient import TestClient

        client = TestClient(app_module.app)
        with mock.patch.object(app_module, "_get_page_user", mock.AsyncMock(return_value=None)):
            page = client.get("/charts")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn("mc-chart", page.text)
        self.assertEqual(client.get("/api/market-charts/candles").status_code, 401)
        self.assertEqual(client.get("/api/market-charts/prices").status_code, 401)

    def test_the_menu_opens_it(self):
        self.assertIn(
            'id="nav-market-charts" class="nav-tab" href="/charts"', (ROOT / "strategy.html").read_text("utf-8")
        )


if __name__ == "__main__":
    unittest.main()
