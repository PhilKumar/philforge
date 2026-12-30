"""The strike scan waits its turn at Dhan, and paper asks more than once.

Phil, 2026-12-30: "fix the late and missed PE entries". The PE rule fired on
time on 22-Oct, 19-Nov, 27-Nov, 17-Dec and 24-Dec-2026 and the paper book still
missed the candle: the scan's price request skipped the one-a-second queue the
other quotes stand in, left in the same second as one of them, and was refused
(429). Its retry came 0.3s later, inside the same second, and paper then gave
the candle up altogether.
"""

import asyncio
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from broker import dhan as dhan_mod  # noqa: E402
from engine import paper_trading as paper_mod  # noqa: E402
from engine.paper_trading import PaperPriceUnavailable, PaperTradingEngine  # noqa: E402

STEP = 0.2  # the queue's second, shortened


class _Wire:
    """Dhan's one-request-a-second limit, on a test clock."""

    def __init__(self, answers=None):
        self.sent = []
        self.answers = list(answers or [])

    async def request(self, method, url, headers=None, json=None, timeout=None):
        self.sent.append(time.monotonic())
        status = self.answers.pop(0) if self.answers else 200
        body = {"data": {"NSE_FNO": {str(i): {"last_price": 250.0} for i in (json or {}).get("NSE_FNO", [])}}}
        return httpx.Response(
            status,
            json=body if status == 200 else {"data": {"805": "Too many requests"}},
            request=httpx.Request(method, url),
        )


def _client():
    client = dhan_mod.DhanClient("id", "token")
    client.base_url = "https://api.dhan.co"
    return client


