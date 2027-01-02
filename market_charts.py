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

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from engine import indicators as ind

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
    # Built from daily candles too. Five years: its pivots are the year's.
    "1w": ("D", 10080, 1825),
}

# As many past days of levels as Phil's own indicator draws ("Number of Pivots Back").
PIVOT_DAYS = 15

# The watchlist's NIFTY 50 group (Phil, 2027-01-02). NSE changes the index in
# March and September: BSE took Wipro's place on 30-Sep-2026. The page's own
# copy is in static/market-charts.js; a test holds the two together.
NIFTY_50 = tuple(
    """ADANIENT ADANIPORTS APOLLOHOSP ASIANPAINT AXISBANK BAJAJ-AUTO BAJAJFINSV BAJFINANCE BEL BHARTIARTL
    BSE CIPLA COALINDIA DRREDDY EICHERMOT ETERNAL GRASIM HCLTECH HDFCBANK HDFCLIFE HINDALCO HINDUNILVR
    ICICIBANK INDIGO INFY ITC JIOFIN JSWSTEEL KOTAKBANK LT M&M MARUTI MAXHEALTH NESTLEIND NTPC ONGC
    POWERGRID RELIANCE SBILIFE SBIN SHRIRAMFIN SUNPHARMA TATACONSUM TATASTEEL TCS TECHM TITAN TMPV TRENT
    ULTRACEMCO""".split()
)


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


def pivot_span(minutes: int) -> str:
    """Which finished period the levels come from, as "Auto" in Phil's own
    TradingView script (My_Indicator/Indicator) has it: the day up to a
    15-minute chart, the week on an intraday chart above it, the month on a
    daily one and the year on a weekly one."""
    return "day" if minutes <= 15 else "week" if minutes < 1440 else "month" if minutes == 1440 else "year"


# The periods the page's settings offer, and the least minutes each one lasts.
SPANS = {"day": 1440, "week": 10080, "month": 40320, "quarter": 129600, "year": 525600}


def chosen_span(minutes: int, wanted: str) -> str:
    """The period picked in the settings; "auto", and one no longer than a bar
    of this chart, is what the timeframe itself calls for."""
    if wanted != "auto" and wanted not in SPANS:
        raise ValueError("Pivots come from auto, day, week, month, quarter or year.")
    return wanted if SPANS.get(wanted, 0) > minutes else pivot_span(minutes)


def period_of(epoch: int, span: str) -> str:
    """The day, week, month, quarter or year a bar belongs to; later periods sort after earlier ones."""
    day = datetime.fromtimestamp(int(epoch), IST).date()
    if span == "quarter":
        return f"{day.year}-Q{(day.month + 2) // 3}"
    if span == "week":
        day -= timedelta(days=day.weekday())
    return day.isoformat()[: {"month": 7, "year": 4}.get(span, 10)]


def _shut(epoch: int, close_hm: tuple[int, int]) -> int:
    """The last minute of that bar's own session."""
    at = datetime.fromtimestamp(int(epoch), IST).replace(hour=close_hm[0], minute=close_hm[1], second=0, microsecond=0)
    return int(at.timestamp()) - 60


def _by_period(candles: list[dict], span: str) -> list[list[dict]]:
    groups: dict[str, list[dict]] = {}
    for bar in candles:
        groups.setdefault(period_of(bar["t"], span), []).append(bar)
    return [groups[name] for name in sorted(groups)]


def sessions(
    candles: list[dict],
    close_hm: tuple[int, int],
    days: int = PIVOT_DAYS,
    span: str = "day",
    daily: list[dict] | None = None,
) -> list[dict]:
    """[{start, end, levels}], oldest first: each period's levels, from the period before it.

    The oldest day has no day before it, so it gets none. The newest day's run
    to its close from the first bar -- they are fixed at the open. The candles
    start in the middle of a week, a month or a year, whose high and low are then not
    the whole one's: nothing is worked out from that one either.

    `daily` is where the levels come from when the chart's own candles do not
    reach back far enough: last month's, on a 5-minute chart.
    """
    groups, source = _by_period(candles, span), _by_period(daily or candles, span)
    first = 1 if span == "day" else 2
    before = {period_of(source[i][0]["t"], span): source[i - 1] for i in range(first, len(source))}
    out = []
    for i, bars in enumerate(groups):
        finished = before.get(period_of(bars[0]["t"], span))
        if not finished:
            continue
        end = int(bars[-1]["t"])
        if i == len(groups) - 1 and (daily or span in ("day", "week")):
            end = max(end, _shut(end, close_hm))
        out.append({"start": int(bars[0]["t"]), "end": end, "levels": day_levels(finished)})
    return out[-days:]


