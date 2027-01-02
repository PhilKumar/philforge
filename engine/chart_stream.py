"""NIFTY, SENSEX and the NIFTY 50 stocks, tick by tick, for the Charts page only.

Phil, 2026-12-31, asked whether /charts could move like TradingView: "Yes
nifty and sensex". And on 2027-01-02: "Add nifty 50 stocks to watch list" --
they ride on this same one connection, which Dhan lets carry thousands.

A CONNECTION OF ITS OWN, NOT THE BOOKS'. engine/market_feed.py carries the
prices the live books trade on, and a book's index is only subscribed while
that feed is still stopped: a page that started it first would leave the next
book without its ticks. So nothing here touches that feed, its subscriptions,
its callbacks or its health clock.

What the two do share is Dhan's allowance for the client id: 5 connections at
once and 10 connection attempts a minute, and going over can block the id for
a while. So this makes one connection, only while a Charts page is asking and
the market is open; it tries at most twice a minute, less often after each
failure, and leaves Dhan alone for 15 minutes after a refusal.
"""

import asyncio
import json
import logging
import ssl
import struct
import time
from typing import Callable, Optional
from urllib.parse import urlencode

import websockets

_logger = logging.getLogger("philforge.chart_stream")
# At DEBUG the library writes the address it opens, and the token is in it.
_quiet = logging.getLogger("philforge.chart_stream.socket")
_quiet.setLevel(logging.WARNING)

URL = "wss://api-feed.dhan.co"
# Dhan's own ids on IDX_I, the ones the top bar's ticker asks for.
INDICES = {13: "NIFTY", 51: "SENSEX"}
# Dhan's code for each segment in a packet. An id alone does not name a thing:
# 13 is NIFTY among the indices and a share among the shares.
_IDX_I, _NSE_EQ = 0, 1

IDLE_SEC = 60.0  # no page has asked for this long: hang up
SILENT_SEC = 60.0  # connected, but no price for this long: start again
RETRY_SEC = 30.0  # never two attempts closer than this
RETRY_MAX_SEC = 300.0
REFUSED_SEC = 900.0

_TICKER, _PREV_CLOSE, _DISCONNECT = 2, 6, 50


class Refused(Exception):
    """Dhan said no, rather than the line dropping."""


class ChartStream:
    def __init__(
        self,
        credentials: Callable[[], tuple[str, str]],
        market_open: Callable[[], bool],
        stocks: Callable[[], dict[int, str]] = dict,
    ):
        """`stocks` is {Dhan's NSE share id: name}; looked up off the event loop."""
        self._credentials = credentials
        self._stocks = stocks
        self._names: dict[tuple[int, int], str] = {(_IDX_I, sid): name for sid, name in INDICES.items()}
        self._market_open = market_open
        self._ticks: dict[str, tuple[float, float]] = {}  # name -> (price, monotonic)
        self._closes: dict[str, float] = {}
        self._wanted = float("-inf")
        self._next_try = float("-inf")
        self._fails = 0
        self._task: Optional[asyncio.Task] = None

    # ── What the page's route uses ────────────────────────────
    def want(self) -> None:
        """A page is watching. Starts the stream if it should be running."""
        self._wanted = time.monotonic()
        if (self._task is None or self._task.done()) and self._needed():
            self._task = asyncio.get_running_loop().create_task(self._run())

    def prices(self, max_age_sec: float) -> dict[str, float]:
        """NIFTY and SENSEX."""
        return self._fresh(max_age_sec, True)

    def stock_prices(self, max_age_sec: float) -> dict[str, float]:
        return self._fresh(max_age_sec, False)

    def _fresh(self, max_age_sec: float, index: bool) -> dict[str, float]:
        now, indices = time.monotonic(), INDICES.values()
        return {
            name: price
            for name, (price, at) in self._ticks.items()
            if now - at <= max_age_sec and (name in indices) == index
        }

    def closes(self) -> dict[str, float]:
        """The previous day's close of each, which Dhan sends on subscribing."""
        return dict(self._closes)

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    # ── The connection ────────────────────────────────────────
    def _needed(self) -> bool:
        return time.monotonic() - self._wanted < IDLE_SEC and self._market_open()

    async def _run(self) -> None:
        while self._needed():
            wait = self._next_try - time.monotonic()
            if wait > 0:
                await asyncio.sleep(min(wait, 1.0))
                continue
            self._next_try = time.monotonic() + RETRY_SEC
            try:
                await self._session()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._fails += 1
                status = getattr(exc, "status_code", 0)
                refused = isinstance(exc, Refused) or 400 <= status < 500
                pause = REFUSED_SEC if refused else min(RETRY_SEC * 2 ** (self._fails - 1), RETRY_MAX_SEC)
                self._next_try = max(self._next_try, time.monotonic() + pause)
                # The kind of error only: its text can carry the address.
                _logger.warning("[CHART STREAM] %s %s; next try in %.0fs", type(exc).__name__, status or "", pause)
        # Yesterday's close must not outlive the day it was sent for.
        self._ticks.clear()
        self._closes.clear()

    async def _session(self) -> None:
        client_id, token = self._credentials()
        if not client_id or not token:
            raise Refused("no Dhan login")
        query = urlencode({"version": 2, "token": token, "clientId": client_id, "authType": 2})
        try:
            shares = await asyncio.to_thread(self._stocks)
        except Exception as exc:  # NIFTY and SENSEX do not wait for the shares
            _logger.warning("[CHART STREAM] no share ids: %s", type(exc).__name__)
            shares = {}
        self._names = {(_IDX_I, sid): name for sid, name in INDICES.items()}
        self._names.update({(_NSE_EQ, int(sid)): name for sid, name in shares.items()})
        secure = await asyncio.to_thread(ssl.create_default_context) if URL.startswith("wss") else None
        async with websockets.connect(
            f"{URL}?{query}", ssl=secure, open_timeout=10, close_timeout=3, logger=_quiet
        ) as ws:
            rows = [
                {"ExchangeSegment": "IDX_I" if segment == _IDX_I else "NSE_EQ", "SecurityId": str(sid)}
                for segment, sid in self._names
            ][:100]  # the most Dhan takes in one message
            await ws.send(json.dumps({"RequestCode": 15, "InstrumentCount": len(rows), "InstrumentList": rows}))
            heard = time.monotonic()
            while self._needed():
                try:
                    packet = await asyncio.wait_for(ws.recv(), timeout=5.0)
                except asyncio.TimeoutError:
                    packet = b""
                if self._take(packet):
                    heard, self._fails = time.monotonic(), 0
                elif time.monotonic() - heard > SILENT_SEC:
                    raise ConnectionError("no prices")

    def _take(self, packet) -> bool:
        """Read one packet; True when it carried a price. Layouts as in dhanhq's marketfeed.py."""
        if not isinstance(packet, bytes) or not packet:
            return False
        if packet[0] == _DISCONNECT:
            raise Refused("Dhan closed the stream")
        if packet[0] not in (_TICKER, _PREV_CLOSE) or len(packet) < 16:
            return False
        _code, _size, segment, sid, price, _extra = struct.unpack("<BHBIfI", packet[:16])
        name = self._names.get((segment, sid))
        if not name or not 0 < price < 10_000_000:
            return False
        if packet[0] == _PREV_CLOSE:
            self._closes[name] = round(price, 2)
            return False
        self._ticks[name] = (round(price, 2), time.monotonic())
        return True
