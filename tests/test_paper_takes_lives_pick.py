"""Live picks the strike first; paper takes the same strike at the same price.

Phil, 2026-12-30: "Actually it is not about who asks first.. But Who gets
first... whether it is paper or live, the price has to be selected first by the
live", then "yes make it strict".
"""

import asyncio
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine import strike_board as board  # noqa: E402
from engine.live import LiveEngine  # noqa: E402
from engine.paper_trading import PaperTradingEngine  # noqa: E402

EXPIRY = "2026-12-29"
LEG = {"option_type": "PE", "strike_type": "premium_near", "strike_value": 250}


class _Dhan:
    """Prices for paper's own ask, so its answer differs from live's pick."""

    async def async_get_ltp_prices(self, ids, exchange_segment="NSE_FNO", ttl=3.0, paper=False):
        self.asked = getattr(self, "asked", 0) + 1
        return {25700: 251.0}


class StrictOrder(unittest.TestCase):
    def setUp(self):
        board._rounds.clear()
        self.addCleanup(board._rounds.clear)
        for patch in (
            mock.patch.object(board, "FLAG_GRACE_SEC", 0.25),
            mock.patch.object(board, "PICK_LIMIT_SEC", 1.0),
            mock.patch("broker.dhan.ScripMaster.lookup", side_effect=lambda sym, strike, exp, typ: str(strike)),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def _live(self, dhan=None, legs=None):
        engine = LiveEngine.__new__(LiveEngine)
        engine.dhan = dhan or _Dhan()
        engine.strategy = {"instrument": "26000", "legs": legs or [LEG]}
        engine.log_event = lambda *a, **k: None
        engine._save_state = lambda: None
        engine.in_trade = False
        engine._entry_retry_blocked = False
        engine._pending_order = {"attempts": 0}
        return engine

    def _pick(self, live, strike=25750, premium=246.9, leg=None):
        leg = leg or live.strategy["legs"][0]
        live._tell_paper(board.live_picked, leg, expiry=EXPIRY, strike=strike, premium=premium)

    def _paper(self):
        engine = PaperTradingEngine.__new__(PaperTradingEngine)
        engine.dhan = _Dhan()
        engine.logs = []
        engine.log_event = lambda kind, message, *a, **k: engine.logs.append(message)
        engine._estimate_premium = mock.AsyncMock(return_value=1.0)
        return engine

    async def _paper_picks(self, engine):
        return await engine._find_premium_strike("NIFTY", EXPIRY, "PE", 250.0, 25650.0, 50, mode="near")

    def _together(self, live_story):
        """Paper arrives first, live's story runs beside it."""
        paper = self._paper()

        async def run():
            began = time.monotonic()
            got, _ = await asyncio.gather(self._paper_picks(paper), live_story())
            return got, time.monotonic() - began

        got, took = asyncio.run(run())
        return got, getattr(paper.dhan, "asked", 0), took

    def test_paper_waits_and_takes_exactly_what_live_picked(self):
        live = self._live()

        async def story():
            await asyncio.sleep(0.1)
            live._tell_paper(board.live_signalled)
            await asyncio.sleep(0.4)  # longer than paper's grace: the flag holds it
            self._pick(live)

        got, asked, _ = self._together(story)
        self.assertEqual((got, asked), ((25750, 246.9), 0))

    def test_a_refused_first_try_still_leaves_live_first(self):
        live = self._live()
        tries = []

        async def enter(row, callback=None):
            tries.append(1)
            if len(tries) == 2:
                self._pick(live, premium=248.05)
                live.in_trade = True

        live._enter_trade = enter
        live._log_entry_latency = lambda po: None

        async def story():
            await live._flush_pending_order(None)  # Dhan refused: nothing picked
            await asyncio.sleep(0.4)
            await live._flush_pending_order(None)

        got, asked, _ = self._together(story)
        self.assertEqual((got, asked, len(tries)), ((25750, 248.05), 0, 2))

    def test_when_live_gives_up_paper_asks_at_once(self):
        live = self._live()
        live._enter_trade = mock.AsyncMock()

        async def story():
            await live._flush_pending_order(None)
            await live._flush_pending_order(None)  # the second failure ends it

        got, asked, took = self._together(story)
        self.assertEqual((got, asked), ((25700, 251.0), 1))
        self.assertLess(took, 0.5)

    def test_with_no_live_book_paper_only_waits_the_grace(self):
        got, asked, took = self._together(lambda: asyncio.sleep(0))
        self.assertEqual((got, asked), ((25700, 251.0), 1))
        self.assertLess(took, 0.6)

    def test_a_live_book_that_goes_silent_does_not_cost_paper_the_trade(self):
        live = self._live()

        async def story():
            live._tell_paper(board.live_signalled)

        got, asked, took = self._together(story)
        self.assertEqual((got, asked), ((25700, 251.0), 1))
        self.assertLess(took, 1.5)

    def test_another_rules_strike_is_not_taken(self):
        live = self._live(legs=[{**LEG, "strike_value": 300}])

        async def story():
            self._pick(live)

        self.assertEqual(self._together(story)[0], (25700, 251.0))

    def test_a_second_live_book_on_another_rule_does_not_wipe_the_pick(self):
        live, other = self._live(), self._live(legs=[{**LEG, "strike_value": 300}])

        async def story():
            live._tell_paper(board.live_signalled)
            other._tell_paper(board.live_signalled)
            self._pick(other, strike=25850, premium=299.0)
            await asyncio.sleep(0.4)
            self._pick(live)

        got, asked, _ = self._together(story)
        self.assertEqual((got, asked), ((25750, 246.9), 0))

    def test_one_live_book_giving_up_does_not_end_the_wait_for_another(self):
        live, other = self._live(), self._live()

        async def story():
            live._tell_paper(board.live_signalled)
            other._tell_paper(board.live_signalled)
            other._tell_paper(board.live_finished)
            await asyncio.sleep(0.4)
            self._pick(live)

        got, asked, _ = self._together(story)
        self.assertEqual((got, asked), ((25750, 246.9), 0))

    def test_two_pe_legs_each_keep_their_own_pick(self):
        far = {**LEG, "strike_value": 100}
        live = self._live(legs=[LEG, far])

        async def story():
            live._tell_paper(board.live_signalled)
            self._pick(live, leg=LEG)
            self._pick(live, strike=25300, premium=101.0, leg=far)

        got, asked, _ = self._together(story)
        self.assertEqual((got, asked), ((25750, 246.9), 0))

    def test_a_ce_book_does_not_hold_a_pe_paper_book(self):
        live = self._live(legs=[{**LEG, "option_type": "CE"}])

        async def story():
            live._tell_paper(board.live_signalled)

        self.assertLess(self._together(story)[2], 0.6)

    def test_yesterdays_or_an_earlier_candles_pick_is_ignored(self):
        live = self._live()
        self._pick(live)
        for books in board._rounds.values():
            books[id(live)]["at"] -= board.FRESH_SEC + 1
        self.assertEqual(self._together(lambda: asyncio.sleep(0))[0], (25700, 251.0))

    def test_a_zerodha_book_raises_no_flag(self):
        from broker.zerodha import ZerodhaClient

        live = self._live(dhan=ZerodhaClient.__new__(ZerodhaClient))
        live._tell_paper(board.live_signalled)
        self.assertEqual(board._rounds, {})

    def test_the_board_can_never_stop_a_live_order(self):
        live = self._live()

        def broken(*_):
            raise RuntimeError("board down")

        live._tell_paper(broken)
        live.strategy = None
        live._tell_paper(board.live_signalled)

    def test_the_real_live_entry_hands_its_pick_to_paper(self):
        """The real `_enter_trade`, stopped at the funds check, before any order."""
        live = self._live()
        live.session_date = live.current_time = None
        live.current_spot = 25650.0
        live.entry_conditions, live._condition_debug, live._prev_row = [], {}, None
        live.deploy_config = {}
        live._find_premium_strike = mock.AsyncMock(return_value=(25750, 246.9))
        live._can_enter_trade = mock.AsyncMock(return_value=False)

        async def story():
            with (
                mock.patch("engine.live.ScripMaster.resolve_expiry", return_value=EXPIRY),
                mock.patch("engine.live.ScripMaster.get_lot_size", return_value=65),
                mock.patch("engine.live.decision_why", return_value={}),
            ):
                await live._enter_trade(None)

        got, asked, _ = self._together(story)
        self.assertEqual((got, asked), ((25750, 246.9), 0))

    def test_the_live_entry_itself_writes_the_pick(self):
        source = (ROOT / "engine" / "live.py").read_text(encoding="utf-8")
        self.assertEqual(source.count("self._tell_paper(live_signalled)"), 3)  # both signal paths, and each firing
        entry = source[source.index("    async def _enter_trade(") :]
        self.assertLess(entry.index("await self._find_premium_strike("), entry.index("self._tell_paper(live_picked"))
        self.assertLess(entry.index("self._tell_paper(live_picked"), entry.index("leg_plans.append("))


if __name__ == "__main__":
    unittest.main()
