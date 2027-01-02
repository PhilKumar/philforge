"""The US indices on the Charts page: S&P 500, Nasdaq 100 and Dow Jones.

Phil, 2027-01-02: "can we have US indexes added to the watchlist?" Dhan's price
feed has no US segment, so these come from Yahoo Finance's public chart address,
which lists all three as real-time. Nothing here goes to a broker, and no book
reads any of it.

NEW YORK'S CLOCK. A US session runs 20:00 to 02:30 IST (19:00 to 01:30 in the
American summer), over midnight, while the page's numbers (market_charts.py)
take a bar's day from its IST date. So the bars are handed over stamped with New
York's wall clock as if it were India's (`to_wall`): one session is one day, and
09:30 is its open all year round. `to_real` puts every time back before it is
sent to the page, which shows IST.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Callable
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

IST = ZoneInfo("Asia/Kolkata")
NEW_YORK = ZoneInfo("America/New_York")
INDICES = {"S&P 500": "^GSPC", "NASDAQ 100": "^NDX", "DOW JONES": "^DJI"}
OPEN_HM, CLOSE_HM = (9, 30), (16, 0)
# The first hour. The 05:30-09:30 candle of Phil's script is before a US open.
OPENINGS = {"ib1": ((9, 30), (10, 30))}

_URL = "https://query1.finance.yahoo.com/v8/finance/chart/"
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
}
# The page's candle -> (Yahoo's name for it, the most days it serves of it).
_INTERVALS = {"1": ("1m", 6), "5": ("5m", 58), "15": ("15m", 58), "60": ("60m", 700), "D": ("1d", 3650)}
_PAUSE_SEC = 120.0  # after "too many requests", nothing is asked for this long

_logger = logging.getLogger(__name__)
_paused_until = 0.0


def to_wall(epoch: int) -> int:
    return int(datetime.fromtimestamp(int(epoch), NEW_YORK).replace(tzinfo=IST).timestamp())


def to_real(wall: int) -> int:
    return int(datetime.fromtimestamp(int(wall), IST).replace(tzinfo=NEW_YORK).timestamp())


_TIMES = ("t", "start", "end", "future_t0", "last_day")


def real_times(value: Any) -> Any:
    """A copy of the chart's payload with every New York stamp made a real one."""
    if isinstance(value, dict):
        return {
            k: to_real(v) if k in _TIMES and v is not None else v if k == "studies" else real_times(v)
            for k, v in value.items()
        }
    return [real_times(v) for v in value] if isinstance(value, list) else value


def session(now: datetime) -> dict:
    """The session as the page's clock reads it: New York's hours, and the
    seconds that turn a real time into that wall clock."""
    at = int(now.timestamp())
    return {"open": "%02d:%02d" % OPEN_HM, "close": "%02d:%02d" % CLOSE_HM, "exchange": "US", "shift": to_wall(at) - at}


def in_hours(now: datetime) -> bool:
    """Is it a US weekday's session? An American holiday is told by its missing bars."""
    at = now.astimezone(NEW_YORK)
    minute = at.hour * 60 + at.minute
    return at.weekday() < 5 and OPEN_HM[0] * 60 + OPEN_HM[1] <= minute < CLOSE_HM[0] * 60 + CLOSE_HM[1] + 5


def _ask(ticker: str, params: dict) -> dict:
    global _paused_until
    if time.monotonic() < _paused_until:
        raise RuntimeError("Yahoo asked for a pause")
    reply = requests.get(_URL + quote(ticker), params=params, headers=_HEADERS, timeout=8)
    if reply.status_code == 429:
        _paused_until = time.monotonic() + _PAUSE_SEC
    reply.raise_for_status()
    result = (reply.json().get("chart") or {}).get("result") or []
    if not result:
        raise RuntimeError("Yahoo sent no chart")
    return result[0]


def bars_of(result: dict, candle_type: str) -> list[dict]:
    """Yahoo's chart as the page's bars, on New York's wall clock.

    Yahoo adds the newest price as a bar of its own, stamped to the second, and
    the close as one at 16:00: both belong to the bar they fall in.
    """
    step = 86400 if candle_type == "D" else int(candle_type) * 60
    quotes = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    columns = [quotes.get(key) or [] for key in ("open", "high", "low", "close")]
    volumes = quotes.get("volume") or []
    made: dict[int, dict] = {}
    for i, stamp in enumerate(result.get("timestamp") or []):
        row = [column[i] if i < len(column) else None for column in columns]
        if any(v is None or v != v or v <= 0 for v in row):
            continue
        wall = to_wall(stamp)
        midnight = datetime.fromtimestamp(wall, IST).replace(hour=0, minute=0, second=0, microsecond=0)
        opened, shut = (int(midnight.replace(hour=h, minute=m).timestamp()) for h, m in (OPEN_HM, CLOSE_HM))
        if candle_type == "D":
            slot = opened
        elif opened <= wall < shut + 1800:
            slot = opened + (min(wall, shut - 1) - opened) // step * step
        else:
            continue
        o, high, low, c = (round(float(v), 2) for v in row)
        volume = int((volumes[i] if i < len(volumes) else 0) or 0)
        bar = made.get(slot)
        if bar is None:
            made[slot] = {"t": slot, "o": o, "h": max(o, high, low, c), "l": min(o, high, low, c), "c": c, "v": volume}
        else:
            bar.update(h=max(bar["h"], high), l=min(bar["l"], low), c=c)
            # A day sent twice carries its volume twice.
            bar["v"] = max(bar["v"], volume) if candle_type == "D" else bar["v"] + volume
    return [made[slot] for slot in sorted(made)]


