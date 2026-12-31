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
        self.assertEqual(out.status_code, 502)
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

    def test_the_next_day_starts_where_the_axis_carries_on(self):
        (out,) = self._ask(_Client(_bars(start="2026-12-21")), {"symbol": "NIFTY"})
        nxt = out["next_session"]
        self.assertEqual(nxt["start"], nxt["future_t0"])
        self.assertEqual(nxt["end"] - nxt["start"], 375 * 60)


class TheLivePrices(unittest.TestCase):
    def setUp(self):
        # The page's own stream has its tests in test_chart_stream.py.
        self.stream = mock.Mock(prices=mock.Mock(return_value={}), closes=mock.Mock(return_value={}))
        patched = mock.patch.object(app_module, "_market_chart_stream", self.stream)
        patched.start()
        self.addCleanup(patched.stop)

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