class TheScanStandsInTheQueue(unittest.TestCase):
    def setUp(self):
        for patch in (
            mock.patch.object(dhan_mod, "_MF_FLOOR_INTERVAL", STEP),
            mock.patch.object(dhan_mod, "_mf_throttle_enabled", False),
            mock.patch.object(dhan_mod, "_mf_last_call", 0.0),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def _ask(self, wire):
        with mock.patch.object(dhan_mod, "_get_async_client", return_value=wire):
            return asyncio.run(_client().async_get_ltp([1, 2], "NSE_FNO"))

    def test_it_waits_out_a_quote_that_just_left(self):
        dhan_mod._throttle_marketfeed()
        left = time.monotonic()
        wire = _Wire()
        self._ask(wire)
        self.assertGreaterEqual(wire.sent[0] - left, STEP * 0.95)

    def test_a_refusal_is_asked_again_a_full_turn_later(self):
        wire = _Wire([429, 429])
        self.assertEqual(self._ask(wire)["NSE_FNO"]["1"]["last_price"], 250.0)
        self.assertEqual(len(wire.sent), 3)
        for before, after in zip(wire.sent, wire.sent[1:]):
            self.assertGreaterEqual(after - before, STEP * 0.95)

    def test_it_gives_up_after_four(self):
        wire = _Wire([429] * 9)
        with self.assertRaisesRegex(Exception, "Dhan API 429"):
            self._ask(wire)
        self.assertEqual(len(wire.sent), 4)

    def test_an_expired_token_is_still_replaced_and_asked_again(self):
        seen = []

        class Wire(_Wire):
            async def request(self, method, url, headers=None, json=None, timeout=None):
                seen.append(headers["access-token"])
                return await super().request(method, url, headers, json, timeout)

        client = _client()
        client._allow_token_refresh = True
        client.refresh_access_token = lambda: "fresh"
        with (
            mock.patch.object(dhan_mod, "_get_async_client", return_value=Wire()),
            mock.patch.object(dhan_mod, "_should_replace_token", side_effect=["invalid", ""]),
        ):
            data = asyncio.run(client.async_get_ltp([1], "NSE_FNO"))
        self.assertEqual(seen, ["token", "fresh"])
        self.assertIn("1", data["NSE_FNO"])

    def test_the_scan_goes_before_quotes_already_waiting(self):
        order = []
        dhan_mod._throttle_marketfeed()

        def quote():
            dhan_mod._throttle_marketfeed()
            order.append("quote")

        async def scan():
            await dhan_mod._throttle_marketfeed_async(dhan_mod.MF_LIVE)
            order.append("scan")

        threads = [threading.Thread(target=quote) for _ in range(3)]
        for t in threads:
            t.start()
        time.sleep(0.03)
        asyncio.run(scan())
        for t in threads:
            t.join(5)
        self.assertEqual(order[0], "scan", order)
        self.assertEqual(order.count("quote"), 3)
        self.assertEqual(set(dhan_mod._mf_waiting.values()), {0})

    def test_live_goes_before_paper_that_was_already_waiting(self):
        order = []

        async def scan(name, rank):
            await dhan_mod._throttle_marketfeed_async(rank)
            order.append(name)

        async def run():
            dhan_mod._take_marketfeed_slot()
            paper = [asyncio.create_task(scan("paper", dhan_mod.MF_PAPER)) for _ in range(2)]
            await asyncio.sleep(0.03)
            await asyncio.gather(scan("live", dhan_mod.MF_LIVE), *paper)

        asyncio.run(run())
        self.assertEqual(order, ["live", "paper", "paper"])

    def test_live_asks_dhan_and_paper_reads_the_same_answer(self):
        """09:20 as it happens: paper gets there first, live a moment later."""
        dhan_mod._api_cache.clear()
        self.addCleanup(dhan_mod._api_cache.clear)
        client, wire, ranks = _client(), _Wire(), []
        real = client.async_get_ltp

        async def watched(ids, exchange_segment="NSE_FNO", rank=dhan_mod.MF_LIVE):
            ranks.append(rank)
            return await real(ids, exchange_segment=exchange_segment, rank=rank)

        client.async_get_ltp = watched

        async def paper():
            await asyncio.sleep(0.3)  # its head start for live
            return await client.async_get_ltp_prices([1, 2], "NSE_FNO", paper=True)

        async def live():
            await asyncio.sleep(0.05)
            return await client.async_get_ltp_prices([1, 2], "NSE_FNO")

        async def run():
            return await asyncio.gather(paper(), live())

        with mock.patch.object(dhan_mod, "_get_async_client", return_value=wire):
            from_paper, from_live = asyncio.run(run())
        self.assertEqual(from_paper, from_live)
        self.assertEqual(ranks, [dhan_mod.MF_LIVE])
        self.assertEqual(len(wire.sent), 1)

    def test_waiting_never_holds_the_event_loop(self):
        async def run():
            dhan_mod._take_marketfeed_slot()
            ticks = 0

            async def beat():
                nonlocal ticks
                while True:
                    ticks += 1
                    await asyncio.sleep(0.01)

            task = asyncio.create_task(beat())
            await dhan_mod._throttle_marketfeed_async(dhan_mod.MF_LIVE)
            task.cancel()
            return ticks

        self.assertGreater(asyncio.run(run()), 5)


class PaperAsksTwice(unittest.TestCase):
    def _scan(self, answers, head_start=0.0):
        engine = PaperTradingEngine.__new__(PaperTradingEngine)
        engine.events = []
        engine.log_event = lambda kind, message, *a, **k: engine.events.append(message)
        engine._estimate_premium = mock.AsyncMock(return_value=1.0)
        engine.dhan = mock.Mock()
        engine.dhan.async_get_ltp_prices = mock.AsyncMock(side_effect=answers)
        from broker.dhan import ScripMaster

        with (
            mock.patch.object(ScripMaster, "lookup", side_effect=lambda sym, strike, exp, typ: str(strike)),
            mock.patch.object(paper_mod, "PAPER_SCAN_HEAD_START_SEC", head_start),
        ):
            return engine, asyncio.run(
                engine._find_premium_strike("NIFTY", "2026-12-29", "PE", 250.0, 25650.0, 50, mode="near")
            )

    def test_one_refusal_does_not_cost_the_candle(self):
        prices = {25650: 200.0, 25700: 248.0, 25750: 300.0}
        engine, (strike, premium) = self._scan([Exception("Dhan API 429"), prices])
        self.assertEqual((strike, premium), (25700, 248.0))
        self.assertEqual(engine.dhan.async_get_ltp_prices.await_count, 2)

    def test_it_stands_back_for_live_and_says_it_is_paper(self):
        began = time.monotonic()
        engine, _ = self._scan([{25700: 248.0}], head_start=0.2)
        self.assertGreaterEqual(time.monotonic() - began, 0.19)
        self.assertTrue(engine.dhan.async_get_ltp_prices.await_args.kwargs["paper"])
        self.assertLess(paper_mod.PAPER_SCAN_HEAD_START_SEC, 3.0)  # the shelf must still hold live's answer

    def test_with_no_price_at_all_it_still_refuses_to_guess(self):
        with self.assertRaises(PaperPriceUnavailable):
            self._scan([Exception("Dhan API 429"), Exception("Dhan API 429")])


if __name__ == "__main__":
    unittest.main()
