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

_rounds: dict[tuple[str, str], dict] = {}


def _key(symbol, option_type) -> tuple[str, str]:
    return str(symbol or "").upper(), str(option_type or "").upper()


def live_signalled(owner, symbol, option_type) -> None:
    """A live entry signal fired: paper waits from here. Safe to call again."""
    current = _rounds.get(_key(symbol, option_type))
    if current and current["owner"] == owner and current["state"] == "waiting":
        current["at"] = time.monotonic()
        return
    _rounds[_key(symbol, option_type)] = {"owner": owner, "state": "waiting", "at": time.monotonic(), "pick": None}


def live_picked(owner, symbol, option_type, *, expiry, mode, target, strike, premium) -> None:
    _rounds[_key(symbol, option_type)] = {
        "owner": owner,
        "state": "picked",
        "at": time.monotonic(),
        "pick": {
            "rule": (str(expiry), str(mode), round(float(target), 2)),
            "strike": int(strike),
            "premium": float(premium),
        },
    }


def live_finished(owner, symbol, option_type) -> None:
    """The live attempt is over. A strike already picked stays on the board."""
    current = _rounds.get(_key(symbol, option_type))
    if current and current["owner"] == owner and current["state"] == "waiting":
        current["state"] = "none"


def _fresh(symbol, option_type) -> Optional[dict]:
    current = _rounds.get(_key(symbol, option_type))
    if current is None or time.monotonic() - current["at"] > FRESH_SEC:
        return None
    return current


async def paper_waits_for_live(symbol, option_type, *, expiry, mode, target) -> Optional[tuple[int, float]]:
    """(strike, premium) live picked under this same rule, or None: paper asks."""
    began = time.monotonic()
    while True:
        current = _fresh(symbol, option_type)
        if current is not None and current["state"] == "picked":
            pick = current["pick"]
            if pick["premium"] > 0 and pick["rule"] == (str(expiry), str(mode), round(float(target), 2)):
                return pick["strike"], pick["premium"]
            return None  # live trades another rule: its strike is not this book's
        if current is not None and current["state"] == "none":
            return None
        waited = time.monotonic() - began
        if waited >= (PICK_LIMIT_SEC if current is not None else FLAG_GRACE_SEC):
            return None
        await asyncio.sleep(_POLL_SEC)
