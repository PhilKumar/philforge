"""The US indices on the Charts page: S&P 500, Nasdaq 100 and Dow Jones.

Phil, 2027-01-02: "can we have US indexes added to the watchlist?" and, when the
first source (Yahoo) would not serve this server, "Any other Indian brokers?
Like groww or upstox?". Upstox's API carries global indices, and this app
already holds a read-only Upstox token for the backtests and the Journal's
charts. Dhan's API has no US index. Only prices are read here, never an order,
and no book reads any of it.

NEW YORK'S CLOCK. A US session runs 20:00 to 02:30 IST (19:00 to 01:30 in the
American summer), over midnight, while the page's numbers (market_charts.py)
take a bar's day from its IST date. So the bars are handed over stamped with New
York's wall clock as if it were India's (`to_wall`): one session is one day, and
09:30 is its open all year round. `to_real` puts every time back before it is
sent to the page, which shows IST.
"""

from __future__ import annotations

import gzip
import json
import logging
import os
import re
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Callable
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

IST = ZoneInfo("Asia/Kolkata")
NEW_YORK = ZoneInfo("America/New_York")
# The page's name -> what Upstox may call it, best first, capitals and digits
# only: its instrument list names them "S&P", "US Tech 100" and "Dow Jones".
INDICES = {
    "S&P 500": ("GSPC", "SPX", "SP500", "SP", "US500"),
    "NASDAQ 100": ("NDX", "NASDAQ100", "USTECH100", "US100"),
    "DOW JONES": ("DJI", "DJIA", "DOWJONES", "US30"),
}
OPEN_HM, CLOSE_HM = (9, 30), (16, 0)
# The first hour. The 05:30-09:30 candle of Phil's script is before a US open.
OPENINGS = {"ib1": ((9, 30), (10, 30))}

_API = "https://api.upstox.com/v3"
_LIST = "https://assets.upstox.com/market-quote/instruments/exchange/global.json.gz"
# The page's candle -> the minutes asked for. An hour is built from quarters, so
# that it starts at 09:30 whatever clock Upstox lays its own hours on.
_MINUTES = {"1": 1, "5": 5, "15": 15, "60": 15}
_CHUNK_DAYS = 28  # Upstox serves a month of these at a time
_PAUSE_SEC = 60.0  # after "too many requests", nothing is asked for this long
_LIST_SEC, _PAST_SEC, _LOGIN_SEC = 86400.0, 300.0, 1800.0

_logger = logging.getLogger(__name__)
_paused_until = 0.0
_login_at = float("-inf")
_keys: dict[str, str] = {}
_keys_at = float("-inf")
_past: dict[tuple, tuple[float, list]] = {}


class Unavailable(RuntimeError):
    """Why there is no price, in words the page can show."""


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


def _token(renew: bool = False) -> str:
    """The app's own Upstox token. When it is missing or dead, the app's usual
    way to get one is tried, at most once in half an hour."""
    global _login_at
    held = os.getenv("UPSTOX_ACCESS_TOKEN", "").strip()
    if held and not renew:
        return held
    if time.monotonic() - _login_at >= _LOGIN_SEC:
        _login_at = time.monotonic()
        from upstox_token_manager import ensure_fresh_token

        fresh = ensure_fresh_token()
        if fresh and not (renew and fresh == held):
            return fresh
    raise Unavailable("Upstox needs a new login")


def _get(path: str, params: dict | None = None) -> Any:
    """Upstox's `data` for one address."""
    global _paused_until
    if time.monotonic() < _paused_until:
        raise Unavailable("Upstox asked us to wait a minute")
    token = _token()
    for last in (False, True):
        headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
        try:
            reply = requests.get(_API + path, params=params, headers=headers, timeout=8)
        except requests.RequestException as exc:
            raise Unavailable("Upstox did not answer") from exc
        if reply.status_code != 401 or last:
            break
        token = _token(renew=True)
    if reply.status_code == 401:
        raise Unavailable("Upstox needs a new login")
    if reply.status_code == 429:
        _paused_until = time.monotonic() + _PAUSE_SEC
        raise Unavailable("Upstox asked us to wait a minute")
    if reply.status_code != 200:
        raise Unavailable(f"Upstox answered with error {reply.status_code}")
    return reply.json().get("data") or {}


def pick_keys(rows: list[dict]) -> dict[str, str]:
    """{the page's name: Upstox's instrument key}, from Upstox's own list."""
    listed: dict[str, str] = {}
    for row in rows:
        key = str(row.get("instrument_key") or "")
        if not key.startswith("GLOBAL_INDEX|"):
            continue
        for word in (key.split("|", 1)[1], row.get("trading_symbol"), row.get("name"), row.get("short_name")):
            listed.setdefault(re.sub(r"[^A-Z0-9]", "", str(word or "").upper()), key)
    found = {name: next((listed[w] for w in words if w in listed), "") for name, words in INDICES.items()}
    return {name: key for name, key in found.items() if key}


def instrument_keys() -> dict[str, str]:
    global _keys, _keys_at
    if not _keys or time.monotonic() - _keys_at > _LIST_SEC:
        try:
            reply = requests.get(_LIST, timeout=8)
            reply.raise_for_status()
            body = gzip.decompress(reply.content) if reply.content[:2] == b"\x1f\x8b" else reply.content
            _keys = pick_keys(json.loads(body)) or _keys
            _keys_at = time.monotonic()
            missing = [name for name in INDICES if name not in _keys]
            if missing:
                _logger.warning("[CHARTS PAGE] not on Upstox's list: %s", ", ".join(missing))
        except Exception as exc:
            if not _keys:
                raise Unavailable("Upstox's list of indices did not load") from exc
    return _keys


