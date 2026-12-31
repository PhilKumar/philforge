"""Low margin: two Telegram messages a day, every report on the site.

Phil, 2026-12-31: "annoying alerts if live has low margin to place trades…
just one or 2 is enough".
"""

import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402


def _report(candle):
    book = {"mode": "live", "name": "PE_Live", "broker": "Dhan", "at": "09:20:00", "status": "not bought"}
    return {
        "id": f"26000|PE|{candle}",
        "date": "2026-12-31",
        "time": "09:20:00",
        "side": "PE",
        "match": "missing",
        "match_text": "paper gave no signal",
        "books": [{**book, "reason": "Capital check blocked entry", "low_margin": True, "legs": []}],
        "refused": [],
        "update": False,
    }


class LowMarginAlerts(unittest.TestCase):
    def _publish(self, get, set_, candles):
        async def go():
            for candle in candles:
                await app._publish_signal_report(7, _report(candle))

        with (
            mock.patch.object(app._db_mod, "get_app_state", get),
            mock.patch.object(app._db_mod, "set_app_state", set_),
            mock.patch.object(app, "_broadcast_user_ws_json", mock.AsyncMock()),
            mock.patch.object(app.alerter, "alert") as alert,
            mock.patch.object(app, "_signal_report_lock", asyncio.Lock()),
        ):
            asyncio.run(go())
        return alert

    def test_two_messages_then_the_site_only(self):
        store = {}

        async def get(key):
            return store.get(key)

        async def set_(key, value):
            store[key] = value

        alert = self._publish(get, set_, range(5))
        self.assertEqual(alert.call_count, 2)
        self.assertNotIn("no more messages", alert.call_args_list[0].args[1])
        self.assertIn("no more messages about it today", alert.call_args_list[1].args[1])
        self.assertEqual(len(json.loads(store["signal_reports:7"])), 5)

    def test_a_broken_count_sends_rather_than_hides(self):
        broken = mock.AsyncMock(side_effect=RuntimeError("db"))
        self.assertEqual(self._publish(broken, mock.AsyncMock(), [1, 2, 3]).call_count, 3)


if __name__ == "__main__":
    unittest.main()