def candles(ticker: str, candle_type: str, days: int) -> list[dict]:
    interval, most = _INTERVALS[candle_type]
    now = int(time.time())
    asked = {"interval": interval, "period1": now - min(days, most) * 86400, "period2": now + 60}
    return bars_of(_ask(ticker, {**asked, "includePrePost": "false"}), candle_type)


def last_quote(ticker: str) -> dict[str, float | None]:
    meta = _ask(ticker, {"interval": "1d", "range": "1d"}).get("meta") or {}
    price = float(meta.get("regularMarketPrice") or 0)
    before = float(meta.get("previousClose") or meta.get("chartPreviousClose") or 0)
    if price <= 0:
        raise RuntimeError("Yahoo sent no price")
    if before <= 0:
        return {"price": round(price, 2), "change": None, "pct": None}
    move = price - before
    return {"price": round(price, 2), "change": round(move, 2), "pct": round(move / before * 100, 2)}


def next_session(bars: list[dict], minutes: int, now: datetime, gap: int) -> dict | None:
    """Where the next session's levels go once the newest one is over, or None."""
    day = datetime.fromtimestamp(bars[-1]["t"], IST)
    if to_wall(int(now.timestamp())) < day.replace(hour=CLOSE_HM[0], minute=CLOSE_HM[1], second=0).timestamp():
        return None
    opens = day.replace(hour=OPEN_HM[0], minute=OPEN_HM[1], second=0) + timedelta(days=1)
    while opens.weekday() >= 5:
        opens += timedelta(days=1)
    width = max(6, ((CLOSE_HM[0] - OPEN_HM[0]) * 60 + CLOSE_HM[1] - OPEN_HM[1]) // minutes)
    return {"future_t0": int(opens.timestamp()), "future_bars": gap + width, "future_gap": gap}


class Quotes:
    """The watchlist's three prices, kept up only while a page asks for them.

    `read` never waits: it hands over what is held and, when that is old, has a
    thread ask again -- every 20 seconds in the US session, every 5 minutes
    outside it, and ever more slowly while Yahoo refuses.
    """

    OPEN_SEC, SHUT_SEC, KEEP_SEC = 20.0, 300.0, 1200.0

    def __init__(self, fetch: Callable[[str], dict] = last_quote, start: Callable[[Callable], None] | None = None):
        self._fetch = fetch
        self._start = start or (lambda work: threading.Thread(target=work, name="us-indices", daemon=True).start())
        self._lock = threading.Lock()
        self._rows: dict[str, tuple[float, dict]] = {}
        self._busy, self._next, self._failures = False, 0.0, 0

    def read(self) -> dict[str, dict]:
        now = time.monotonic()
        with self._lock:
            ask = not self._busy and now >= self._next
            self._busy = self._busy or ask
            rows = {name: row for name, (at, row) in self._rows.items() if now - at < self.KEEP_SEC}
        if ask:
            self._start(self._refresh)
        return rows

    def held(self, name: str) -> dict | None:
        at, row = self._rows.get(name, (0.0, None))
        return row if row and time.monotonic() - at < self.KEEP_SEC else None

    @property
    def busy(self) -> bool:
        return self._busy

    def _refresh(self) -> None:
        got, wrong = {}, None
        for name, ticker in INDICES.items():
            try:
                got[name] = (time.monotonic(), self._fetch(ticker))
            except Exception as exc:
                wrong = exc
        with self._lock:
            self._rows.update(got)
            self._failures = 0 if got else self._failures + 1
            wait = self.OPEN_SEC if in_hours(datetime.now(IST)) else self.SHUT_SEC
            if not got:
                wait = min(60.0 * 2 ** (self._failures - 1), 900.0)
            elif wrong:
                wait = max(wait, 60.0)
            self._next, self._busy = time.monotonic() + wait, False
        if wrong:
            _logger.warning("[CHARTS PAGE] US index prices: %s", str(wrong)[:200])