def next_levels(candles: list[dict], next_open: int, span: str) -> dict[str, float] | None:
    """The levels of the session that opens at `next_open`: from the period just
    finished, or -- in the middle of a week -- the ones already on the chart."""
    groups = _by_period(candles, span)
    if period_of(next_open, span) != period_of(candles[-1]["t"], span):
        return day_levels(groups[-1])
    return day_levels(groups[-2]) if len(groups) > 2 else None


# Phil's script calls these the 1H and the 4H Initial Balance. The 4-hour one
# is the 05:30-09:30 candle, so on NSE it is the first fifteen minutes.
OPENINGS = {"ib1": ((9, 15), (10, 15)), "ib4": ((5, 30), (9, 30))}


def openings(
    candles: list[dict], minutes: int, close_hm: tuple[int, int], days: int = PIVOT_DAYS, windows: dict = OPENINGS
) -> list[dict]:
    """[{id, start, end, high, low}]: each day's opening high and low, once its window is over.

    None where the bars cannot measure it: a bar that runs over either end of
    the window (a 30-minute bar over 09:30) holds prices from outside it.
    """
    out: list[dict] = []
    if minutes >= 1440:
        return out
    for bars in _by_period(candles, "day")[-days:]:
        midnight = datetime.fromtimestamp(int(bars[0]["t"]), IST).replace(hour=0, minute=0, second=0, microsecond=0)
        for name, (start_hm, end_hm) in windows.items():
            begin, over = (int(midnight.replace(hour=h, minute=m).timestamp()) for h, m in (start_hm, end_hm))
            inside = [b for b in bars if b["t"] < over and b["t"] + minutes * 60 > begin]
            if not inside or inside[0]["t"] < begin or inside[-1]["t"] + minutes * 60 > over:
                continue
            if bars[-1]["t"] + minutes * 60 <= over:
                continue  # still forming, or nothing after it to draw over
            out.append(
                {
                    "id": name,
                    "start": int(inside[0]["t"]),
                    "end": max(int(bars[-1]["t"]), _shut(bars[-1]["t"], close_hm)),
                    "high": round(max(float(b["h"]) for b in inside), 2),
                    "low": round(min(float(b["l"]) for b in inside), 2),
                }
            )
    return out


EXTRA_CPR = (60, 240)


def extra_cpr(
    candles: list[dict], minutes: int, wanted: int, open_hm: tuple[int, int], close_hm: tuple[int, int]
) -> list[dict]:
    """[{start, end, levels}]: the CPR, R1-R4 and S1-S4 of each 1- or 4-hour
    candle, from the one before it. Phil's script calls these the Additional
    CPR Timeframes. Hours count from the session's open, as on TradingView."""
    if minutes >= wanted or wanted % minutes:
        return []
    groups: dict[int, list[dict]] = {}
    for bar in candles:
        at = datetime.fromtimestamp(int(bar["t"]), IST)
        opened = int(at.replace(hour=open_hm[0], minute=open_hm[1], second=0, microsecond=0).timestamp())
        if bar["t"] >= opened:
            groups.setdefault(opened + (int(bar["t"]) - opened) // (wanted * 60) * wanted * 60, []).append(bar)
    starts = sorted(groups)
    return [
        {
            "start": start,
            "end": min(start + wanted * 60 - 60, max(_shut(start, close_hm), int(groups[start][-1]["t"]))),
            "levels": {
                k: v
                for k, v in day_levels(groups[before]).items()
                if k in ("P", "TC", "BC") or (k[1:] in "1234" and len(k) == 2)
            },
        }
        for before, start in zip(starts, starts[1:])
    ][-PIVOT_DAYS:]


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
    computed = ind.supertrend(frame, period=period, multiplier=multiplier)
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
            "v": sum(b.get("v") or 0 for b in bars),
        }
    ]


def weekly(daily: list[dict]) -> list[dict]:
    """One bar a week, Monday to Friday, from daily ones; stamped with its first trading day."""
    return [
        {
            "t": days[0]["t"],
            "o": days[0]["o"],
            "h": max(b["h"] for b in days),
            "l": min(b["l"] for b in days),
            "c": days[-1]["c"],
            "v": sum(b.get("v") or 0 for b in days),
        }
        for days in _by_period(daily, "week")
    ]


def last_and_change(candles: list[dict]) -> dict[str, float | None]:
    """The newest close and its move from the close of the day before."""
    last = float(candles[-1]["c"])
    today = day_of(candles[-1]["t"])
    prev = next((float(b["c"]) for b in reversed(candles) if day_of(b["t"]) != today), None)
    if not prev:
        return {"price": round(last, 2), "change": None, "pct": None}
    return {"price": round(last, 2), "change": round(last - prev, 2), "pct": round((last - prev) / prev * 100, 2)}