def _key(name: str) -> str:
    key = instrument_keys().get(name)
    if not key:
        raise Unavailable(f"Upstox does not list {name}")
    return key


def bars_of(rows: list[list], candle_type: str) -> list[dict]:
    """Upstox's candles ([time, open, high, low, close, volume, ...], any order)
    as the page's bars, on New York's wall clock.

    Only the cash session is kept: some of these trade round the clock. A price
    stamped 16:00, the close, belongs to the bar before it.
    """
    step = 86400 if candle_type == "D" else int(candle_type) * 60
    made: dict[int, dict] = {}
    for row in sorted({str(row[0]): row for row in rows}.values(), key=lambda row: datetime.fromisoformat(str(row[0]))):
        if any(v is None or float(v) != float(v) or float(v) <= 0 for v in row[1:5]):
            continue
        stamp = datetime.fromisoformat(str(row[0]))
        if candle_type == "D":  # a date, not a moment
            slot = int(stamp.replace(hour=OPEN_HM[0], minute=OPEN_HM[1], second=0, tzinfo=IST).timestamp())
        else:
            wall = to_wall(int(stamp.timestamp()))
            midnight = datetime.fromtimestamp(wall, IST).replace(hour=0, minute=0, second=0, microsecond=0)
            opened, shut = (int(midnight.replace(hour=h, minute=m).timestamp()) for h, m in (OPEN_HM, CLOSE_HM))
            if midnight.weekday() >= 5 or not opened <= wall <= shut:
                continue
            slot = opened + (min(wall, shut - 1) - opened) // step * step
        o, high, low, c = (round(float(v), 2) for v in row[1:5])
        volume = int((row[5] if len(row) > 5 else 0) or 0)
        bar = made.get(slot)
        if bar is None:
            made[slot] = {"t": slot, "o": o, "h": max(o, high, low, c), "l": min(o, high, low, c), "c": c, "v": volume}
        else:
            bar.update(h=max(bar["h"], high), l=min(bar["l"], low), c=c, v=bar["v"] + volume)
    return [made[slot] for slot in sorted(made)]


def _past_rows(key: str, unit: str, interval: int, days: int, today: date) -> list[list]:
    """Everything up to now that Upstox calls history, kept for five minutes."""
    at = (key, unit, interval, days, today)
    hit = _past.get(at)
    if hit and time.monotonic() - hit[0] < _PAST_SEC:
        return hit[1]
    rows, until, first = [], today, today - timedelta(days=days)
    while until >= first:
        since = first if unit == "days" else max(first, until - timedelta(days=_CHUNK_DAYS - 1))
        path = f"/historical-candle/{quote(key, safe='')}/{unit}/{interval}/{until}/{since}"
        try:
            part = _get(path).get("candles") or []
        except Unavailable:
            if not rows:
                raise
            break  # the newest month is here; the chart is only shorter
        rows += part
        until = since - timedelta(days=1)
    if len(_past) > 40:
        _past.clear()
    _past[at] = (time.monotonic(), rows)
    return rows


def candles(name: str, candle_type: str, days: int) -> list[dict]:
    key, today = _key(name), datetime.now(IST).date()
    if candle_type == "D":
        return bars_of(_past_rows(key, "days", 1, days, today), "D")
    minutes, rows, wrong = _MINUTES[candle_type], [], None
    path = f"/historical-candle/intraday/{quote(key, safe='')}/minutes/{minutes}"
    # History ends with the day before; the day's own bars are another address,
    # and its answer wins where the two overlap. Either one alone is a chart.
    for ask in (lambda: _past_rows(key, "minutes", minutes, days, today), lambda: _get(path).get("candles") or []):
        try:
            rows += ask()
        except Unavailable as exc:
            wrong = exc
    bars = bars_of(rows, candle_type)
    if wrong and not bars:
        raise wrong
    return bars


def last_quotes() -> dict[str, dict]:
    """{name: {price, change, pct}}, one request for all three."""
    keys = instrument_keys()
    got = _get("/market-quote/ltp", {"instrument_key": ",".join(keys.values())})
    by_key = {str(row.get("instrument_token") or at.replace(":", "|", 1)): row for at, row in got.items()}
    out = {}
    for name, key in keys.items():
        row = by_key.get(key) or {}
        price, before = float(row.get("last_price") or 0), float(row.get("cp") or 0)
        if price <= 0:
            continue
        move = price - before if before > 0 else None
        out[name] = {
            "price": round(price, 2),
            "change": None if move is None else round(move, 2),
            "pct": None if move is None else round(move / before * 100, 2),
        }
    if not out:
        raise Unavailable("Upstox sent no US prices")
    return out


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
    outside it, and ever more slowly while Upstox refuses.
    """

    OPEN_SEC, SHUT_SEC, KEEP_SEC = 20.0, 300.0, 1200.0

    def __init__(self, fetch: Callable[[], dict] = last_quotes, start: Callable[[Callable], None] | None = None):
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
        got: dict[str, dict] = {}
        try:
            got = self._fetch()
        except Exception as exc:
            _logger.warning("[CHARTS PAGE] US index prices: %s", str(exc)[:200])
        with self._lock:
            now = time.monotonic()
            self._rows.update({name: (now, row) for name, row in got.items()})
            self._failures = 0 if got else self._failures + 1
            if got:
                wait = self.OPEN_SEC if in_hours(datetime.now(IST)) else self.SHUT_SEC
            else:
                wait = min(60.0 * 2 ** (self._failures - 1), 900.0)
            self._next, self._busy = now + wait, False
