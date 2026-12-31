"""After every entry signal: what live picked, what paper picked, do they match.

Phil, 2026-12-30: "after every entry signal, show on the site and send to my
Telegram the time, live's strike and price, paper's strike and price, whether
they match, and any price request Dhan refused."

Each book says when its signal fired, which strike it picked and at what price,
and how the attempt ended. All books that signal on the same candle for the same
side go into one report, sent once they are finished. A book that finishes after
that sends the report again, marked as an update.

A live book with no money for the trade buys nothing, so its signal fires again
on every candle. Telegram hears of that LOW_MARGIN_LIMIT times a day per broker
(Phil, 2026-12-31: "just one or 2 is enough"); the site keeps every report.

IT ONLY WATCHES. Every call from an engine is wrapped so that nothing here can
raise into an order path, and none of them waits or does any I/O.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import html
import logging
import re
from datetime import datetime
from typing import Any, Awaitable, Callable, Optional
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
_log = logging.getLogger("signal_report")

# Live and paper signal within about a second of each other; this is how long a
# report waits for the other side before it is sent.
GATHER_SEC = 10.0
# A book still trying after this is reported as it stands. Live may need two
# tries, each with a price scan and a fill check.
LIMIT_SEC = 90.0
# After sending, how long a late book can still correct the report.
LATE_SEC = 120.0
_POLL_SEC = 0.5
# Telegram messages a day, per broker, about a live entry the funds do not cover.
LOW_MARGIN_LIMIT = 2
# Our own capital check, Dhan's RMS refusal and Kite's margin refusal.
_LOW_MARGIN = re.compile(r"capital check blocked entry|insufficient (?:funds?|balance|margin)|margin shortfall", re.I)

_rounds: dict[tuple, dict] = {}
_tasks: set = set()
_publish: Optional[Callable[[int, dict], Awaitable[None]]] = None
_running_books: Optional[Callable[[int], list]] = None
_current: contextvars.ContextVar = contextvars.ContextVar("signal_report_book", default=None)


def configure(publish, running_books) -> None:
    """The app says where a report goes, and which (mode, engine) books are on."""
    global _publish, _running_books
    _publish, _running_books = publish, running_books


def _never_raises(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except Exception:  # noqa: BLE001 - a report is worth less than a trade
            _log.warning("signal report: %s failed", func.__name__, exc_info=True)
            return None

    return wrapper


def _now() -> datetime:
    return datetime.now(IST)


def _broker(engine) -> str:
    return "Zerodha" if "zerodha" in type(engine.dhan).__module__ else "Dhan"


def _sides(engine) -> str:
    legs = engine.strategy.get("legs") or []
    return "+".join(sorted({str(leg.get("option_type") or "").upper() for leg in legs}))


def _instrument(engine) -> str:
    return str(engine.strategy.get("instrument", "26000"))


# ── What the engines say ─────────────────────────────────────────────────────


@_never_raises
def signalled(engine, mode: str, candle_time) -> None:
    """An entry signal fired. mode is "live" or "paper"."""
    now = _now()
    user_id = int(getattr(engine, "_user_id", 0) or 0)
    candle = (
        candle_time.strftime("%Y-%m-%d %H:%M") if hasattr(candle_time, "strftime") else now.strftime("%Y-%m-%d %H:%M")
    )
    key = (user_id, _instrument(engine), _sides(engine), candle)
    current = _rounds.get(key)
    if current is None:
        current = {"key": key, "at": now, "books": {}, "refused": [], "changed": True, "sent": 0}
        _rounds[key] = current
        task = asyncio.get_running_loop().create_task(_settle(current))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
    name = str(getattr(engine, "run_id", "") or engine.strategy.get("run_name") or mode)
    book = current["books"].get((mode, name))
    if book is None:
        book = {
            "mode": mode,
            "name": name,
            "broker": _broker(engine) if mode == "live" else "",
            "at": now,
            "legs": {},
            "status": "trying",
            "reason": "",
            "low_margin": False,
            "entering": False,
            "log_from": 0,
            "round": current,
        }
        current["books"][(mode, name)] = book
    current["changed"] = True
    engine._signal_book = book


@_never_raises
def entering(engine) -> None:
    """The book is about to pick its strike: refused prices belong to it now."""
    book = getattr(engine, "_signal_book", None)
    if book is None:
        return
    book["entering"] = True
    book["log_from"] = len(engine.event_log)
    _current.set(book)


@_never_raises
def picked(engine, leg_num, leg, *, strike, option_type, expiry, price) -> None:
    """The strike a leg picked, and the price it was picked at (0 = not yet)."""
    book = getattr(engine, "_signal_book", None)
    if book is None or not book["entering"]:
        return
    book["legs"][int(leg_num)] = {
        "strike": int(strike),
        "option_type": str(option_type).upper(),
        "expiry": str(expiry or ""),
        "price": round(float(price or 0), 2),
        "fill": 0.0,
        "rule": f"{leg.get('strike_type', 'atm')} {float(leg.get('strike_value') or 0):g}",
    }
    book["round"]["changed"] = True


def _low_margin_line(said: list) -> str:
    """The line that says the funds were short, if that is ALL that went wrong.

    Any other error in the same attempt (an order that may be live, a partial
    fill) needs Phil's eyes, so it is never counted as a low margin repeat.
    """
    errors = [str(e["message"]) for e in said if e.get("type") == "error"]
    if any(not _LOW_MARGIN.search(m) for m in errors if m != "No legs could be entered"):
        return ""
    return next((str(e["message"]) for e in said if _LOW_MARGIN.search(str(e["message"]))), "")


@_never_raises
def tried(engine, *, last: bool) -> None:
    """One attempt at the entry is over. `last` is False when live will try again."""
    book = getattr(engine, "_signal_book", None)
    if book is None or not book["entering"]:
        return
    book["entering"] = False
    if engine.in_trade:
        for position in engine.positions:
            leg = book["legs"].get(int(position.get("leg_num") or 0))
            if leg is None:
                continue
            quote = float(position.get("entry_quote_premium") or 0)
            leg["price"] = leg["price"] or round(quote, 2)
            if book["mode"] == "live":
                leg["fill"] = round(float(position.get("entry_premium") or 0), 2)
        book["status"], book["reason"], book["low_margin"] = "bought", "", False
    else:
        said = [e for e in engine.event_log[book["log_from"] :] if e.get("type") in ("error", "warning")]
        book["reason"] = str(said[-1]["message"]) if said else "the entry did not go through"
        short = _low_margin_line(said)
        book["low_margin"] = bool(short)
        book["reason"] = short or book["reason"]
        if last:
            book["status"] = "not bought"
    book["round"]["changed"] = True


@_never_raises
def dropped(engine) -> None:
    """Live let go of its signal: after a buy, a last failure, or without trying."""
    book = getattr(engine, "_signal_book", None)
    if book is None:
        return
    if book["entering"]:
        return  # inside an attempt: tried() reads how it ended
    if book["status"] == "trying":
        book["status"] = "not bought"
        if not book["reason"] and engine.event_log:
            book["reason"] = str(engine.event_log[-1].get("message") or "")
        book["round"]["changed"] = True
    engine._signal_book = None


@_never_raises
def price_refused(error) -> None:
    """Dhan refused a price request. Counted only while a book is entering."""
    book = _current.get()
    if book is None or not book["entering"]:
        return
    current = book["round"]
    if any(item["error"] is error for item in current["refused"]):
        return  # one request that two books were waiting on
    text = str(error)
    if "429" in text:
        why = "too many requests (429)"
    else:
        why = text[:120] or type(error).__name__
    current["refused"].append({"error": error, "at": _now(), "mode": book["mode"], "name": book["name"], "why": why})
    current["changed"] = True


# ── One report ───────────────────────────────────────────────────────────────


def _compare(leg: dict, live_books: list) -> tuple[str, str]:
    """(code, words) for one paper leg against live's pick under the same rule."""
    options = [
        (book["broker"] != "Dhan", other)
        for book in live_books
        for other in book["legs"].values()
        if other["option_type"] == leg["option_type"]
    ]
    if not options:
        return "missing", "live picked no strike"
    same_rule = [o for o in options if (o[1]["rule"], o[1]["expiry"]) == (leg["rule"], leg["expiry"])]
    if not same_rule:
        return "missing", "no live book has this rule"
    # Paper follows the Dhan live book; Zerodha's prices come from Kite.
    live = min(same_rule, key=lambda o: o[0])[1]
    if live["strike"] != leg["strike"]:
        return "differ", f"different strike: live {live['strike']}, paper {leg['strike']}"
    if live["price"] <= 0 or leg["price"] <= 0:
        return "missing", "same strike, but one side has no price"
    gap = round(leg["price"] - live["price"], 2)
    if abs(gap) >= 0.005:
        return "differ", f"same strike, paper's price is ₹{abs(gap):.2f} {'higher' if gap > 0 else 'lower'}"
    return "match", "same strike, same price"


