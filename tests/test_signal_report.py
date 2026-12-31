"""After every entry signal: the time, live's strike and price, paper's strike and
price, whether they match, and any price request Dhan refused (Phil, 2026-12-30).

The real engines run here; only Dhan's replies and the order are made up.
"""

import asyncio
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import broker.dhan as dhan_mod  # noqa: E402
from engine import signal_report as report  # noqa: E402
from engine import strike_board as board  # noqa: E402
from engine.live import LiveEngine  # noqa: E402
from engine.paper_trading import PaperTradingEngine  # noqa: E402

EXPIRY = "2027-01-05"
LEG = {"option_type": "PE", "strike_type": "premium_near", "strike_value": 250, "transaction_type": "BUY", "lots": 2}
CANDLE = datetime(2026, 12, 31, 9, 15)
ROW = {"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0}


class _Reply:
    status_code = 200
    text = ""

    def __init__(self, prices):
        self._prices = prices

    def json(self):
        return {"data": {"NSE_FNO": {str(k): {"last_price": v} for k, v in self._prices.items()}}}


class SignalReport(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.refusals = 0  # how many requests Dhan refuses before it answers
        self.requests = 0
        board._rounds.clear()
        report._rounds.clear()
        dhan_mod._api_cache = type(dhan_mod._api_cache)()

        async def publish(user_id, item):
            self.sent.append((user_id, item))

        async def dhan_reply(*_args, **_kwargs):
            self.requests += 1
            if self.requests <= self.refusals:
                raise Exception("Dhan API 429: Too many requests")
            return _Reply({25700: 251.4, 25750: 246.9})

        async def no_queue(rank=0):
            await asyncio.sleep(0)

        old = (report._publish, report._running_books)
        self.addCleanup(report.configure, *old)
        report.configure(publish, lambda user_id: self.running)
        self.running = []
        for patch in (
            mock.patch.object(report, "GATHER_SEC", 0.3),
            mock.patch.object(report, "LIMIT_SEC", 4.0),
            mock.patch.object(report, "LATE_SEC", 0.0),
            mock.patch.object(report, "_POLL_SEC", 0.02),
            mock.patch.object(board, "FLAG_GRACE_SEC", 0.2),
            mock.patch.object(dhan_mod, "_async_request_with_retry", dhan_reply),
            mock.patch.object(dhan_mod, "_throttle_marketfeed_async", no_queue),
            mock.patch.object(dhan_mod.ScripMaster, "lookup", side_effect=lambda sym, strike, exp, typ: str(strike)),
            mock.patch.object(dhan_mod.ScripMaster, "resolve_expiry", return_value=EXPIRY),
            mock.patch.object(dhan_mod.ScripMaster, "get_lot_size", return_value=65),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def _engine(self, cls, name, leg=LEG):
        import pandas as pd

        client = dhan_mod.DhanClient()
        engine = cls(client, run_id=name)
        strategy = {"instrument": "26000", "legs": [dict(leg)], "run_name": name}
        engine.configure(strategy=strategy, entry_conditions=[], exit_conditions=[])
        engine._user_id = 7
        engine.session_date = CANDLE.date()
        engine.current_spot = 25650.0
        engine.current_time = CANDLE
        engine._save_state = lambda: None
        self.row = pd.Series(ROW)
        return engine

    def _live(self, name="PE_Live", **kw):
        engine = self._engine(LiveEngine, name, **kw)
        engine._can_enter_trade = mock.AsyncMock(return_value=True)
        engine.dhan.async_place_option_order = mock.AsyncMock(return_value={"orderId": "1"})
        engine._verify_order_execution = mock.AsyncMock(
            return_value={"passed": True, "status": "TRADED", "avg_price": 247.5, "filled_qty": 130}
        )
        return engine

    def _paper(self, name="PE_NoTarget", **kw):
        engine = self._engine(PaperTradingEngine, name, **kw)
        engine._can_enter_trade = lambda planned: True
        return engine

    async def _live_signal(self, engine, tries=1):
        engine._pending_order = {"signal_candle_time": CANDLE, "attempts": 0}
        report.signalled(engine, "live", CANDLE)
        engine._tell_paper(board.live_signalled)
        for _ in range(tries):
            await engine._flush_pending_order(self.row)

    async def _paper_signal(self, engine):
        engine._arm_pending_entry(CANDLE, self.row)
        engine._clear_pending_entry()
        report.entering(engine)
        await engine._enter_trade(self.row)
        report.tried(engine, last=True)

    def _run(self, *stories):
        async def go():
            await asyncio.gather(*stories)
            await asyncio.gather(*list(report._tasks))

        asyncio.run(go())
        self.assertEqual(len(self.sent), 1, self.sent)
        self.assertEqual(self.sent[0][0], 7)
        return self.sent[0][1]

    def _book(self, item, name):
        return next(b for b in item["books"] if b["name"] == name)

    def test_live_and_paper_agree(self):
        item = self._run(self._live_signal(self._live()), self._paper_signal(self._paper()))
        live, paper = self._book(item, "PE_Live"), self._book(item, "PE_NoTarget")
        self.assertEqual((live["status"], paper["status"]), ("bought", "bought"))
        self.assertEqual(
            (live["legs"][0]["strike"], live["legs"][0]["price"], live["legs"][0]["fill"]), (25700, 251.4, 247.5)
        )
        self.assertEqual((paper["legs"][0]["strike"], paper["legs"][0]["price"]), (25700, 251.4))
        self.assertEqual((item["match"], item["refused"]), ("match", []))
        title, body, level = report.message(item)
        self.assertEqual((title, level), ("PE Entry Signal", "info"))
        self.assertIn("Live PE_Live (Dhan): 25700 PE @ ₹251.40, bought @ ₹247.50", body)
        self.assertIn("Paper PE_NoTarget: 25700 PE @ ₹251.40, bought", body)
        self.assertIn("Match: YES", body)
        self.assertIn("Dhan refused: none", body)

    def test_a_refusal_that_a_retry_mended_is_still_reported(self):
        self.refusals = 2
        item = self._run(self._live_signal(self._live()), self._paper_signal(self._paper()))
        self.assertEqual(item["match"], "match")
        self.assertEqual([(r["mode"], r["why"]) for r in item["refused"]], [("live", "too many requests (429)")] * 2)
        _, body, level = report.message(item)
        self.assertIn("Dhan refused 2 price request(s)", body)
        self.assertEqual(level, "warn")

    def test_no_price_at_all_says_nobody_bought_and_why(self):
        self.refusals = 10**6
        item = self._run(self._live_signal(self._live(), tries=2), self._paper_signal(self._paper()))
        live, paper = self._book(item, "PE_Live"), self._book(item, "PE_NoTarget")
        self.assertEqual((live["status"], paper["status"]), ("not bought", "not bought"))
        self.assertIn("no live prices", live["reason"])
        self.assertIn("no live price", paper["reason"])
        self.assertEqual(item["match"], "missing")
        self.assertGreaterEqual(len(item["refused"]), 8)

    def test_a_different_strike_or_price_is_a_no(self):
        def pick(mode, name, strike, price):
            leg = {"strike": strike, "option_type": "PE", "expiry": EXPIRY, "price": price, "fill": 0.0, "rule": "r"}
            book = {"mode": mode, "name": name, "broker": "Dhan" if mode == "live" else "", "legs": {1: leg}}
            return {**book, "at": CANDLE, "status": "bought", "reason": ""}

        def verdict(strike, price):
            books = {1: pick("live", "L", 25700, 251.4), 2: pick("paper", "P", strike, price)}
            current = {"key": (7, "26000", "PE", "x"), "at": CANDLE, "books": books, "refused": [], "sent": 0}
            item = report.build(current)
            return item["match"], item["match_text"]

        self.assertEqual(verdict(25750, 246.9), ("differ", "different strike: live 25700, paper 25750"))
        self.assertEqual(verdict(25700, 252.0), ("differ", "same strike, paper's price is ₹0.60 higher"))
        self.assertEqual(verdict(25700, 251.4), ("match", "same strike, same price"))

    def test_a_book_that_did_not_signal_is_named(self):
        paper = self._paper()
        other = self._live("CE_Live", leg={**LEG, "option_type": "CE"})
        self.running = [("paper", paper), ("live", other)]
        item = self._run(self._live_signal(self._live()))
        self.assertEqual(self._book(item, "PE_NoTarget")["status"], "no signal")
        self.assertNotIn("CE_Live", [b["name"] for b in item["books"]])
        self.assertEqual((item["match"], item["match_text"]), ("missing", "paper gave no signal"))

    def test_paper_alone_is_reported_too(self):
        item = self._run(self._paper_signal(self._paper()))
        self.assertEqual((item["match"], item["match_text"]), ("missing", "live gave no signal"))

    def test_a_signal_live_let_go_without_trying_says_why(self):
        live = self._live()

        async def story():
            report.signalled(live, "live", CANDLE)
            live._pending_order = {}
            live.log_event("info", "Pending order cleared — daily loss limit hit")
            live._clear_pending_order()

        book = self._book(self._run(story()), "PE_Live")
        self.assertEqual(
            (book["status"], book["reason"]), ("not bought", "Pending order cleared — daily loss limit hit")
        )

    def test_a_refusal_outside_an_entry_is_not_counted(self):
        live = self._live()

        async def story():
            await self._live_signal(live)
            report.price_refused(Exception("Dhan API 429: a monitor's own request"))

        self.assertEqual(self._run(story())["refused"], [])

    def test_a_broken_report_never_reaches_the_order_path(self):
        live = self._live()

        async def story():
            with mock.patch.object(report, "_now", side_effect=RuntimeError("clock")):
                await self._live_signal(live)

        asyncio.run(story())
        self.assertTrue(live.in_trade)

    def test_an_update_replaces_its_first_version(self):
        first, other = {"id": "a", "n": 1}, {"id": "b"}
        self.assertEqual(report.keep([first, other], {"id": "a", "n": 2}), [{"id": "a", "n": 2}, other])
        self.assertEqual(len(report.keep([{"id": str(i)} for i in range(80)], first)), 60)

    # ── Low margin: one or two messages a day, not one per candle (Phil, 2026-12-31) ──

    def _short_live(self):
        """A live book whose funds do not cover the trade: the real capital check runs."""
        live = self._live()
        del live._can_enter_trade
        live._enforce_capital = True
        live.dhan.async_get_funds = mock.AsyncMock(return_value={"availabelBalance": 100.0})
        return live

    def test_low_margin_is_told_twice_a_day_then_only_on_the_site(self):
        live = self._short_live()
        item = self._run(self._live_signal(live, tries=2))
        book = self._book(item, "PE_Live")
        self.assertTrue(book["low_margin"])
        self.assertIn("Capital check blocked entry", book["reason"])
        live.dhan.async_place_option_order.assert_not_called()

        told, sent, notes = {}, [], []
        for _ in range(5):
            send, note, told = report.low_margin_gate(item, told)
            sent.append(send)
            notes.append(bool(note))
        self.assertEqual(sent, [True, True, False, False, False])
        self.assertEqual(notes, [False, True, False, False, False])
        self.assertTrue(report.low_margin_gate({**item, "date": "2099-01-01"}, told)[0])

    def test_a_broker_funds_refusal_counts_but_an_unproven_order_never_does(self):
        def refused(message):
            live = self._live()
            live.dhan.async_place_option_order = mock.AsyncMock(side_effect=Exception(message))
            self.sent.clear()
            return self._book(self._run(self._live_signal(live)), "PE_Live")

        self.assertTrue(refused("RMS: You have insufficient funds.")["low_margin"])
        self.assertFalse(refused("read timed out")["low_margin"])

    def test_other_reports_still_go_out_after_the_low_margin_limit(self):
        def book(broker, low, at="09:20:00"):
            return {"mode": "live", "name": broker, "broker": broker, "at": at, "low_margin": low}

        told = {"date": "d", "brokers": {"Dhan": 2}}

        def goes(*books):
            return report.low_margin_gate({"date": "d", "books": list(books)}, told)[0]

        self.assertFalse(goes(book("Dhan", True)))
        self.assertFalse(goes(book("Dhan", True), book("Zerodha", False, at="")))  # Zerodha gave no signal
        self.assertTrue(goes(book("Dhan", False)))
        self.assertTrue(goes(book("Dhan", True), book("Zerodha", False)))
        self.assertTrue(goes(book("Zerodha", True)))

    def test_names_cannot_break_the_telegram_message(self):
        live = self._live("PE <b>&")
        _, body, _ = report.message(self._run(self._live_signal(live)))
        self.assertIn("PE &lt;b&gt;&amp;", body)


if __name__ == "__main__":
    unittest.main()
