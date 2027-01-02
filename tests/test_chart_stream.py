"""The Charts page's own NIFTY and SENSEX stream, against a stand-in for Dhan's
server. What matters most is what it must NOT do: touch the books' feed, or
spend the connection attempts the books may need to get back on."""

import asyncio
import json
import struct
import sys
import unittest
from pathlib import Path
from unittest import mock

import websockets

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine import chart_stream as cs  # noqa: E402


def _packet(code, sid, price, segment=0):
    return struct.pack("<BHBIfI", code, 16, segment, sid, price, 0)


class _Dhan:
    """Counts connections and sends what it is told to."""

    def __init__(self, *packets, drop=False):
        self.packets, self.drop, self.asked, self.live, self.total = packets, drop, [], 0, 0

    async def __call__(self, ws):
        self.live += 1
        self.total += 1
        try:
            self.asked.append(json.loads(await ws.recv()))
            for packet in self.packets:
                await ws.send(packet)
            if not self.drop:
                await ws.wait_closed()
        finally:
            self.live -= 1


async def _until(check, seconds=5.0):
    for _ in range(int(seconds / 0.02)):
        if check():
            return True
        await asyncio.sleep(0.02)
    return False


class TheStream(unittest.TestCase):
    def _run(self, dhan, scenario, *, is_open=lambda: True, login=("id", "token"), stocks=dict, **settings):
        async def go():
            async with websockets.serve(dhan, "127.0.0.1", 0) as server:
                port = server.sockets[0].getsockname()[1]
                with mock.patch.multiple(cs, URL=f"ws://127.0.0.1:{port}", **settings):
                    stream = cs.ChartStream(lambda: login, is_open, stocks)
                    try:
                        await scenario(stream)
                    finally:
                        await stream.stop()

        asyncio.run(go())

    def test_nifty_and_sensex_and_yesterdays_close(self):
        dhan = _Dhan(_packet(6, 13, 25000.0), _packet(2, 13, 25100.55), _packet(2, 51, 82000.1), _packet(2, 25, 5.0))

        async def scenario(stream):
            for _ in range(20):  # many pages, one connection
                stream.want()
            self.assertTrue(await _until(lambda: len(stream.prices(5)) == 2))
            self.assertEqual(stream.prices(5), {"NIFTY": 25100.55, "SENSEX": 82000.1})
            self.assertEqual(stream.closes(), {"NIFTY": 25000.0})
            self.assertEqual(stream.prices(-1), {})  # an old tick is no price

        self._run(dhan, scenario)
        self.assertEqual(dhan.total, 1)
        self.assertEqual(dhan.asked[0]["RequestCode"], 15)
        self.assertEqual({r["SecurityId"] for r in dhan.asked[0]["InstrumentList"]}, {"13", "51"})

    def test_the_nifty_50_shares_on_the_same_connection(self):
        # A share can have an index's own number: 13 here is both.
        dhan = _Dhan(
            _packet(2, 13, 25100.0), _packet(6, 13, 5000.0, 1), _packet(2, 13, 5050.5, 1), _packet(2, 99, 7.0, 1)
        )

        async def scenario(stream):
            stream.want()
            self.assertTrue(await _until(lambda: stream.stock_prices(5)))
            self.assertEqual(stream.prices(5), {"NIFTY": 25100.0})
            self.assertEqual(stream.stock_prices(5), {"ABB": 5050.5})
            self.assertEqual(stream.closes(), {"ABB": 5000.0})

        self._run(dhan, scenario, stocks=lambda: {13: "ABB", 2885: "RELIANCE"})
        self.assertEqual(dhan.total, 1)
        asked = [(r["ExchangeSegment"], r["SecurityId"]) for r in dhan.asked[0]["InstrumentList"]]
        self.assertEqual(asked, [("IDX_I", "13"), ("IDX_I", "51"), ("NSE_EQ", "13"), ("NSE_EQ", "2885")])

    def test_no_share_ids_never_stops_nifty(self):
        async def scenario(stream):
            stream.want()
            self.assertTrue(await _until(lambda: stream.prices(5)))

        self._run(_Dhan(_packet(2, 13, 25100.0)), scenario, stocks=mock.Mock(side_effect=RuntimeError("no file")))

    def test_it_hangs_up_when_no_page_is_watching(self):
        dhan = _Dhan(*[_packet(2, 13, 25100.0)] * 3)

        async def scenario(stream):
            stream.want()
            self.assertTrue(await _until(lambda: dhan.live == 1))
            stream._wanted -= 1000
            self.assertTrue(await _until(lambda: dhan.live == 0, 8))
            self.assertEqual(stream.prices(60), {})

        self._run(dhan, scenario)

    def test_a_shut_market_opens_nothing(self):
        dhan = _Dhan()

        async def scenario(stream):
            stream.want()
            await asyncio.sleep(0.2)

        self._run(dhan, scenario, is_open=lambda: False)
        self.assertEqual(dhan.total, 0)

    def test_a_dropped_line_is_not_hammered(self):
        dhan = _Dhan(_packet(2, 13, 25100.0), drop=True)

        async def scenario(stream):
            for _ in range(15):
                stream.want()
                await asyncio.sleep(0.1)
            self.assertEqual(dhan.total, 1)  # the next try is 30 seconds away
            stream._next_try = 0
            self.assertTrue(await _until(lambda: dhan.total == 2))

        self._run(dhan, scenario)

    def test_going_idle_and_back_does_not_skip_the_wait(self):
        dhan = _Dhan(_packet(2, 13, 25100.0), drop=True)

        async def scenario(stream):
            stream.want()
            self.assertTrue(await _until(lambda: stream._fails == 1))
            stream._wanted -= 1000
            self.assertTrue(await _until(lambda: stream._task.done()))
            stream.want()
            await asyncio.sleep(0.3)
            self.assertEqual(dhan.total, 1)

        self._run(dhan, scenario)

    def test_a_refusal_is_left_alone_for_long(self):
        for dhan, login in (
            (_Dhan(struct.pack("<BHBIH", 50, 10, 0, 0, 805)), ("id", "token")),
            (_Dhan(), ("", "")),
        ):

            async def scenario(stream):
                stream.want()
                self.assertTrue(await _until(lambda: stream._fails == 1))
                self.assertGreater(stream._next_try - cs.time.monotonic(), 800)

            self._run(dhan, scenario, login=login)

    def test_the_token_is_not_logged(self):
        async def scenario(stream):
            stream.want()
            self.assertTrue(await _until(lambda: stream._fails == 1))

        with self.assertLogs("philforge.chart_stream", "DEBUG") as logs:
            self._run(_Dhan(_packet(2, 13, 1.0), drop=True), scenario, login=("id", "sekrit"))
        self.assertNotIn("sekrit", "\n".join(logs.output))

    def test_it_never_reaches_for_the_books_feed(self):
        source = (ROOT / "engine" / "chart_stream.py").read_text("utf-8")
        self.assertNotRegex(source, r"(?m)^\s*(from|import) .*market_feed")


if __name__ == "__main__":
    unittest.main()
