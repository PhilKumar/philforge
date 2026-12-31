"""The 250 ms status push is written by Python's own json, and a browser can always read it."""

import json
import unittest
from datetime import datetime

import app as app_module


def _strict(raw: bytes):
    def refuse(name):
        raise AssertionError(f"{name} is not JSON a browser can read")

    return json.loads(raw, parse_constant=refuse)


class WsStatusJson(unittest.TestCase):
    def test_plain_status_goes_out_unchanged(self):
        payload = {"type": "status", "legs": [{"symbol": "NIFTY ₹", "ltp": 101.25, "pnl": None}], "running": True}
        self.assertEqual(_strict(app_module._ws_serialize(payload)), payload)

    def test_nan_and_infinity_become_null(self):
        payload = {"a": float("nan"), "b": [1.5, float("inf")], "c": {"d": (float("-inf"), 2)}}
        self.assertEqual(
            _strict(app_module._ws_serialize(payload)), {"a": None, "b": [1.5, None], "c": {"d": [None, 2]}}
        )

    def test_dates_go_out_as_iso_text(self):
        at = datetime(2026, 12, 31, 9, 15)
        self.assertEqual(_strict(app_module._ws_serialize({"at": at})), {"at": "2026-12-31T09:15:00"})


if __name__ == "__main__":
    unittest.main()
