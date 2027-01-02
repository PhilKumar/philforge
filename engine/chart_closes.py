"""The NIFTY 50 stocks' last prices on the Charts watchlist while NSE is shut.

Phil, 2027-01-02: "Add nifty 50 stocks to watch list". In market hours their
prices are streamed (engine/chart_stream.py). When the market is shut nothing
streams, and a list of fifty blanks helps nobody: the day's last streamed
prices are kept, and a stock with none gets its last two daily closes.

Candles, never a quote, and the candle allowance is the books' too. So: only
while NSE is shut and a page is watching, one stock at a time with a pause
between, once for each finished session, and the first refusal ends the round.
"""

import logging
import threading
import time
from datetime import date
from typing import Callable, Optional

_logger = logging.getLogger("philforge.chart_closes")

PAUSE_SEC = 1.5  # between two stocks; Dhan allows five requests a second
RETRY_SEC = 600.0
IDLE_SEC = 60.0


def _row(price: float, before: float) -> dict:
    move = price - before
    return {"price": round(price, 2), "change": round(move, 2), "pct": round(move / before * 100, 2)}


class DayCloses:
    """`finished()` is the newest finished session's date while NSE is shut, None
    while it trades. `fetch(name)` is [(date, close)], oldest first, and empty
    for a name Dhan does not list."""

    def __init__(
        self,
        names: tuple[str, ...],
        fetch: Callable[[str], list[tuple[date, float]]],
        finished: Callable[[], Optional[date]],
        start: Optional[Callable[[Callable], None]] = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._names, self._fetch, self._finished, self._sleep = names, fetch, finished, sleep
        self._start = start or (lambda work: threading.Thread(target=work, name="chart-closes", daemon=True).start())
        self._lock = threading.Lock()
        self._rows: dict[str, tuple[date, dict]] = {}
        self._wanted, self._next, self._busy = 0.0, float("-inf"), False

    def keep(self, day: date, prices: dict[str, float], closes: dict[str, float]) -> None:
        """What the stream last said, for after the close."""
        for name, price in prices.items():
            if closes.get(name):
                self._rows[name] = (day, _row(price, closes[name]))

    def read(self) -> dict[str, dict]:
        """What is held for the last session; never waits. Empty while NSE trades."""
        day = self._finished()
        if day is None:
            return {}
        self._wanted = time.monotonic()
        rows = {name: row for name, (on, row) in list(self._rows.items()) if on == day}
        with self._lock:
            ask = not self._busy and len(rows) < len(self._names) and time.monotonic() >= self._next
            self._busy = self._busy or ask
        if ask:
            self._start(self._fill)
        return rows

    @property
    def busy(self) -> bool:
        return self._busy

    def _fill(self) -> None:
        wait, missing = RETRY_SEC, 0
        try:
            for name in self._names:
                day = self._finished()
                if day is None:
                    return
                if time.monotonic() - self._wanted > IDLE_SEC:
                    wait = 0.0  # the page went away: carry on when one is back
                    return
                if self._rows.get(name, (None,))[0] == day:
                    continue
                bars = self._fetch(name)
                if not bars:
                    continue
                # Dhan adds a day to its daily candles some time after the close:
                # until then yesterday's close is not passed off as the last one.
                if len(bars) < 2 or bars[-1][0] != day or bars[-2][1] <= 0:
                    missing += 1
                    if missing >= 3:
                        _logger.info("[CHART CLOSES] Dhan has no close of %s yet", day)
                        return
                else:
                    self._rows[name] = (day, _row(bars[-1][1], bars[-2][1]))
                self._sleep(PAUSE_SEC)
        except Exception as exc:
            _logger.warning("[CHART CLOSES] stopped: %s; next try in %.0fs", type(exc).__name__, wait)
        finally:
            with self._lock:
                self._next, self._busy = time.monotonic() + wait, False
