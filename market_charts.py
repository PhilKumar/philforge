"""The Charts page's numbers: candles in, what is drawn over them out.

Phil, 2026-12-31: "I need a page like a trading view app with only charts...
Atleast the main charts we use like this" -- a NIFTY 5-minute chart with each
day's CPR and pivots, yesterday's high and low, a 20-EMA and a Supertrend with
its Buy and Sell tags.

Pure functions, no broker and no network: app.py fetches the candles. The
Supertrend is the engine's own (engine/indicators.py) and the pivots are its
formulas, so the page cannot disagree with what the books read.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from engine.indicators import supertrend

IST = ZoneInfo("Asia/Kolkata")

# label -> (the candle Dhan is asked for, minutes a bar, calendar days asked for).
# Dhan serves no 3- or 30-minute candle: they are built from 1m and 15m bars.
TIMEFRAMES: dict[str, tuple[str, int, int]] = {
    "1m": ("1", 1, 6),
    "3m": ("1", 3, 6),
    "5m": ("5", 5, 20),
    "15m": ("15", 15, 60),
    "30m": ("15", 30, 60),
    "1h": ("60", 60, 85),
    "1d": ("D", 1440, 730),
}

# As many past days of levels as Phil's own indicator draws ("Number of Pivots Back").
PIVOT_DAYS = 15


def timeframe(value: str) -> tuple[str, str, int, int]:
    """(label, Dhan candle type, minutes, days back); 5m for anything unknown."""
    label = str(value or "").strip().lower()
    if label not in TIMEFRAMES:
        label = "5m"
    return (label, *TIMEFRAMES[label])


def day_of(epoch: int) -> str:
    return datetime.fromtimestamp(int(epoch), IST).date().isoformat()


def day_levels(bars: list[dict]) -> dict[str, float]:
    """The NEXT day's levels from one finished day's bars, as engine.indicators.cpr() has them."""
    high = max(float(b["h"]) for b in bars)
    low = min(float(b["l"]) for b in bars)
    close = float(bars[-1]["c"])
    p = (high + low + close) / 3.0
    bc = (high + low) / 2.0
    tc = 2.0 * p - bc
    out = {
        "P": p,
        "TC": max(bc, tc),
        "BC": min(bc, tc),
        "R1": 2 * p - low,
        "R2": p + (high - low),
        "R3": high + 2 * (p - low),
        "R4": 3 * p + (high - 3 * low),
        "R5": 4 * p + (high - 4 * low),
        "S1": 2 * p - high,
        "S2": p - (high - low),
        "S3": low - 2 * (high - p),
        "S4": 3 * p - (3 * high - low),
        "S5": 4 * p - (4 * high - low),
        "PDH": high,
        "PDL": low,
    }
    for side in ("R", "S"):
        ladder = [out["P"]] + [out[f"{side}{n}"] for n in range(1, 5)]
        for n in range(4):
            out[f"{side}{n}.5"] = (ladder[n] + ladder[n + 1]) / 2.0
    return {name: round(value, 2) for name, value in out.items()}


def sessions(candles: list[dict], close_hm: tuple[int, int], days: int = PIVOT_DAYS) -> list[dict]:
    """[{start, end, levels}], oldest first: each day's levels, from the day before it.

    The oldest day has no day before it, so it gets none. The newest day's run
    to its close from the first bar -- they are fixed at the open.
    """
    by_day: dict[str, list[dict]] = {}
    for bar in candles:
        by_day.setdefault(day_of(bar["t"]), []).append(bar)
    names = sorted(by_day)
    out = []
    for i in range(1, len(names)):
        bars = by_day[names[i]]
        end = int(bars[-1]["t"])
        if i == len(names) - 1:
            opened = datetime.fromtimestamp(int(bars[0]["t"]), IST)
            shut = opened.replace(hour=close_hm[0], minute=close_hm[1], second=0, microsecond=0)
            end = max(end, int(shut.timestamp()) - 60)
        out.append({"start": int(bars[0]["t"]), "end": end, "levels": day_levels(by_day[names[i - 1]])})
    return out[-days:]


def ema_points(candles: list[dict], length: int) -> list[dict]:
    """[{t, price}], from the bar that has `length` real bars behind it."""
    k = 2.0 / (length + 1.0)
    value = None
    out = []
    for i, bar in enumerate(candles):
        close = float(bar["c"])
        value = close if value is None else close * k + value * (1.0 - k)
        if i >= length - 1:
            out.append({"t": bar["t"], "price": round(value, 2)})
    return out


def supertrend_points(candles: list[dict], period: int, multiplier: float) -> dict[str, Any]:
    """{"points": [{t, v, d}], "flips": [{t, side, price}]} on the chart's own bars.

    A flip is where the trend turned: TradingView's Buy (up) and Sell (down)
    tags. The warm-up bars, where the ATR is not yet real, are left out.
    """
    if len(candles) <= period + 1:
        return {"points": [], "flips": []}
    frame = pd.DataFrame(
        {
            "high": [float(b["h"]) for b in candles],
            "low": [float(b["l"]) for b in candles],
            "close": [float(b["c"]) for b in candles],
        }
    )
    computed = supertrend(frame, period=period, multiplier=multiplier)
    values = [float(v) for v in computed["supertrend"]]
    dirs = [1 if int(d) > 0 else -1 for d in computed["supertrend_dir"]]
    points, flips = [], []
    for i in range(period, len(candles)):
        t = candles[i]["t"]
        points.append({"t": t, "v": round(values[i], 2), "d": dirs[i]})
        if i > period and dirs[i] != dirs[i - 1]:
            flips.append({"t": t, "side": "buy" if dirs[i] > 0 else "sell", "price": round(values[i], 2)})
    return {"points": points, "flips": flips}


def with_today(daily: list[dict], intraday: list[dict]) -> list[dict]:
    """Daily bars plus the day still trading, which Dhan's daily series has not got yet."""
    if not intraday:
        return daily
    today = day_of(intraday[-1]["t"])
    if daily and day_of(daily[-1]["t"]) >= today:
        return daily
    bars = [b for b in intraday if day_of(b["t"]) == today]
    return daily + [
        {
            "t": bars[0]["t"],
            "o": bars[0]["o"],
            "h": max(b["h"] for b in bars),
            "l": min(b["l"] for b in bars),
            "c": bars[-1]["c"],
        }
    ]


def last_and_change(candles: list[dict]) -> dict[str, float | None]:
    """The newest close and its move from the close of the day before."""
    last = float(candles[-1]["c"])
    today = day_of(candles[-1]["t"])
    prev = next((float(b["c"]) for b in reversed(candles) if day_of(b["t"]) != today), None)
    if not prev:
        return {"price": round(last, 2), "change": None, "pct": None}
    return {"price": round(last, 2), "change": round(last - prev, 2), "pct": round((last - prev) / prev * 100, 2)}
