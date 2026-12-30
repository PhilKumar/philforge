"""Live picks the strike; paper takes exactly what live picked.

Phil, 2026-12-30: "whether it is paper or live, the price has to be selected
first by the live". Live and paper already shared one answer from Dhan, but
whoever asked first read it first, and when Dhan refused only live tried on.

The live book raises a flag when its entry signal fires, writes its strike and
premium here when it has chosen, and lowers the flag when the attempt is over.
A paper book with the same rule waits for that and takes the same strike at the
same premium. With no live book signalling, or one that ended without a price,
paper asks for itself.

Only a live book priced by DHAN counts: one on Zerodha reads Kite's prices, and
with its login lapsed it would only keep paper waiting for nothing.

Plain dictionaries and no I/O: live calls this on its order path. Every engine
runs on the one event loop, so there is nothing to lock.
"""

from __future__ import annotations

import asyncio
import time
from typing import Optional

# How long paper gives a live book to raise its flag. Live signals within about
# a second of paper; also live's head start in Dhan's queue when none is raised.
FLAG_GRACE_SEC = 2.0
# How long paper waits for a raised flag. Live tries twice, some four seconds
# apart, and each try can queue a few seconds at Dhan.
PICK_LIMIT_SEC = 20.0
# A flag or a pick older than this belongs to an earlier candle.
FRESH_SEC = 25.0
_POLL_SEC = 0.05

# (symbol, side, mode, target) -> {live book: its attempt}. One entry per RULE and
# per BOOK: with one slot per symbol and side, a second live PE book on another
# rule (or a second premium leg) wiped out the pick paper was waiting for.
_rounds: dict[tuple, dict] = {}


def _key(symbol, option_type, mode, target) -> tuple:
    return str(symbol or "").upper(), str(option_type or "").upper(), str(mode), round(float(target or 0), 2)


def _write(owner, key, state, pick=None) -> None:
    now = time.monotonic()
    books = {o: r for o, r in _rounds.get(key, {}).items() if now - r["at"] <= FRESH_SEC}
    books[owner] = {"state": state, "at": now, "pick": pick}
    _rounds[key] = books


def live_signalled(owner, symbol, option_type, *, mode, target) -> None:
    """A live entry signal fired: paper waits from here. Safe to call again."""
    _write(owner, _key(symbol, option_type, mode, target), "waiting")


def live_picked(owner, symbol, option_type, *, mode, target, expiry, strike, premium) -> None:
    pick = {"expiry": str(expiry), "strike": int(strike), "premium": float(premium)}
    _write(owner, _key(symbol, option_type, mode, target), "picked", pick)


def live_finished(owner, symbol, option_type, *, mode, target) -> None:
    """The live attempt is over. A strike already picked stays on the board."""
    current = _rounds.get(_key(symbol, option_type, mode, target), {}).get(owner)
    if current and current["state"] == "waiting":
        current["state"] = "none"


async def paper_waits_for_live(symbol, option_type, *, expiry, mode, target) -> Optional[tuple[int, float]]:
    """(strike, premium) live picked under this same rule, or None: paper asks."""
    key = _key(symbol, option_type, mode, target)
    began = time.monotonic()
    while True:
        now = time.monotonic()
        books = [r for r in _rounds.get(key, {}).values() if now - r["at"] <= FRESH_SEC]
        picks = [r for r in books if r["state"] == "picked" and r["pick"]["expiry"] == str(expiry)]
        picks = [r for r in picks if r["pick"]["premium"] > 0]
        if picks:
            newest = max(picks, key=lambda r: r["at"])["pick"]
            return newest["strike"], newest["premium"]
        waiting = any(r["state"] == "waiting" for r in books)
        if books and not waiting:
            return None  # every live book on this rule ended without a usable pick
        if now - began >= (PICK_LIMIT_SEC if waiting else FLAG_GRACE_SEC):
            return None
        await asyncio.sleep(_POLL_SEC)