def build(current: dict, running: Optional[list] = None) -> dict:
    """The report as plain data: what the site stores and Telegram words."""
    user_id, instrument, side, candle = current["key"]
    books = list(current["books"].values())
    live_books = [b for b in books if b["mode"] == "live"]
    papers = len(books) - len(live_books)
    out, codes = [], []
    for book in sorted(books, key=lambda b: (b["mode"] != "live", b["broker"], b["name"])):
        legs = []
        who = f"{book['name']}: " if papers > 1 else ""
        for _, leg in sorted(book["legs"].items()):
            row = {k: leg[k] for k in ("strike", "option_type", "expiry", "price", "fill")}
            if book["mode"] == "paper":
                row["match"], row["match_text"] = _compare(leg, live_books)
                codes.append((row["match"], who + row["match_text"]))
            legs.append(row)
        if book["mode"] == "paper" and not legs:
            codes.append(("missing", who + "paper picked no strike"))
        out.append(
            {
                "mode": book["mode"],
                "name": book["name"],
                "broker": book["broker"],
                "at": book["at"].strftime("%H:%M:%S"),
                "status": book["status"],
                "reason": book["reason"],
                "low_margin": book.get("low_margin", False) and book["status"] == "not bought",
                "legs": legs,
            }
        )
    for mode, engine in running or []:
        name = str(getattr(engine, "run_id", "") or "")
        if (mode, name) in current["books"] or (_instrument(engine), _sides(engine)) != (instrument, side):
            continue
        out.append(
            {
                "mode": mode,
                "name": name,
                "broker": _broker(engine) if mode == "live" else "",
                "at": "",
                "status": "already in a trade" if engine.in_trade else "no signal",
                "reason": "",
                "legs": [],
            }
        )
    if not live_books:
        verdict = ("missing", "live gave no signal")
    elif len(live_books) == len(books):
        verdict = ("missing", "paper gave no signal")
    else:
        verdict = next((c for want in ("differ", "missing") for c in codes if c[0] == want), None) or codes[0]
    return {
        "id": f"{instrument}|{side}|{candle}",
        "date": current["at"].strftime("%Y-%m-%d"),
        "time": current["at"].strftime("%H:%M:%S"),
        "side": side,
        "match": verdict[0],
        "match_text": verdict[1],
        "books": out,
        "refused": [
            {"at": r["at"].strftime("%H:%M:%S"), "mode": r["mode"], "name": r["name"], "why": r["why"]}
            for r in current["refused"]
        ],
        "update": current["sent"] > 0,
    }