# ── The studies ─────────────────────────────────────────────────────────────
# Phil, 2026-12-31: "Add indicators to chart like TV ... Mainly which we use as
# in other charts". These are the strategy builder's own indicators, by the ids
# it writes (RSI_14, MACD_12_26_9), and each number comes from the function a
# book reads it from.
#
# name -> what may follow it: (lowest, highest) for each part.
STUDIES: dict[str, tuple[tuple[float, float], ...]] = {
    "EMA": ((2, 200),),
    "SMA": ((2, 200),),
    "BB": ((2, 200), (0.5, 5)),
    "VWAP": (),
    "ORB": ((1, 120),),
    "RSI": ((2, 100),),
    "MACD": ((2, 100), (3, 200), (2, 100)),
    "StochRSI": ((2, 100),),
    "ADX": ((2, 100),),
    "ATR": ((2, 100),),
}
MAX_STUDIES = 16


def parse_studies(text: str) -> list[tuple[str, str, list[float]]]:
    """[(id, name, numbers)] from "RSI_14,MACD_12_26_9"; ValueError for anything else."""
    out = []
    for ident in dict.fromkeys(part.strip() for part in str(text or "").split(",")):
        if not ident:
            continue
        name, *rest = ident.split("_")
        limits = STUDIES.get(name)
        if limits is None or len(rest) != len(limits):
            raise ValueError(f"No indicator called {ident[:40]}.")
        numbers = [float(part) for part in rest]
        whole = numbers[:1] if name == "BB" else numbers
        if any(not low <= n <= high for n, (low, high) in zip(numbers, limits)) or any(n % 1 for n in whole):
            raise ValueError(f"{ident[:40]} is out of range.")
        if name == "MACD" and numbers[0] >= numbers[1]:
            raise ValueError("MACD's fast length must be below its slow one.")
        out.append((ident, name, numbers))
    if len(out) > MAX_STUDIES:
        raise ValueError(f"At most {MAX_STUDIES} indicators at once.")
    return out


def study_values(
    candles: list[dict], wanted: list[tuple[str, str, list[float]]], minutes: int, open_hm: tuple[int, int] = (9, 15)
) -> dict[str, dict[str, list[float | None]]]:
    """{id: {line: [a value or None for each candle]}}.

    None where there is nothing honest to draw: a warm-up bar, a VWAP with no
    volume behind it (an index has none), an opening range the bars cannot
    measure (15 minutes on a 1-hour chart).
    """
    if not wanted or not candles:
        return {}
    stamps = [datetime.fromtimestamp(int(b["t"]), IST).replace(tzinfo=None) for b in candles]
    columns = {"open": "o", "high": "h", "low": "l", "close": "c"}
    frame = pd.DataFrame(
        {name: [float(b[key]) for b in candles] for name, key in columns.items()}, index=pd.DatetimeIndex(stamps)
    )
    frame["volume"] = [float(b.get("v") or 0) for b in candles]
    close, out = frame["close"], {}
    for ident, name, numbers in wanted:
        n = int(numbers[0]) if numbers else 0
        lines: dict[str, tuple[Any, int]] = {}  # line -> (its series, warm-up bars to hide)
        if name == "EMA":
            lines = {"line": (ind.ema(close, n), n - 1)}
        elif name == "SMA":
            lines = {"line": (ind.sma(close, n), 0)}
        elif name == "BB":
            bands = ind.bollinger_bands(close, n, numbers[1])
            lines = {key: (bands[f"bb_{key}"], n - 1) for key in ("upper", "middle", "lower")}
        elif name == "VWAP":
            if minutes < 1440 and frame["volume"].any():
                lines = {"line": (ind.vwap(frame), 0)}
        elif name == "ORB":
            if minutes < 1440 and n % minutes == 0:
                opening = ind.orb(frame, window_minutes=n, market_open_str="%02d:%02d" % open_hm)
                lines = {"high": (opening["ORB_High"], 0), "low": (opening["ORB_Low"], 0)}
        elif name == "RSI":
            lines = {"line": (ind.rsi(close, n), n)}
        elif name == "MACD":
            fast, slow, signal = (int(x) for x in numbers)
            got = ind.macd(close, fast, slow, signal)
            ready = slow + signal - 2
            lines = {
                "line": (got["macd_line"], slow - 1),
                "signal": (got["macd_signal"], ready),
                "histogram": (got["macd_histogram"], ready),
            }
        elif name == "StochRSI":
            got = ind.stochastic_rsi(close, n)
            lines = {"k": (got["stoch_rsi_k"], 2 * n), "d": (got["stoch_rsi_d"], 2 * n)}
        elif name == "ADX":
            got = ind.adx(frame, n)
            lines = {
                "adx": (got["ADX"], 2 * n),
                "plus": (got["ADX_plus_di"], n),
                "minus": (got["ADX_minus_di"], n),
            }
        elif name == "ATR":
            lines = {"line": (ind.atr(frame, n), n)}
        out[ident] = {
            key: [None if i < skip or v != v else round(v, 4) for i, v in enumerate(series.astype(float).tolist())]
            for key, (series, skip) in lines.items()
        }
    return out