MATCH_WORDS = {"match": "YES", "differ": "NO", "missing": "CANNOT COMPARE"}


def message(report: dict) -> tuple[str, str, str]:
    """(title, body, level) for Telegram. The body is HTML-escaped."""
    lines = [f"Signal: {report['time']} IST"]
    for book in report["books"]:
        who = f"{book['mode'].capitalize()} {book['name']}" + (f" ({book['broker']})" if book["broker"] else "")
        if not book["legs"]:
            lines.append(f"{who}: {book['status']}")
        for leg in book["legs"]:
            price = f"₹{leg['price']:.2f}" if leg["price"] > 0 else "no price"
            line = f"{who}: {leg['strike']} {leg['option_type']} @ {price}, {book['status']}"
            if leg["fill"] > 0:
                line += f" @ ₹{leg['fill']:.2f}"
            lines.append(line)
        if book["reason"] and book["status"] != "bought":
            lines.append(f"   why: {book['reason']}")
    lines.append(f"Match: {MATCH_WORDS[report['match']]} ({report['match_text']})")
    if report["refused"]:
        lines.append(f"Dhan refused {len(report['refused'])} price request(s):")
        lines += [f"   {r['at']} {r['mode']} {r['name']}: {r['why']}" for r in report["refused"]]
    else:
        lines.append("Dhan refused: none")
    title = f"{report['side']} Entry Signal" + (" (update)" if report["update"] else "")
    level = "info" if report["match"] == "match" and not report["refused"] else "warn"
    return title, html.escape("\n".join(lines), quote=False), level


def low_margin_gate(report: dict, told: Any) -> tuple[bool, str, dict]:
    """(send to Telegram?, a last line for the message, the new count to save).

    `told` is {"date": ..., "brokers": {name: messages sent}}; a new day starts
    from nothing. Muted only when every live book that signalled was short of
    funds and each of their brokers has had its messages for the day.
    """
    told = told if isinstance(told, dict) and told.get("date") == report["date"] else {}
    counts = dict(told.get("brokers") or {})
    signalled_live = [b for b in report["books"] if b["mode"] == "live" and b["at"]]
    short = sorted({b["broker"] for b in signalled_live if b.get("low_margin")})
    if not short:
        return True, "", {"date": report["date"], "brokers": counts}
    only_short = all(b.get("low_margin") for b in signalled_live)
    if only_short and all(counts.get(name, 0) >= LOW_MARGIN_LIMIT for name in short):
        return False, "", {"date": report["date"], "brokers": counts}
    for name in short:
        counts[name] = counts.get(name, 0) + 1
    done = [name for name in short if counts[name] >= LOW_MARGIN_LIMIT]
    note = f"Low margin on {' and '.join(done)}: no more messages about it today. See the Live page." if done else ""
    return True, note, {"date": report["date"], "brokers": counts}


# ── Sending it ───────────────────────────────────────────────────────────────


async def _send(current: dict) -> None:
    current["changed"] = False
    if _publish is None:
        return
    user_id = current["key"][0]
    try:
        report = build(current, _running_books(user_id) if _running_books else [])
        current["sent"] += 1
        await _publish(user_id, report)
    except Exception:  # noqa: BLE001
        _log.warning("signal report: could not send", exc_info=True)


async def _settle(current: dict) -> None:
    """Wait for every book on this candle, send, then listen for late ones."""
    loop = asyncio.get_running_loop()
    began = loop.time()
    try:
        while True:
            waited = loop.time() - began
            trying = any(b["status"] == "trying" for b in current["books"].values())
            if waited >= LIMIT_SEC or (waited >= GATHER_SEC and not trying):
                break
            await asyncio.sleep(_POLL_SEC)
        await _send(current)
        sent_at = loop.time()
        while loop.time() - sent_at < LATE_SEC:
            await asyncio.sleep(_POLL_SEC)
            trying = any(b["status"] == "trying" for b in current["books"].values())
            if current["changed"] and not trying:
                await _send(current)
    finally:
        _rounds.pop(current["key"], None)


def keep(reports: Any, report: dict, limit: int = 60) -> list:
    """The saved list with this report first; an update replaces its original."""
    saved = [r for r in (reports if isinstance(reports, list) else []) if r.get("id") != report["id"]]
    return [report, *saved][:limit]
