"""
broker/dhan.py — Dhan HQ API Wrapper
Handles: historical data, order placement, order status, positions,
         scrip master download & option security ID lookup.
Docs: https://dhanhq.co/docs/latest/
"""

import asyncio
import csv
import json
import os
import re
import socket
import sys
import threading
import time as _time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import httpx
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util import connection as urllib3_connection

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config
from engine.signal_report import price_refused

# ══════════════════════════════════════════════════════════════
#  Token Auto-Refresh on DH-906 "Invalid Token"
# ══════════════════════════════════════════════════════════════
_token_refresh_lock = threading.Lock()
_last_token_refresh: dict[str, float] = {}
# When a failure was last reported to Telegram, so a token that cannot
# refresh buzzes once an hour instead of once a poll.
_last_token_alert: float = 0.0


def _is_invalid_token_response(resp) -> bool:
    """Check if an HTTP response indicates an invalid/expired token.
    Dhan uses two error formats:
      1. Order endpoints:  {"errorCode": "DH-906", "errorMessage": "Invalid Token"}
      2. Data endpoints:   {"data": {"808": "Authentication Failed - ..."}}
    """
    if resp.status_code != 400:
        return False
    try:
        body = resp.json() if hasattr(resp, "json") else {}
        # Format 1: Order/trade endpoints. DH-906 is Dhan's code for ANY order
        # error, not just a dead token: "Order Has Traded", "Nothing to Cancel"
        # and "Profit Price ..." all come back under it. On 19-Oct-2026 every
        # Dhan Scalp exit cancelled a traded Super Order's ENTRY_LEG, got
        # "Order Has Traded", and re-minted the token on the strength of it;
        # twice the mint stalled ~10s, and that was the delay Phil felt on
        # Dhan exits. Only the message tells the two apart.
        if body.get("errorCode") == "DH-906":
            message = str(body.get("errorMessage", "") or "").lower()
            return not message or "token" in message
        # Format 2: Data/funds/trades endpoints
        data = body.get("data")
        if isinstance(data, dict):
            for v in data.values():
                if isinstance(v, str) and ("Authentication Failed" in v or "Token invalid" in v):
                    return True
        return False
    except Exception:
        return False


def _is_no_data_access_response(resp) -> bool:
    """DH-902: a VALID token that Dhan will not serve chart data on.

    On 01-Oct-2026 at 22:47 IST something else logged in to the account and
    killed the server's token; the token minted two minutes later worked for
    funds and orders but was refused every chart request ("User has not
    subscribed to Data APIs") although the subscription ran to 27-Oct. Nothing
    treated that as a token problem, so the server sat on it all night and
    every engine start died at its history seed. It is not an invalid token,
    but a fresh token is the one thing that can cure it.
    """
    if getattr(resp, "status_code", None) not in (401, 451):
        return False
    try:
        body = resp.json() if hasattr(resp, "json") else {}
    except Exception:
        return False
    return isinstance(body, dict) and body.get("errorCode") == "DH-902"


# A refused-data token is replaced at most once per half hour: if a fresh token
# is refused too, the cause is on Dhan's side, and minting a new token every
# few minutes would only keep killing the one in use.
_NO_DATA_ACCESS_REFRESH_SEC = 1800.0


def _should_replace_token(resp) -> str:
    """Why this response calls for a new token: "invalid", "no_data", or ""."""
    if _is_invalid_token_response(resp):
        return "invalid"
    if _is_no_data_access_response(resp) and _reserve_refresh_slot(
        "no_data_access", cooldown_sec=_NO_DATA_ACCESS_REFRESH_SEC
    ):
        return "no_data"
    return ""


def _is_rate_limited(detail: str) -> bool:
    """Dhan's own "one token every two minutes", which is not a failure.

    Two code paths ask for a token on startup -- app.py's bootstrap and this
    module's refresh -- and they raced 76ms apart on 2026-09-02. The first
    succeeded; the second got this refusal and reported "FAILED, manual
    intervention may be needed" for a token that had just been minted.
    """
    return "once every 2 minutes" in str(detail or "").lower()


def _notify_token_event(success: bool, detail: str = "") -> None:
    """Fire-and-forget sync Telegram notification for token refresh events.

    A SUCCESSFUL refresh says nothing now. It is the system healing itself and
    needs no one; Phil was getting a message for every one of those on top of a
    message for every failure ("token expired and token renewed... Annoying").
    Only something a person has to act on is worth a phone buzzing.
    """
    if success:
        return
    if not config.TELEGRAM_ALERTS_ENABLED:
        return
    if _is_rate_limited(detail):
        return
    # One failure message an hour. A token that genuinely cannot refresh fails
    # on every poll, and sixty buzzes say nothing the first one did not.
    global _last_token_alert
    with _token_refresh_lock:
        now = _time.time()
        if now - _last_token_alert < 3600.0:
            return
        _last_token_alert = now
    try:
        bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")
        if not bot_token or not chat_id:
            return
        icon = "✅" if success else "🔴"
        text = f"{icon} <b>[PhilForge] Token Auto-Refresh</b>\n{'Refreshed successfully' if success else 'FAILED — manual intervention may be needed'}"
        if detail:
            text += f"\n<code>{detail}</code>"
        requests.post(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
            timeout=5,
        )
    except Exception:
        pass


def _reserve_refresh_slot(refresh_key: str, *, force: bool = False, cooldown_sec: float = 150.0) -> bool:
    """Guard token refresh attempts with a per-key cooldown.

    150s, not 30s: Dhan itself only mints one token every two minutes, so a
    30-second cooldown let this ask again inside the vendor's own window and
    collect a refusal it then reported as a failure.
    """
    global _last_token_refresh
    with _token_refresh_lock:
        now = _time.time()
        last = float(_last_token_refresh.get(refresh_key, 0.0) or 0.0)
        if not force and now - last < cooldown_sec:
            return False
        _last_token_refresh[refresh_key] = now
        return True


def _try_refresh_token(*, force: bool = False) -> bool:
    """Attempt to regenerate the Dhan access token via TOTP.
    Returns True if a new token was obtained. Thread-safe with a cooldown."""
    if not _reserve_refresh_slot("global", force=force):
        return False
    try:
        from token_manager import auto_generate_token

        new_tok = auto_generate_token()
        if new_tok:
            _dhan_log.info("[DHAN] ✅ Token auto-refreshed after invalid token error")
            _notify_token_event(True)
            return True
        # WHY it failed decides whether anyone needs telling, so the reason is
        # carried rather than flattened to "returned None" -- that string was
        # what made Dhan's own rate limit look like a broken token.
        import token_manager as _tm

        reason = getattr(_tm, "LAST_ERROR", "") or "auto_generate_token returned None"
        if _is_rate_limited(reason):
            _dhan_log.info("[DHAN] Token was refreshed moments ago by another path; nothing to do")
            return True
        _dhan_log.warning(f"[DHAN] Token refresh failed — {reason}")
        _notify_token_event(False, reason)
        return False
    except Exception as e:
        _dhan_log.error(f"[DHAN] Token refresh error: {e}")
        _notify_token_event(False, str(e)[:200])
        return False


# ══════════════════════════════════════════════════════════════
#  TTL Response Cache (for LTP, positions, funds)
# ══════════════════════════════════════════════════════════════
class _TTLCache:
    """Simple in-memory cache with per-key TTL expiry."""

    def __init__(self):
        self._store: Dict[str, tuple] = {}  # key -> (value, expire_timestamp)

    def get(self, key: str):
        entry = self._store.get(key)
        if entry and _time.time() < entry[1]:
            return entry[0]
        self._store.pop(key, None)
        return None

    def set(self, key: str, value, ttl_sec: float = 5.0):
        self._store[key] = (value, _time.time() + ttl_sec)

    def clear(self):
        self._store.clear()


_api_cache = _TTLCache()

# In-flight batched-LTP requests, so N callers asking the same question in the
# same instant cost ONE call. Keyed on the event loop as well as the request, so
# a future is only ever awaited on the loop that created it.
_ltp_inflight: Dict[tuple, "asyncio.Future"] = {}


# ══════════════════════════════════════════════════════════════
#  Exchange Tick Size Rounding
# ══════════════════════════════════════════════════════════════
def round_to_tick(price: float, tick_size: float = 0.05) -> float:
    """Round a price to the nearest valid exchange tick size.

    NSE F&O tick size is ₹0.05. Sending 250.12 gets rejected with
    EXCH:16283 — this function snaps it to 250.10 or 250.15.

    Uses integer arithmetic internally to avoid floating-point drift
    (e.g. 250.15000000000003).
    """
    if price <= 0 or tick_size <= 0:
        return price
    # Scale to integer domain, round, scale back
    multiplier = round(1 / tick_size)  # 20 for 0.05 tick
    return round(round(price * multiplier) / multiplier, 2)


class DhanOrderError(Exception):
    """Broker order failure with the parsed Dhan rejection reason attached."""

    def __init__(
        self,
        action: str,
        status_code: int,
        reason: str,
        payload: Any = None,
        raw_body: str = "",
    ):
        self.action = action
        self.status_code = status_code
        self.reason = reason or "Broker rejected the order"
        self.payload = payload
        self.raw_body = raw_body
        super().__init__(f"{action} failed ({status_code}): {self.reason}")


def _first_positive_price(payload: dict, keys: tuple) -> float:
    """The first of these keys that carries a real price.

    NOT the first key PRESENT. Dhan returns averageTradedPrice as 0.0 on a
    genuinely traded order in at least one book -- proven on a real order,
    2026-09-01 -- and dict.get(k, fallback) hands back that zero rather than
    falling through to the field that actually holds the traded price.
    """
    for key in keys:
        try:
            value = float(payload.get(key) or 0.0)
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    return 0.0


class AmbiguousOrderSubmission(RuntimeError):
    """Dhan may have accepted an order although no confirmation reached us.

    Retrying such a request can create a second live order. Callers must
    reconcile the broker order book before they submit another order.
    """


_DHAN_ERROR_REASON_KEYS = (
    "rejectionReason",
    "omsErrorDescription",
    "errorMessage",
    "error_message",
    "message",
    "detail",
    "reason",
    "remarks",
    "description",
)


def _clean_dhan_error_text(value) -> str:
    text = str(value or "").strip()
    if not text or text.lower() in {"failure", "failed", "error", "none", "null"}:
        return ""
    return re.sub(r"\s+", " ", text)


def _extract_dhan_error_reason(payload: Any, fallback: str = "") -> str:
    """Extract the most useful human-readable broker rejection reason."""

    seen: set[int] = set()

    def walk(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, str):
            parsed_text = _clean_dhan_error_text(value)
            if parsed_text and parsed_text[:1] in "[{":
                try:
                    parsed = json.loads(parsed_text)
                    nested = walk(parsed)
                    if nested:
                        return nested
                except Exception:
                    pass
            return parsed_text
        if isinstance(value, (int, float)):
            return _clean_dhan_error_text(value)
        if isinstance(value, (dict, list, tuple)):
            marker = id(value)
            if marker in seen:
                return ""
            seen.add(marker)
        if isinstance(value, dict):
            for key in _DHAN_ERROR_REASON_KEYS:
                if key in value:
                    reason = walk(value.get(key))
                    if reason:
                        return reason
            data = value.get("data")
            if isinstance(data, dict):
                for nested in data.values():
                    reason = walk(nested)
                    if reason:
                        return reason
            elif data is not None:
                reason = walk(data)
                if reason:
                    return reason
            for nested in value.values():
                reason = walk(nested)
                if reason:
                    return reason
            return ""
        if isinstance(value, (list, tuple)):
            for item in value:
                reason = walk(item)
                if reason:
                    return reason
        return ""

    return walk(payload) or walk(fallback) or "Broker rejected the order"


def _raise_dhan_order_error(action: str, resp) -> None:
    raw_body = str(getattr(resp, "text", "") or "")
    payload = None
    try:
        payload = resp.json()
    except Exception:
        payload = None
    reason = _extract_dhan_error_reason(payload, raw_body)
    raise DhanOrderError(action, resp.status_code, reason, payload, raw_body)


# ══════════════════════════════════════════════════════════════
#  Persistent HTTP Session (keeps TCP+TLS warm to Dhan servers)
# ══════════════════════════════════════════════════════════════
class _IPv4HTTPAdapter(HTTPAdapter):
    """Force IPv4 resolution for API hosts that reject the server's IPv6 egress."""

    _send_lock = threading.Lock()

    def send(self, request, *args, **kwargs):
        with self._send_lock:
            original_allowed_gai_family = urllib3_connection.allowed_gai_family
            urllib3_connection.allowed_gai_family = lambda: socket.AF_INET
            try:
                return super().send(request, *args, **kwargs)
            finally:
                urllib3_connection.allowed_gai_family = original_allowed_gai_family


_http_session = requests.Session()
_adapter = HTTPAdapter(
    pool_connections=4,  # 4 parallel connection pools
    pool_maxsize=10,  # 10 connections per pool
    max_retries=0,  # we handle retries ourselves
)
_ipv4_adapter = _IPv4HTTPAdapter(
    pool_connections=4,
    pool_maxsize=10,
    max_retries=0,
)
_http_session.mount("https://", _adapter)
_http_session.mount("http://", _adapter)
_http_session.mount("https://api.dhan.co/", _ipv4_adapter)
_http_session.mount("http://api.dhan.co/", _ipv4_adapter)


# ══════════════════════════════════════════════════════════════
#  Async HTTP Client (httpx) — true non-blocking with warm TLS
#  Eliminates asyncio.to_thread overhead on the order hot-path.
# ══════════════════════════════════════════════════════════════
_async_transport = httpx.AsyncHTTPTransport(
    retries=0,  # we handle retries ourselves
    http2=True,  # HTTP/2 multiplexing — one TLS conn, many streams
    local_address="0.0.0.0",  # nosec B104 - outbound-only IPv4 preference for Dhan requests
    limits=httpx.Limits(
        max_connections=20,
        max_keepalive_connections=10,
        keepalive_expiry=60,
    ),
)
_async_client: httpx.AsyncClient | None = None


def _get_async_client() -> httpx.AsyncClient:
    """Lazy singleton — created on first use inside a running event loop."""
    global _async_client
    if _async_client is None or _async_client.is_closed:
        _async_client = httpx.AsyncClient(
            transport=_async_transport,
            timeout=httpx.Timeout(10.0, connect=3.0),
            http2=True,
        )
    return _async_client


async def _async_request_with_retry(
    method: str,
    url: str,
    *,
    headers: dict,
    json_data: dict = None,
    timeout: float = 10.0,
    max_retries: int = 3,
    base_delay: float = 0.3,
    allow_token_refresh: bool = True,
    refresh_token_func: Optional[Callable[[], str | None]] = None,
    retry_safe: bool = True,
    retry_429: bool = True,
) -> httpx.Response:
    """
    Async HTTP request with exponential backoff on transient failures.
    Uses httpx.AsyncClient for true non-blocking I/O (no thread pool).
    Auto-refreshes token on DH-906 Invalid Token errors.
    """
    client = _get_async_client()
    last_exc = None
    attempts = max_retries if retry_safe else 1
    for attempt in range(attempts):
        try:
            resp = await client.request(
                method,
                url,
                headers=headers,
                json=json_data,
                timeout=timeout,
            )
            why = _should_replace_token(resp) if allow_token_refresh else ""
            if why:
                _dhan_log.warning(
                    f"[DHAN-ASYNC] {method} {url} → "
                    f"{'Invalid Token (400)' if why == 'invalid' else 'no data access (DH-902)'}, refreshing..."
                )
                new_token = None
                if refresh_token_func:
                    new_token = await asyncio.to_thread(refresh_token_func)
                elif await asyncio.to_thread(_try_refresh_token):
                    new_token = config.DHAN_ACCESS_TOKEN
                if new_token:
                    headers = {**headers, "access-token": new_token}
                    # An invalid-token response is a broker rejection, so one
                    # fresh-token resend is safe even for an order POST. Do
                    # not turn later network/transient failures into retries.
                    if not retry_safe:
                        return await client.request(
                            method,
                            url,
                            headers=headers,
                            json=json_data,
                            timeout=timeout,
                        )
                    continue
            if resp.status_code not in _RETRYABLE_STATUSES or not retry_safe:
                return resp
            last_exc = Exception(f"Dhan API {resp.status_code}: {resp.text[:200]}")
            _dhan_log.warning(f"[DHAN-ASYNC] {method} {url} → {resp.status_code} (attempt {attempt + 1}/{attempts})")
            if resp.status_code == 429 and not retry_429:
                raise last_exc  # the caller waits its turn before asking again
        except (httpx.ConnectError, httpx.ReadTimeout, httpx.WriteTimeout) as e:
            last_exc = e
            _dhan_log.warning(f"[DHAN-ASYNC] {method} {url} network error (attempt {attempt + 1}/{attempts}): {e}")
        if attempt < attempts - 1:
            await asyncio.sleep(base_delay * (2**attempt))  # 0.3s, 0.6s, 1.2s
    raise last_exc


# ══════════════════════════════════════════════════════════════
#  Exponential Backoff + Circuit Breaker
# ══════════════════════════════════════════════════════════════
import logging as _log

_dhan_log = _log.getLogger("philforge.dhan")

# Retryable HTTP status codes (rate-limit / transient server errors)
_RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


# WHAT DHAN CALLS AN ORDER TYPE. The v2 API accepts exactly these four, and
# `app.py`'s manual-order route has validated against the same set all along.
# The automated stop path spoke a different vocabulary -- "SL" and "SL-M", the
# words most brokers use -- and Dhan answered every one of them with
# DH-905 "Missing required fields, bad values for parameters".
#
# It cost a real position. On 2026-09-03 at 09:20 IST the entry for
# NIFTY 23750CE filled 130 qty at Rs 294.73 and the stop that should have
# guarded it was rejected, leaving it UNPROTECTED until the strategy's own exit
# signal closed it at 10:45. In thirty days of logs that was the first stop
# this box ever tried to place -- the vocabulary was never right, it had simply
# never been exercised.
#
# Normalised HERE, in the payload builders every order passes through, rather
# than at each call site: engine/live.py, engine/fib_touch_ladder.py and
# engine/cascade_equity_live.py all pass "SL", and fixing one would have left
# the other two waiting to do this again.
_DHAN_ORDER_TYPES = frozenset({"MARKET", "LIMIT", "STOP_LOSS", "STOP_LOSS_MARKET"})
_ORDER_TYPE_ALIASES = {
    "SL": "STOP_LOSS",
    "SL-M": "STOP_LOSS_MARKET",
    "SLM": "STOP_LOSS_MARKET",
    "SL_M": "STOP_LOSS_MARKET",
    "STOPLOSS": "STOP_LOSS",
    "STOPLOSS_MARKET": "STOP_LOSS_MARKET",
}


def _dhan_order_type(order_type: str) -> str:
    """Dhan's own name for an order type, or a loud failure.

    Rejecting an unknown name here fails on this machine, naming the value,
    instead of at the broker as a generic 400 -- which is how a position came
    to sit unprotected for eighty-five minutes.
    """
    raw = str(order_type or "").strip().upper()
    resolved = _ORDER_TYPE_ALIASES.get(raw, raw)
    if resolved not in _DHAN_ORDER_TYPES:
        raise ValueError(f"Dhan does not accept orderType {order_type!r}; expected one of {sorted(_DHAN_ORDER_TYPES)}")
    return resolved


# Global rate limiter for /v2/marketfeed/* endpoints (shared across all callers)
_mf_last_call: float = 0.0
_MF_MIN_INTERVAL: float = 1.0  # seconds between marketfeed REST calls
_mf_throttle_enabled: bool = False  # activated by ScalpEngine when a trade is open


def enable_marketfeed_throttle(on: bool = True):
    """Toggle the global marketfeed rate-limiter (called by ScalpEngine)."""
    global _mf_throttle_enabled
    _mf_throttle_enabled = on


_mf_lock = threading.Lock()
# The floor is ALWAYS on. The 1s throttle used to apply only while a live scalp
# trade was open, so every other caller burst freely -- and the header quotes,
# the monitors' marks and the movers panel landing in the same second produced
# 2,400+ marketfeed 429s in three days. 0.3s collapsed the bursts, but still
# let three calls a second leave against Dhan's one: at the open on
# 21-Oct-2026 nearly every quote was a 429, each retried on a growing sleep
# that held a worker thread, and the site stopped loading (Phil: "What is
# happening to my site?"). One a second, Dhan's own limit, always.
_MF_FLOOR_INTERVAL: float = 1.0


# AN ENTRY GOES TO THE FRONT. Every quote but the strike scan waited its turn
# here; the scan went straight out over the async client, landed in the same
# second as the header ticker or a monitor, and was the one Dhan refused. On
# 22-Oct, 19-Nov, 27-Nov, 17-Dec and 24-Dec-2026 that cost the PE book its
# entry candle. While a scan is waiting, no other caller may take the slot.
#
# AND LIVE GOES BEFORE PAPER (Phil, 2026-12-30: "the live run has to get the
# first price from Dhan not the paper"). While a live scan waits, paper does too.
MF_LIVE, MF_PAPER, MF_OTHER = 2, 1, 0
_mf_waiting: Dict[int, int] = {MF_LIVE: 0, MF_PAPER: 0}
_MF_PRICE_ATTEMPTS: int = 4  # one a second: a refused scan is over in ~4s


def _take_marketfeed_slot(rank: int = MF_OTHER) -> float:
    """0.0 when this caller may send now (the slot is taken), else the seconds
    to wait before asking again. Never sleeps, so the event loop may call it."""
    global _mf_last_call
    interval = _MF_MIN_INTERVAL if _mf_throttle_enabled else _MF_FLOOR_INTERVAL
    with _mf_lock:
        if any(count > 0 for waiting, count in _mf_waiting.items() if waiting > rank):
            return 0.05
        now = _time.monotonic()
        wait = interval - (now - _mf_last_call)
        if wait > 0:
            return wait
        _mf_last_call = now
        return 0.0


def _throttle_marketfeed():
    """Space marketfeed REST calls process-wide, one a second (Dhan's limit)."""
    while True:
        wait = _take_marketfeed_slot()
        if wait <= 0:
            return
        _time.sleep(wait)


async def _throttle_marketfeed_async(rank: int = MF_LIVE) -> None:
    """The same queue for the async client, without holding up the event loop."""
    if rank in _mf_waiting:
        with _mf_lock:
            _mf_waiting[rank] += 1
    try:
        while True:
            wait = _take_marketfeed_slot(rank)
            if wait <= 0:
                return
            await asyncio.sleep(wait)
    finally:
        if rank in _mf_waiting:
            with _mf_lock:
                _mf_waiting[rank] -= 1


# ── The charts endpoints: paced, and briefly cached ──────────────────────────
# Six strategy loops poll candles every 10-20 seconds, and several of them ask
# for the SAME series (NIFTY 5m, today) within the same second. Unpaced, the
# bursts drew ~3,200 charts 429s in three days; retried, but each retry sleeps
# a worker thread and enough of them in a row open the circuit breaker, which
# then starves every strategy at once. Two layers, both at the single choke
# point every caller already funnels through:
#   * a process-wide pacer, so charts calls leave at most ~3/second;
#   * an 8s result cache keyed on the exact request, so N loops asking the
#     same question inside one bar cost ONE call. 8s is under half the
#     fastest poll (10s): a loop never sees data older than its own cadence.
_charts_lock = threading.Lock()
_charts_last_call: float = 0.0
_CHARTS_MIN_INTERVAL: float = 0.35

_candles_cache: Dict[tuple, tuple] = {}
_candles_cache_lock = threading.Lock()
_CANDLES_CACHE_TTL: float = 8.0
_CANDLES_CACHE_MAX: int = 256


def _throttle_charts():
    """Space /charts/* calls process-wide. Sleeping INSIDE the lock is the
    point: concurrent callers queue and leave evenly spaced."""
    global _charts_last_call
    with _charts_lock:
        now = _time.monotonic()
        wait = _CHARTS_MIN_INTERVAL - (now - _charts_last_call)
        if wait > 0:
            _time.sleep(wait)
        _charts_last_call = _time.monotonic()


def _candles_cache_get(key: tuple):
    with _candles_cache_lock:
        hit = _candles_cache.get(key)
        if hit is None:
            return None
        stamped, df = hit
        if _time.monotonic() - stamped > _CANDLES_CACHE_TTL:
            _candles_cache.pop(key, None)
            return None
        return df.copy()


def _candles_cache_put(key: tuple, df) -> None:
    with _candles_cache_lock:
        now = _time.monotonic()
        if len(_candles_cache) >= _CANDLES_CACHE_MAX:
            for stale in [k for k, (t, _d) in _candles_cache.items() if now - t > _CANDLES_CACHE_TTL]:
                _candles_cache.pop(stale, None)
            if len(_candles_cache) >= _CANDLES_CACHE_MAX:
                _candles_cache.clear()  # a full cache of live keys cycles in 8s anyway
        _candles_cache[key] = (now, df.copy())


def _request_with_retry(
    method: str,
    url: str,
    *,
    headers: dict,
    json: dict = None,
    timeout: int = 30,
    max_retries: int = 3,
    base_delay: float = 1.0,
    allow_token_refresh: bool = True,
    refresh_token_func: Optional[Callable[[], str | None]] = None,
    retry_safe: bool = True,
) -> "requests.Response":
    """
    Execute an HTTP request with exponential backoff on transient failures.
    Auto-refreshes token on DH-906 Invalid Token errors.
    Raises the last exception if all retries are exhausted.
    """
    last_exc = None
    attempts = max_retries if retry_safe else 1
    for attempt in range(attempts):
        try:
            resp = _http_session.request(method, url, headers=headers, json=json, timeout=timeout)
            why = _should_replace_token(resp) if allow_token_refresh else ""
            if why:
                _dhan_log.warning(
                    f"[DHAN] {method} {url} → "
                    f"{'Invalid Token (400)' if why == 'invalid' else 'no data access (DH-902)'}, refreshing..."
                )
                new_token = refresh_token_func() if refresh_token_func else None
                if not new_token and _try_refresh_token():
                    new_token = config.DHAN_ACCESS_TOKEN
                if new_token:
                    headers = {**headers, "access-token": new_token}
                    # The preceding invalid-token response was rejected by
                    # Dhan, so a single fresh-token resend is safe. Further
                    # failures must not retry a live order automatically.
                    if not retry_safe:
                        return _http_session.request(method, url, headers=headers, json=json, timeout=timeout)
                    continue
            if resp.status_code not in _RETRYABLE_STATUSES or not retry_safe:
                return resp
            # Retryable status — treat as transient
            last_exc = Exception(f"Dhan API {resp.status_code}: {resp.text[:200]}")
            _dhan_log.warning(f"[DHAN] {method} {url} → {resp.status_code} (attempt {attempt + 1}/{attempts})")
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            last_exc = e
            _dhan_log.warning(f"[DHAN] {method} {url} network error (attempt {attempt + 1}/{attempts}): {e}")
        if attempt < attempts - 1:
            delay = base_delay * (2**attempt)  # 1s, 2s, 4s …
            _time.sleep(delay)
    raise last_exc


class _CircuitBreaker:
    """
    Simple circuit breaker: opens after `failure_threshold` consecutive
    failures; resets after `recovery_timeout` seconds.
    """

    CLOSED = "closed"
    OPEN = "open"

    def __init__(self, failure_threshold: int = 5, recovery_timeout: float = 60.0):
        self._threshold = failure_threshold
        self._timeout = recovery_timeout
        self._failures = 0
        self._state = self.CLOSED
        self._opened_at = 0.0

    def call_allowed(self) -> bool:
        if self._state == self.CLOSED:
            return True
        # Half-open: allow one probe after timeout
        if _time.time() - self._opened_at >= self._timeout:
            return True
        return False

    def record_success(self):
        self._failures = 0
        self._state = self.CLOSED

    def record_failure(self):
        self._failures += 1
        if self._failures >= self._threshold:
            if self._state != self.OPEN:
                _dhan_log.error(f"[DHAN] Circuit breaker OPEN after {self._failures} consecutive failures")
            self._state = self.OPEN
            self._opened_at = _time.time()

    @property
    def state(self) -> str:
        return self._state


_circuit_breaker = _CircuitBreaker(failure_threshold=5, recovery_timeout=60.0)


# ══════════════════════════════════════════════════════════════
#  SCRIP MASTER — Option Security ID Lookup
# ══════════════════════════════════════════════════════════════
SCRIP_MASTER_URL = "https://images.dhan.co/api-data/api-scrip-master.csv"
SCRIP_CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".scrip_cache")

# Map frontend instrument ID → underlying symbol name in scrip master
UNDERLYING_MAP = {
    "26000": "NIFTY",
    "26009": "BANKNIFTY",
    "26017": "FINNIFTY",
    "26037": "MIDCPNIFTY",
    "1": "SENSEX",
}


# ── MCX commodity options (Phil, 2026-10-16: crude oil and natural gas in the
# Scalp desk). They are options on the FUTURES, traded on MCX until 23:30
# (23:55 while the US is off daylight time). Dhan lists their quantity as one
# per lot, so the contract's real size -- what a rupee of premium is worth --
# is kept here and used as the lot size the desk multiplies by.
MCX_OPTION_MULTIPLIER = {"CRUDEOIL": 100, "CRUDEOILM": 10, "NATURALGAS": 1250, "NATGASMINI": 250}


def is_mcx_underlying(underlying) -> bool:
    return str(underlying or "").strip().upper() in MCX_OPTION_MULTIPLIER


def option_exchange_segment(underlying) -> str:
    """Dhan's exchange segment for an underlying's options."""
    name = str(underlying or "").strip().upper()
    if name in MCX_OPTION_MULTIPLIER:
        return "MCX_COMM"
    return "BSE_FNO" if name == "SENSEX" else "NSE_FNO"


def option_feed_exchange(underlying) -> int:
    """The same segment as Dhan's market-feed WebSocket numbers it."""
    return {"MCX_COMM": 5, "BSE_FNO": 8}.get(option_exchange_segment(underlying), 2)


_INDEX_UNDERLYINGS = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "BANKEX", "NIFTYNXT50"}


def is_stock_underlying(underlying) -> bool:
    """An NSE F&O stock with listed options (RELIANCE, M&M, BAJAJ-AUTO...)."""
    name = str(underlying or "").strip().upper()
    if not name or name in MCX_OPTION_MULTIPLIER or name in _INDEX_UNDERLYINGS:
        return False
    ScripMaster.ensure_loaded()
    return name in ScripMaster._stock_cache


def option_instrument_type(underlying) -> str:
    if is_mcx_underlying(underlying):
        return "OPTFUT"
    return "OPTSTK" if is_stock_underlying(underlying) else "OPTIDX"


def strike_text(strike) -> str:
    """A strike spelled one way everywhere: 24350, 147.5 -- never 147.50000."""
    value = float(strike)
    if value == int(value):
        return str(int(value))
    return f"{value:.4f}".rstrip("0").rstrip(".")


# Crude's options move in 10 paise, the other three in 5 -- Dhan's contract
# file and Kite's agree. Index options are all 5.
MCX_OPTION_TICK = {"CRUDEOIL": 0.10}


def option_tick_size(underlying) -> float:
    return MCX_OPTION_TICK.get(str(underlying or "").strip().upper(), 0.05)


# THE ENGINES COUNT UNITS; MCX COUNTS LOTS. Every rupee of P&L here is premium
# x quantity, so one crude lot is held as 100 (barrels). Dhan and Zerodha both
# take and report MCX quantity in LOTS -- Dhan's margin calculator, 16-Oct-2026:
# quantity 1 of crude 9100 CE at Rs 580 needs Rs 58,000, which is 580 x 100.
# So the brokers convert at their edge, both ways, and nothing behind them
# ever sees a lot: sending 100 units as 100 would be a hundred lots.
_MCX_QTY_FIELDS = (
    "quantity",
    "filledQty",
    "remainingQuantity",
    "disclosedQuantity",
    "tradedQuantity",
    "triggeredQuantity",
    "netQty",
    "buyQty",
    "sellQty",
    "dayBuyQty",
    "daySellQty",
    "carryForwardBuyQty",
    "carryForwardSellQty",
)


def mcx_lots(underlying, units) -> int:
    """Units -> the lots MCX counts in. Anything but whole lots is refused."""
    name = str(underlying or "").strip().upper()
    size = MCX_OPTION_MULTIPLIER[name]
    units = int(units)
    if units <= 0 or units % size:
        raise ValueError(f"{units} is not a whole number of {name} lots ({size} each)")
    return units // size


def mcx_row_to_units(row: dict, size: int, fields=_MCX_QTY_FIELDS) -> dict:
    """A broker row's MCX lot counts, as units (in place; marked so it is done once)."""
    if not isinstance(row, dict) or size <= 1 or row.get("_qty_in_units"):
        return row
    for field in fields:
        value = row.get(field)
        if value in (None, "") or isinstance(value, bool):
            continue
        try:
            row[field] = int(round(float(value) * size))
        except (TypeError, ValueError):
            continue
    for leg in row.get("legDetails") or []:
        mcx_row_to_units(leg, size, fields)
    row["_qty_in_units"] = True
    return row


class ScripMaster:
    """
    Download, cache, and lookup Dhan instrument security IDs for option contracts.
    Downloads the full scrip master CSV (~150MB), filters for index options only,
    and caches the result to a local JSON file (~2-5MB).
    """

    _options_cache: Dict[str, str] = {}  # key -> security_id
    _expiry_cache: Dict[str, list] = {}  # symbol -> [expiry_dates]
    _lot_cache: Dict[str, int] = {}  # key -> lot_size
    _futures_cache: Dict[str, Dict[str, str]] = {}  # MCX symbol -> {expiry: security_id}
    _stock_cache: set = set()  # NSE F&O stocks with listed options
    _equity_cache: Dict[str, dict] = {}  # symbol -> {security_id, trading_symbol, name}
    _loaded_date: Optional[str] = None
    _equity_loaded_date: Optional[str] = None
    _loading = False
    _equity_loading = False

    @classmethod
    def ensure_loaded(cls) -> bool:
        """Ensure scrip master is loaded for today. Returns True if loaded."""
        today = datetime.now().strftime("%Y-%m-%d")
        if cls._loaded_date == today and cls._options_cache:
            return True

        # Try disk cache first
        # v3 carries the NSE stock options (and v2 the MCX contracts); an older
        # file from earlier today has neither.
        cache_file = os.path.join(SCRIP_CACHE_DIR, f"options_v3_{today}.json")
        if os.path.exists(cache_file):
            try:
                with open(cache_file) as f:
                    data = json.load(f)
                cls._options_cache = data.get("options", {})
                cls._expiry_cache = data.get("expiries", {})
                cls._lot_cache = data.get("lots", {})
                cls._futures_cache = data.get("futures", {})
                cls._stock_cache = set(data.get("stocks", []))
                cls._loaded_date = today
                print(f"[SCRIP] ✅ Loaded {len(cls._options_cache)} options from disk cache")
                return True
            except Exception as e:
                print(f"[SCRIP] Cache read error: {e}")

        # Download fresh
        return cls._download_and_filter(cache_file, today)

    @classmethod
    def _download_and_filter(cls, cache_file: str, today: str) -> bool:
        """Download scrip master CSV and extract option contracts."""
        if cls._loading:
            print("[SCRIP] Download already in progress...")
            return False
        cls._loading = True

        print("[SCRIP] 📥 Downloading Dhan scrip master (this may take 30-60 seconds)...")
        os.makedirs(SCRIP_CACHE_DIR, exist_ok=True)

        try:
            resp = _http_session.get(SCRIP_MASTER_URL, stream=True, timeout=180)
            resp.raise_for_status()
        except Exception as e:
            print(f"[SCRIP] ❌ Download failed: {e}")
            cls._loading = False
            return False

        options = {}
        expiries: Dict[str, set] = {}
        lots = {}
        futures: Dict[str, Dict[str, str]] = {}
        stocks: set = set()
        # Map trading symbol prefix → canonical name used as key
        supported_prefixes = {
            "NIFTY": "NIFTY",
            "BANKNIFTY": "BANKNIFTY",
            "FINNIFTY": "FINNIFTY",
            "MIDCPNIFTY": "MIDCPNIFTY",
            "SENSEX": "SENSEX",
        }
        count = 0

        try:
            # Stream line-by-line to keep memory low
            # Force decode to str if bytes are returned
            def _lines():
                for raw in resp.iter_lines():
                    if isinstance(raw, bytes):
                        yield raw.decode("utf-8", errors="replace")
                    else:
                        yield raw

            lines_iter = _lines()
            header_line = next(lines_iter)
            # Parse header with proper CSV handling
            header = next(csv.reader([header_line]))
            col_map = {name.strip(): i for i, name in enumerate(header)}

            idx_sec = col_map.get("SEM_SMST_SECURITY_ID", -1)
            idx_inst = col_map.get("SEM_INSTRUMENT_NAME", -1)
            idx_stk = col_map.get("SEM_STRIKE_PRICE", -1)
            idx_exp = col_map.get("SEM_EXPIRY_DATE", -1)
            idx_opt = col_map.get("SEM_OPTION_TYPE", -1)
            idx_exch = col_map.get("SEM_EXM_EXCH_ID", -1)
            idx_lot = col_map.get("SEM_LOT_UNITS", -1)
            idx_tsym = col_map.get("SEM_TRADING_SYMBOL", -1)

            max_idx = max(idx_sec, idx_inst, idx_stk, idx_exp, idx_opt, idx_tsym)

            for line_text in lines_iter:
                if not line_text or not line_text.strip():
                    continue
                try:
                    row = next(csv.reader([line_text]))
                except Exception:  # nosec B112 — skip malformed CSV rows
                    continue
                if len(row) <= max_idx:
                    continue

                inst_name = row[idx_inst].strip() if idx_inst >= 0 else ""
                trading_sym = row[idx_tsym].strip() if idx_tsym >= 0 else ""
                sym_prefix = trading_sym.split("-")[0] if "-" in trading_sym else ""
                exch = row[idx_exch].strip() if idx_exch >= 0 else ""
                mcx = sym_prefix in MCX_OPTION_MULTIPLIER and exch == "MCX"
                # MCX futures: the price a commodity option is struck against
                # (e.g. "CRUDEOIL-19Nov2026-FUT").
                if mcx and inst_name == "FUTCOM":
                    fut_id = row[idx_sec].strip() if idx_sec >= 0 else ""
                    fut_exp = (row[idx_exp].strip() if idx_exp >= 0 else "").split(" ")[0]
                    if fut_id and fut_exp:
                        futures.setdefault(sym_prefix, {})[fut_exp] = fut_id
                    continue
                # NSE stock options (Phil, 2026-10-16: "add all F&O stocks"). BSE
                # lists the same names; only NSE's are traded here.
                stock = inst_name == "OPTSTK" and exch == "NSE"
                if not ((inst_name == "OPTIDX" and not mcx) or (inst_name == "OPTFUT" and mcx) or stock):
                    continue

                # Extract symbol from SEM_TRADING_SYMBOL (e.g., "NIFTY-Mar2026-24000-CE",
                # "CRUDEOIL-17Nov2026-7900-CE"). A stock's name may carry its own
                # hyphen ("BAJAJ-AUTO-Oct2026-12600-PE"), so it is everything
                # before the last three parts.
                if stock:
                    symbol = trading_sym.rsplit("-", 3)[0] if trading_sym.count("-") >= 3 else ""
                else:
                    symbol = sym_prefix if mcx else supported_prefixes.get(sym_prefix, "")
                if not symbol:
                    continue
                if stock:
                    stocks.add(symbol)

                # Only NSE for most, BSE for SENSEX, MCX for the commodities
                if not mcx and not stock:
                    if symbol == "SENSEX" and exch != "BSE":
                        continue
                    if symbol != "SENSEX" and exch != "NSE":
                        continue

                sec_id = row[idx_sec].strip() if idx_sec >= 0 else ""
                strike_raw = row[idx_stk].strip() if idx_stk >= 0 else ""
                expiry_raw = row[idx_exp].strip() if idx_exp >= 0 else ""
                opt_type = row[idx_opt].strip() if idx_opt >= 0 else ""
                lot_raw = row[idx_lot].strip() if idx_lot >= 0 else ""

                if not sec_id or not strike_raw or not opt_type:
                    continue

                # Normalize strike: 24350.00000 -> "24350", 147.50000 -> "147.5"
                try:
                    strike_key = strike_text(strike_raw)
                except ValueError:
                    continue

                # Normalize expiry: extract date part from "YYYY-MM-DD HH:MM:SS"
                expiry = expiry_raw.strip().split(" ")[0] if " " in expiry_raw else expiry_raw.strip()

                key = f"{symbol}_{strike_key}_{expiry}_{opt_type}"
                options[key] = sec_id

                # Lot size (convert "25.0" → 25). An MCX row says 1 (Dhan counts
                # MCX in lots); its contract size is what a premium is worth.
                try:
                    lot_val = MCX_OPTION_MULTIPLIER[symbol] if mcx else int(float(lot_raw))
                    lots[f"{symbol}_{expiry}"] = lot_val
                except:
                    pass

                # Expiry tracking
                if symbol not in expiries:
                    expiries[symbol] = set()
                expiries[symbol].add(expiry)

                count += 1

        except StopIteration:
            pass
        except Exception as e:
            print(f"[SCRIP] Parse error: {e}")

        # Convert sets → sorted lists for JSON
        expiries_serial = {k: sorted(list(v)) for k, v in expiries.items()}

        cls._options_cache = options
        cls._expiry_cache = expiries_serial
        cls._lot_cache = lots
        cls._futures_cache = futures
        cls._stock_cache = stocks
        cls._loaded_date = today
        cls._loading = False

        # Save to disk cache
        try:
            with open(cache_file, "w") as f:
                json.dump(
                    {
                        "options": options,
                        "expiries": expiries_serial,
                        "lots": lots,
                        "futures": futures,
                        "stocks": sorted(stocks),
                    },
                    f,
                )
            print(f"[SCRIP] ✅ Cached {count} option contracts for {list(expiries_serial.keys())}")
        except Exception as e:
            print(f"[SCRIP] Cache write error: {e}")

        # Clean up old cache files
        try:
            for old_file in Path(SCRIP_CACHE_DIR).glob("options_*.json"):
                if old_file.name != os.path.basename(cache_file):
                    old_file.unlink()
        except:
            pass

        return count > 0

    @classmethod
    def strike_key(cls, strike) -> str:
        """The strike spelled the way the cache spells it.

        The cache is built with `strike_text` above, so 24350 is stored
        as "24350". A caller holding a FLOAT strike asked for "24350.0" and
        missed every time -- and every Fib Boundary fill holds a float, because
        `atm_strike` multiplies. The ".0" fallback below only ever rescued an
        int caller; a float one had no way through, so its legs could not be
        priced live and the ladder could not be killed at all.
        """
        try:
            return strike_text(strike)
        except (TypeError, ValueError):
            return str(strike)

    @classmethod
    def lookup(cls, symbol: str, strike, expiry: str, option_type: str) -> str:
        """Look up security ID for a specific option contract."""
        cls.ensure_loaded()
        strike_key = cls.strike_key(strike)
        key = f"{symbol}_{strike_key}_{expiry}_{option_type}"
        sec_id = cls._options_cache.get(key, "")
        if not sec_id:
            # Try with trailing .0 in strike (some scrip masters store decimals)
            alt_key = f"{symbol}_{strike_key}.0_{expiry}_{option_type}"
            sec_id = cls._options_cache.get(alt_key, "")
        if not sec_id:
            print(f"[SCRIP] ⚠ Security ID not found: {key}")
        return sec_id

    @classmethod
    def get_nearest_expiry(cls, symbol: str, from_date: str = None) -> str:
        """Get nearest weekly expiry for a symbol (>= today)."""
        cls.ensure_loaded()
        expiries = cls._expiry_cache.get(symbol, [])
        ref_date = from_date or datetime.now().strftime("%Y-%m-%d")
        future = [e for e in expiries if e >= ref_date]
        return future[0] if future else ""

    @classmethod
    def resolve_expiry(cls, symbol: str, selection: str = None, from_date: str = None) -> str:
        """Resolve UI expiry selection to an actual expiry date."""
        cls.ensure_loaded()
        expiries = sorted(cls._expiry_cache.get(symbol, []))
        if not expiries:
            return ""

        ref_date = from_date or datetime.now().strftime("%Y-%m-%d")
        future = [expiry for expiry in expiries if expiry >= ref_date]
        if not future:
            return ""

        selection = (selection or "current_week").strip()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", selection):
            if selection in future:
                return selection
            return future[0]

        if selection in ("current_week", "next_week"):
            idx = 0 if selection == "current_week" else 1
            return future[idx] if idx < len(future) else future[-1]

        # Monthly expiries are the last available expiry in each month bucket.
        monthlies = []
        seen_months = set()
        for expiry in reversed(future):
            month_key = expiry[:7]
            if month_key in seen_months:
                continue
            seen_months.add(month_key)
            monthlies.append(expiry)
        monthlies.reverse()
        if not monthlies:
            return future[0]

        if selection in ("current_month", "next_month"):
            idx = 0 if selection == "current_month" else 1
            return monthlies[idx] if idx < len(monthlies) else monthlies[-1]

        return future[0]

    @classmethod
    def stock_underlyings(cls) -> list:
        """The NSE F&O stocks with listed options, A to Z."""
        cls.ensure_loaded()
        return sorted(cls._stock_cache)

    @classmethod
    def mcx_underlying_for(cls, security_id) -> str:
        """The commodity an MCX option's security id belongs to ('' if none of ours)."""
        cls.ensure_loaded()
        stamp = (cls._loaded_date, len(cls._options_cache))
        if getattr(cls, "_mcx_by_id_stamp", None) != stamp:
            cls._mcx_by_id = {
                str(sid): key.rsplit("_", 3)[0]
                for key, sid in cls._options_cache.items()
                if key.rsplit("_", 3)[0] in MCX_OPTION_MULTIPLIER
            }
            cls._mcx_by_id_stamp = stamp
        return cls._mcx_by_id.get(str(security_id), "")

    @classmethod
    def mcx_future_for(cls, symbol: str, option_expiry: str) -> str:
        """The futures contract an MCX option is struck against: the first
        expiring on or after it (crude's 17-Nov options -> the 19-Nov future)."""
        cls.ensure_loaded()
        listed = sorted((cls._futures_cache.get(str(symbol).upper()) or {}).items())
        for expiry, sec_id in listed:
            if expiry >= str(option_expiry):
                return sec_id
        return listed[-1][1] if listed else ""

    @classmethod
    def get_expiries(cls, symbol: str) -> list:
        """Get all available expiry dates for a symbol."""
        cls.ensure_loaded()
        return cls._expiry_cache.get(symbol, [])

    @classmethod
    def get_strikes(cls, symbol: str, expiry: str) -> list:
        """Every strike Dhan lists for this symbol and expiry, ascending."""
        cls.ensure_loaded()
        prefix = f"{symbol}_"
        suffixes = (f"_{expiry}_CE", f"_{expiry}_PE")
        strikes = set()
        for key in cls._options_cache:
            if not key.startswith(prefix):
                continue
            for suffix in suffixes:
                if key.endswith(suffix):
                    try:
                        strikes.add(float(key[len(prefix) : -len(suffix)]))
                    except ValueError:
                        pass
                    break
        return sorted(strikes)

    @classmethod
    def get_strike_step(cls, symbol: str, expiry: str) -> float:
        """The strike ladder gap, measured from the contracts Dhan actually lists.

        Measured rather than tabulated, so a new index needs no code change and
        an exchange changing its ladder cannot leave a stale constant behind.
        The ladder thins out at the wings (a 50-point chain near the money often
        goes to 100 far from it), so the most common gap is the step -- not the
        smallest, which one stray half-strike would corrupt.

        Raises when the chain is too thin to measure.  A guessed strike step
        silently selects the wrong contract, so refusing is the safer failure.
        """
        strikes = cls.get_strikes(symbol, expiry)
        if len(strikes) < 3:
            raise ValueError(
                f"Cannot measure a strike step for {symbol} {expiry}: Dhan lists "
                f"{len(strikes)} strike(s). Check the symbol and that the scrip master loaded."
            )
        gaps = [round(later - earlier, 4) for earlier, later in zip(strikes, strikes[1:]) if later > earlier]
        if not gaps:
            raise ValueError(f"Cannot measure a strike step for {symbol} {expiry}: no positive gaps")
        return float(Counter(gaps).most_common(1)[0][0])

    @classmethod
    def get_lot_size(cls, symbol: str, expiry: str) -> int:
        """Lot size from the scrip master, or 0 when Dhan does not say.

        0 means "unknown" and callers must fall back to the effective-dated
        table in engine/backtest.py, which is what they already do.

        This used to answer a miss with a flat constant per symbol.  Those
        constants had gone stale without anything noticing -- against the live
        chain they claimed FINNIFTY was 65 (it is 60) and MIDCPNIFTY 50 (it is
        120).  A wrong lot size does not fail: it sizes every order and prices
        every backtest wrongly while looking entirely reasonable.  Saying
        nothing is far safer than saying something wrong.
        """
        cls.ensure_loaded()
        lot = cls._lot_cache.get(f"{symbol}_{expiry}", 0)
        if lot > 0:
            return lot
        print(f"[SCRIP] ⚠ No lot size for {symbol} {expiry} — caller must use the dated table")
        return 0

    @classmethod
    def normalize_equity_symbol(cls, symbol: str) -> str:
        """Normalize frontend aliases to Dhan/NSE equity trading symbols."""
        key = str(symbol or "").strip().upper()
        aliases = {
            "M_M": "M&M",
            "MM": "M&M",
            "BAJAJAUTO": "BAJAJ-AUTO",
        }
        return aliases.get(key, key)

    @classmethod
    def ensure_equities_loaded(cls) -> bool:
        """Ensure NSE equity security IDs are loaded from Dhan scrip master."""
        today = datetime.now().strftime("%Y-%m-%d")
        if cls._equity_loaded_date == today:
            return bool(cls._equity_cache)

        cache_file = os.path.join(SCRIP_CACHE_DIR, f"equities_{today}.json")
        if os.path.exists(cache_file):
            try:
                with open(cache_file) as f:
                    data = json.load(f)
                equities = data.get("equities", {})
                if isinstance(equities, dict) and equities:
                    cls._equity_cache = equities
                    cls._equity_loaded_date = today
                    print(f"[SCRIP] ✅ Loaded {len(cls._equity_cache)} NSE equities from disk cache")
                    return True
            except Exception as e:
                print(f"[SCRIP] Equity cache read error: {e}")

        return cls._download_and_filter_equities(cache_file, today)

    @classmethod
    def _download_and_filter_equities(cls, cache_file: str, today: str) -> bool:
        """Download scrip master CSV and extract NSE EQ equity instruments."""
        if cls._equity_loading:
            print("[SCRIP] Equity download already in progress...")
            return False
        cls._equity_loading = True

        print("[SCRIP] 📥 Downloading Dhan scrip master for NSE equities...")
        os.makedirs(SCRIP_CACHE_DIR, exist_ok=True)

        try:
            resp = _http_session.get(SCRIP_MASTER_URL, stream=True, timeout=180)
            resp.raise_for_status()
        except Exception as e:
            print(f"[SCRIP] ❌ Equity download failed: {e}")
            cls._equity_loading = False
            return False

        equities: Dict[str, dict] = {}
        try:

            def _lines():
                for raw in resp.iter_lines():
                    if isinstance(raw, bytes):
                        yield raw.decode("utf-8", errors="replace")
                    else:
                        yield raw

            lines_iter = _lines()
            header_line = next(lines_iter)
            header = next(csv.reader([header_line]))
            col_map = {name.strip(): i for i, name in enumerate(header)}

            idx_sec = col_map.get("SEM_SMST_SECURITY_ID", -1)
            idx_inst = col_map.get("SEM_INSTRUMENT_NAME", -1)
            idx_exch = col_map.get("SEM_EXM_EXCH_ID", -1)
            idx_tsym = col_map.get("SEM_TRADING_SYMBOL", -1)
            idx_custom = col_map.get("SEM_CUSTOM_SYMBOL", -1)
            idx_series = col_map.get("SEM_SERIES", -1)
            max_idx = max(idx_sec, idx_inst, idx_exch, idx_tsym)

            for line_text in lines_iter:
                if not line_text or not line_text.strip():
                    continue
                try:
                    row = next(csv.reader([line_text]))
                except Exception:  # nosec B112 - skip malformed CSV rows
                    continue
                if len(row) <= max_idx:
                    continue

                exch = row[idx_exch].strip().upper() if idx_exch >= 0 else ""
                if exch != "NSE":
                    continue

                inst_name = row[idx_inst].strip().upper() if idx_inst >= 0 else ""
                series = row[idx_series].strip().upper() if idx_series >= 0 and len(row) > idx_series else ""
                if series and series != "EQ":
                    continue
                if inst_name not in ("EQUITY", "EQ") and series != "EQ":
                    continue

                sec_id = row[idx_sec].strip() if idx_sec >= 0 else ""
                trading_sym = row[idx_tsym].strip().upper() if idx_tsym >= 0 else ""
                if not sec_id or not trading_sym:
                    continue

                custom_name = row[idx_custom].strip() if idx_custom >= 0 and len(row) > idx_custom else trading_sym
                equities[trading_sym] = {
                    "security_id": sec_id,
                    "trading_symbol": trading_sym,
                    "name": custom_name or trading_sym,
                    "exchange_segment": "NSE_EQ",
                    "instrument_type": "EQUITY",
                }
        except StopIteration:
            pass
        except Exception as e:
            print(f"[SCRIP] Equity parse error: {e}")
        finally:
            cls._equity_loading = False

        cls._equity_cache = equities
        cls._equity_loaded_date = today

        try:
            with open(cache_file, "w") as f:
                json.dump({"equities": equities}, f)
            print(f"[SCRIP] ✅ Cached {len(equities)} NSE equity instruments")
        except Exception as e:
            print(f"[SCRIP] Equity cache write error: {e}")

        try:
            for old_file in Path(SCRIP_CACHE_DIR).glob("equities_*.json"):
                if old_file.name != f"equities_{today}.json":
                    old_file.unlink()
        except Exception:
            pass

        return bool(equities)

    @classmethod
    def lookup_equity(cls, symbol: str) -> dict:
        """Look up NSE equity metadata by trading symbol."""
        cls.ensure_equities_loaded()
        key = cls.normalize_equity_symbol(symbol)
        return cls._equity_cache.get(key, {})

    @classmethod
    def get_equities(cls, symbols: list[str]) -> Dict[str, dict]:
        """Return equity metadata for a list of trading symbols."""
        cls.ensure_equities_loaded()
        return {cls.normalize_equity_symbol(sym): cls.lookup_equity(sym) for sym in symbols}

    @classmethod
    def instrument_to_symbol(cls, instrument_id: str) -> str:
        """Convert frontend instrument ID to underlying symbol."""
        return UNDERLYING_MAP.get(instrument_id, "NIFTY")


class DhanClient:
    def __init__(
        self,
        client_id: str = None,
        access_token: str = None,
        pin: str = None,
        totp_secret: str = None,
        token_update_cb: Optional[Callable[[str], None]] = None,
    ):
        self.client_id = client_id or config.DHAN_CLIENT_ID
        self._fixed_token = access_token  # None means "use config dynamically"
        self._pin = str(pin or "").strip()
        self._totp_secret = str(totp_secret or "").strip()
        self._token_update_cb = token_update_cb
        self._allow_token_refresh = access_token is None or bool(self._pin and self._totp_secret)
        self.base_url = config.DHAN_BASE_URL
        self.data_url = config.DHAN_DATA_URL

    @property
    def access_token(self) -> str:
        """Always return the current token from config (updated by token_manager)."""
        return self._fixed_token or config.DHAN_ACCESS_TOKEN

    @property
    def headers(self) -> dict:
        """Build headers dynamically so token changes are always picked up."""
        return {
            "access-token": self.access_token,
            "client-id": self.client_id,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    @property
    def auto_refresh_ready(self) -> bool:
        return bool(self.client_id and self._pin and self._totp_secret)

    def _persist_refreshed_token(self, access_token: str) -> None:
        token = str(access_token or "").strip()
        if not token:
            return
        self._fixed_token = token
        if not self._token_update_cb:
            return
        try:
            self._token_update_cb(token)
        except Exception as exc:
            _dhan_log.warning("[DHAN] Failed to persist refreshed user token: %s", exc)

    def refresh_access_token(self, *, force: bool = False) -> str | None:
        """Refresh the broker access token and return the new token on success."""
        if self._fixed_token is None:
            if _try_refresh_token(force=force):
                return config.DHAN_ACCESS_TOKEN
            return None

        refresh_key = f"user:{self.client_id or 'unknown'}"
        if not _reserve_refresh_slot(refresh_key, force=force):
            return None

        try:
            if self.auto_refresh_ready:
                from token_manager import generate_access_token

                result = generate_access_token(self.client_id, self._pin, self._totp_secret)
            elif force and self.client_id and self._fixed_token:
                from token_manager import renew_access_token

                result = renew_access_token(self.client_id, self._fixed_token)
            else:
                return None
        except Exception as exc:
            _dhan_log.error("[DHAN] User token refresh error: %s", exc)
            return None

        if result and result.get("success") and result.get("accessToken"):
            new_token = str(result["accessToken"]).strip()
            self._persist_refreshed_token(new_token)
            _dhan_log.info("[DHAN] Refreshed fixed user token")
            return new_token

        error = (result or {}).get("error", "unknown token refresh error")
        _dhan_log.warning("[DHAN] User token refresh failed: %s", error)
        return None

    def _cache_key(self, scope: str) -> str:
        """Partition cache entries by broker account to avoid cross-user bleed-through."""
        return f"{scope}:{self.client_id or 'unknown'}"

    def _is_configured(self) -> bool:
        return (
            self.client_id != "YOUR_CLIENT_ID_HERE"
            and self.access_token != "YOUR_ACCESS_TOKEN_HERE"
            and self.access_token != "PASTE_YOUR_NEW_TOKEN_HERE"
            and len(self.access_token) > 20
        )

    # ──────────────────────────────────────────────────────────
    # Historical Data
    # ──────────────────────────────────────────────────────────
    def get_historical_data(
        self,
        security_id: str,
        exchange_segment: str,  # IDX_I, NSE_EQ, BSE_EQ, NSE_FNO
        instrument_type: str,  # INDEX, EQUITY, FUTIDX, OPTIDX
        expiry_code: int = 0,  # 0=current week, 1=next week, 2=next month
        from_date: str = None,
        to_date: str = None,
        candle_type: str = "1",  # Supported: 1, 5, 15, 25, 60 (minutes), D (daily) - NO 3 or 30!
    ) -> pd.DataFrame:
        """
        Fetch OHLCV candles from Dhan Charts API v2

        Supported candle intervals:
        - Intraday: 1, 5, 15, 25, 60 minutes
        - Daily: D

        Note: 3-minute and 30-minute candles are NOT supported by Dhan API!
        """

        if not self._is_configured():
            raise ConnectionError("Dhan credentials not set. Edit config.py with your client_id and access_token.")

        # Validate candle_type
        valid_intervals = ["1", "5", "15", "25", "60", "D"]
        if candle_type not in valid_intervals:
            raise ValueError(
                f"Invalid candle_type '{candle_type}'. Dhan API only supports: {', '.join(valid_intervals)}"
            )

        if not from_date:
            from_date = (datetime.now() - timedelta(days=365)).strftime("%Y-%m-%d")
        if not to_date:
            to_date = datetime.now().strftime("%Y-%m-%d")

        print(
            f"[DHAN] Fetching: secId={security_id}, seg={exchange_segment}, "
            f"type={instrument_type}, candle={candle_type}, {from_date} → {to_date}"
        )

        if candle_type == "D":
            # ── Daily / Historical candles ──
            endpoint = f"{self.data_url}/charts/historical"
            payload = {
                "securityId": str(security_id),
                "exchangeSegment": exchange_segment,
                "instrument": instrument_type,
                "expiryCode": expiry_code,
                "fromDate": from_date,
                "toDate": to_date,
            }
        else:
            # ── Intraday candles (1m, 5m, 15m, 25m, 60m) ──
            endpoint = f"{self.data_url}/charts/intraday"
            payload = {
                "securityId": str(security_id),
                "exchangeSegment": exchange_segment,
                "instrument": instrument_type,
                "interval": str(candle_type),
                "fromDate": from_date,
                "toDate": to_date,
            }

        import logging as _log

        _dlog = _log.getLogger("philforge.dhan")
        _safe = {
            k: v for k, v in payload.items() if k not in ("access-token", "accessToken", "token", "password", "secret")
        }
        _dlog.debug(f"[DHAN] POST {endpoint} payload_keys={list(_safe.keys())}")

        # The cache first, breaker second: a fresh answer (≤8s) is served even
        # while the breaker is open, so a burst of 429s no longer blinds every
        # strategy at once.
        cache_key = (endpoint, tuple(sorted((k, str(v)) for k, v in payload.items())))
        cached = _candles_cache_get(cache_key)
        if cached is not None:
            return cached
        if not _circuit_breaker.call_allowed():
            raise Exception("Dhan API circuit breaker is OPEN — skipping candle fetch")
        _throttle_charts()
        try:
            resp = _request_with_retry(
                "POST",
                endpoint,
                headers=self.headers,
                json=payload,
                timeout=30,
                allow_token_refresh=self._allow_token_refresh,
                refresh_token_func=self.refresh_access_token,
            )
        except Exception as e:
            _circuit_breaker.record_failure()
            raise
        if resp.status_code != 200:
            error_text = resp.text[:500]
            # Only an outage or a rate limit opens the breaker. A 400 is THIS
            # request refused (DH-905/DH-907), not Dhan being down: on
            # 2026-10-23 one campaign's refused poll every 20s held it open and
            # blinded every chart on the site.
            if resp.status_code == 429 or resp.status_code >= 500:
                _circuit_breaker.record_failure()
            _dhan_log.warning(f"[DHAN] POST {endpoint} status={resp.status_code} err={error_text}")
            if _is_no_data_access_response(resp):
                # Still refused after the fresh token _request_with_retry
                # fetched (or within half an hour of one): say so plainly,
                # once an hour, instead of letting engines die one by one.
                _notify_token_event(
                    False,
                    "Dhan refuses chart data on the current token (DH-902), so no engine can load "
                    "candles. A fresh token did not cure it: check Data APIs on DhanHQ, or set a "
                    "token generated there.",
                )
            raise Exception(f"Dhan API error {resp.status_code}: {error_text}")
        _circuit_breaker.record_success()

        data = resp.json()

        # Dhan v2 returns data directly as arrays (not wrapped in "data" key always)
        # Handle both formats
        if "open" in data:
            ohlcv = data
        elif "data" in data:
            ohlcv = data["data"]
        else:
            raise Exception(f"Unexpected Dhan response format: {list(data.keys())}")

        # Handle timestamp format — could be epoch seconds or milliseconds
        timestamps = ohlcv.get("start_Time", ohlcv.get("timestamp", ohlcv.get("start_time", [])))
        if not timestamps:
            # An EMPTY series is not a missing field, and saying so sent a
            # SENSEX backtest hunting for a parser bug when the real answer was
            # that a BSE security id had been asked for under NSE_FNO
            # (Phil, 2026-08-19). Name the request that came back empty.
            if any(key in ohlcv for key in ("start_Time", "timestamp", "start_time")):
                raise Exception(
                    f"Dhan returned no candles for security {security_id} in {exchange_segment} "
                    f"({instrument_type}) {from_date} → {to_date}. Check the exchange segment for this contract."
                )
            raise Exception(f"No timestamp field found in response. Keys: {list(ohlcv.keys())}")

        # Auto-detect epoch format (seconds vs milliseconds)
        first_ts = timestamps[0] if timestamps else 0
        unit = "ms" if first_ts > 1e12 else "s"

        df = pd.DataFrame(
            {
                "timestamp": pd.to_datetime(timestamps, unit=unit) + pd.Timedelta(hours=5, minutes=30),
                "open": [float(x) for x in ohlcv["open"]],
                "high": [float(x) for x in ohlcv["high"]],
                "low": [float(x) for x in ohlcv["low"]],
                "close": [float(x) for x in ohlcv["close"]],
                "volume": [int(x) for x in ohlcv.get("volume", [0] * len(ohlcv["open"]))],
            }
        )
        df.set_index("timestamp", inplace=True)
        df.sort_index(inplace=True)

        print(f"[DHAN] ✅ Got {len(df)} candles: {df.index[0]} → {df.index[-1]}")
        _candles_cache_put(cache_key, df)
        return df

    def get_rolling_option_data(
        self,
        security_id: str,
        exchange_segment: str,
        instrument_type: str,
        expiry_flag: str,
        expiry_code: int,
        strike: str,
        option_type: str,
        from_date: str,
        to_date: str,
        interval: str = "1",
        required_data: list[str] | None = None,
    ) -> pd.DataFrame:
        """
        Fetch rolling historical option candles for expired/current contracts.

        Dhan supports this on /v2/charts/rollingoption using strike aliases like
        ATM, ATM+1, ATM-1 and option side CALL / PUT.
        """
        if not self._is_configured():
            raise ConnectionError("Dhan credentials not set. Edit config.py with your client_id and access_token.")

        valid_intervals = ["1", "5", "15", "25", "60"]
        if str(interval) not in valid_intervals:
            raise ValueError(
                f"Invalid rolling option interval '{interval}'. Dhan API only supports: {', '.join(valid_intervals)}"
            )

        payload = {
            "securityId": str(security_id),
            "exchangeSegment": exchange_segment,
            "instrument": instrument_type,
            "expiryFlag": str(expiry_flag or "WEEK").upper(),
            "expiryCode": int(expiry_code),
            "strike": str(strike),
            "drvOptionType": "CALL" if str(option_type).upper() in ("CALL", "CE") else "PUT",
            "requiredData": required_data or ["open", "high", "low", "close", "volume", "strike", "spot"],
            "fromDate": from_date,
            "toDate": to_date,
            "interval": str(interval),
        }

        endpoint = f"{self.base_url}/v2/charts/rollingoption"
        print(
            f"[DHAN] RollingOption: secId={security_id}, seg={exchange_segment}, type={instrument_type}, "
            f"expiry={payload['expiryFlag']}:{payload['expiryCode']}, strike={strike}, opt={payload['drvOptionType']}, "
            f"interval={interval}, {from_date} → {to_date}"
        )

        if not _circuit_breaker.call_allowed():
            raise Exception("Dhan API circuit breaker is OPEN — skipping rolling option fetch")
        _throttle_charts()
        try:
            resp = _request_with_retry(
                "POST",
                endpoint,
                headers=self.headers,
                json=payload,
                timeout=30,
                allow_token_refresh=self._allow_token_refresh,
                refresh_token_func=self.refresh_access_token,
            )
        except Exception:
            _circuit_breaker.record_failure()
            raise
        if resp.status_code != 200:
            if resp.status_code == 429 or resp.status_code >= 500:  # see get_historical_data
                _circuit_breaker.record_failure()
            raise Exception(f"Dhan rolling option API error {resp.status_code}: {resp.text[:500]}")
        _circuit_breaker.record_success()

        body = resp.json()
        data = body.get("data", body)
        leg_key = "ce" if payload["drvOptionType"] == "CALL" else "pe"
        series = data.get(leg_key)
        if not isinstance(series, dict) or not series.get("timestamp"):
            return pd.DataFrame()

        timestamps = series.get("timestamp", [])
        first_ts = timestamps[0] if timestamps else 0
        unit = "ms" if first_ts > 1e12 else "s"

        frame = {
            "timestamp": pd.to_datetime(timestamps, unit=unit) + pd.Timedelta(hours=5, minutes=30),
        }
        # THE ARRAYS DO NOT ALL COME BACK THE SAME LENGTH. Dhan answers fields
        # nobody asked for (oi, iv) as [] next to 375 timestamps, and a table
        # built from both raised "All arrays must be of the same length" -- on
        # every closed-trade chart, 2026-09-19. A field is read by position
        # against the timestamps, as options/dhan_premiums.py always has: an
        # empty one is left out, a short one is padded blank, a long one cut.
        count = len(timestamps)
        uneven = {}

        def _aligned(field, cast, blank):
            values = series.get(field)
            if not isinstance(values, list) or not values:
                return None
            if len(values) != count:
                uneven[field] = len(values)
                values = (values + [None] * count)[:count]
            return [cast(x) if x is not None else blank for x in values]

        for field in ("open", "high", "low", "close", "iv", "spot", "strike"):
            column = _aligned(field, float, float("nan"))
            if column is not None:
                frame[field] = column
        for field in ("volume", "oi"):
            column = _aligned(field, int, 0)
            if column is not None:
                frame[field] = column
        if uneven:
            print(f"[DHAN] RollingOption: {count} timestamps, uneven fields read by position: {uneven}")

        df = pd.DataFrame(frame)
        df.set_index("timestamp", inplace=True)
        df.sort_index(inplace=True)
        return df

    def get_nifty_daily(self, from_date: str, to_date: str) -> pd.DataFrame:
        """Convenience: NIFTY daily OHLCV — uses security_id=13 for NIFTY 50"""
        return self.get_historical_data(
            security_id="13",
            exchange_segment="IDX_I",
            instrument_type="INDEX",
            from_date=from_date,
            to_date=to_date,
            candle_type="D",
        )

    def get_nifty_intraday(self, from_date: str, to_date: str, interval: str = "5") -> pd.DataFrame:
        """Convenience: NIFTY 5-min intraday candles"""
        return self.get_historical_data(
            security_id="13",
            exchange_segment="IDX_I",
            instrument_type="INDEX",
            from_date=from_date,
            to_date=to_date,
            candle_type=interval,
        )

    # ──────────────────────────────────────────────────────────
    # Order Management
    # ──────────────────────────────────────────────────────────
    @staticmethod
    def _mcx_order_terms(commodity: str, quantity) -> tuple[int, float]:
        """(lots, tick) for an MCX order -- refused outright for a contract
        whose size is not known, rather than sent in the wrong count."""
        if not is_mcx_underlying(commodity):
            raise ValueError("Unknown MCX contract: its lot size is not known here, so no order was sent.")
        return mcx_lots(commodity, quantity), option_tick_size(commodity)

    @staticmethod
    def _rows_already_units(rows):
        """Mark MCX rows that already count units, so no later step converts them."""
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and str(row.get("exchangeSegment") or "").upper() == "MCX_COMM":
                row["_qty_in_units"] = True
        return rows

    @staticmethod
    def _rows_in_units(rows):
        """Dhan's MCX rows count lots; the engines count units (see mcx_lots)."""
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or str(row.get("exchangeSegment") or "").upper() != "MCX_COMM":
                continue
            size = MCX_OPTION_MULTIPLIER.get(ScripMaster.mcx_underlying_for(row.get("securityId")), 0)
            if not size:
                try:
                    size = int(float(row.get("multiplier") or 0))
                except (TypeError, ValueError):
                    size = 0
            mcx_row_to_units(row, size)
        return rows

    def place_order(
        self,
        security_id: str,
        exchange_segment: str,
        transaction_type: str,  # BUY or SELL
        quantity: int,
        order_type: str = "MARKET",
        product_type: str = "INTRADAY",
        price: float = 0,
        trigger_price: float = 0,
        validity: str = "DAY",
        tag: str = "PhilForge",
        disclosed_quantity: int = 0,
        after_market_order: bool = False,
        amo_time: str = "",
        bo_profit_value: float = 0,
        bo_stop_loss_value: float = 0,
        slice_order: bool = False,
    ) -> dict:
        """Place an order via Dhan API"""
        if not self._is_configured():
            raise ConnectionError("Dhan credentials not set. Edit config.py first.")
        tick = 0.05
        if exchange_segment == "MCX_COMM":
            quantity, tick = self._mcx_order_terms(ScripMaster.mcx_underlying_for(security_id), quantity)

        payload = {
            "dhanClientId": self.client_id,
            "transactionType": transaction_type,
            "exchangeSegment": exchange_segment,
            "productType": product_type,
            "orderType": _dhan_order_type(order_type),
            "validity": validity,
            "securityId": str(security_id),
            "quantity": int(quantity),
            "price": round_to_tick(float(price), tick) if price else 0.0,
            "triggerPrice": round_to_tick(float(trigger_price), tick) if trigger_price else 0.0,
            "correlationId": (tag or "")[:25],
        }
        if disclosed_quantity:
            payload["disclosedQuantity"] = int(disclosed_quantity)
        if after_market_order:
            payload["afterMarketOrder"] = True
            if amo_time:
                payload["amoTime"] = amo_time
        if bo_profit_value:
            payload["boProfitValue"] = round_to_tick(float(bo_profit_value))
        if bo_stop_loss_value:
            payload["boStopLossValue"] = round_to_tick(float(bo_stop_loss_value))
        _dhan_log.info(
            "[DHAN] Submitting order side=%s exchange=%s type=%s product=%s slicing=%s",
            transaction_type,
            exchange_segment,
            order_type,
            product_type,
            bool(slice_order),
        )

        # NO CIRCUIT BREAKER ON ORDERS. The breaker is for the chart API's
        # floods; on 2026-10-23 DH-905 chart refusals held it open and it
        # refused Scalp's exit SELLs while Dhan's order API was fine -- the
        # exits never reached the broker. An order is always sent, and an
        # order's failure never counts against the charts.
        endpoint = "/v2/orders/slicing" if slice_order else "/v2/orders"
        try:
            resp = _request_with_retry(
                "POST",
                f"{self.base_url}{endpoint}",
                headers=self.headers,
                json=payload,
                timeout=10,
                allow_token_refresh=self._allow_token_refresh,
                refresh_token_func=self.refresh_access_token,
                retry_safe=False,
            )
        except Exception as e:
            raise AmbiguousOrderSubmission(
                "Order submission was not confirmed by Dhan; reconcile the broker order book before retrying."
            ) from e
        if resp.status_code not in (200, 201):
            if resp.status_code in _RETRYABLE_STATUSES:
                raise AmbiguousOrderSubmission(
                    "Dhan returned a transient response after order submission; reconcile the broker order book before retrying."
                )
            _raise_dhan_order_error("Order placement", resp)
        return resp.json()

    def place_forever_order(
        self,
        security_id: str,
        exchange_segment: str,
        transaction_type: str,
        quantity: int,
        order_flag: str = "SINGLE",
        product_type: str = "CNC",
        order_type: str = "LIMIT",
        validity: str = "DAY",
        price: float = 0,
        trigger_price: float = 0,
        price1: float = 0,
        trigger_price1: float = 0,
        quantity1: int = 0,
        disclosed_quantity: int = 0,
        tag: str = "PhilForgeGTT",
    ) -> dict:
        """Place a Dhan Forever Order (GTT/GTC/VTT), including OCO orders."""
        if not self._is_configured():
            raise ConnectionError("Dhan credentials not set. Edit config.py first.")
        if exchange_segment == "MCX_COMM":
            raise ValueError("Forever orders are not sent for MCX contracts.")

        payload = {
            "dhanClientId": self.client_id,
            "correlationId": (tag or "PhilForgeGTT")[:30],
            "orderFlag": str(order_flag or "SINGLE").upper(),
            "transactionType": transaction_type,
            "exchangeSegment": exchange_segment,
            "productType": product_type,
            "orderType": _dhan_order_type(order_type),
            "validity": validity,
            "securityId": str(security_id),
            "quantity": int(quantity),
            "price": round_to_tick(float(price)) if price else 0.0,
            "triggerPrice": round_to_tick(float(trigger_price)) if trigger_price else 0.0,
        }
        if disclosed_quantity:
            payload["disclosedQuantity"] = int(disclosed_quantity)
        if payload["orderFlag"] == "OCO":
            payload["price1"] = round_to_tick(float(price1)) if price1 else 0.0
            payload["triggerPrice1"] = round_to_tick(float(trigger_price1)) if trigger_price1 else 0.0
            payload["quantity1"] = int(quantity1 or quantity)

        _dhan_log.info(
            "[DHAN] Submitting forever order side=%s exchange=%s type=%s product=%s flag=%s",
            transaction_type,
            exchange_segment,
            order_type,
            product_type,
            payload["orderFlag"],
        )
        resp = _request_with_retry(
            "POST",
            f"{self.base_url}/v2/forever/orders",
            headers=self.headers,
            json=payload,
            timeout=10,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
            retry_safe=False,
        )
        if resp.status_code not in (200, 201):
            _raise_dhan_order_error("Forever order placement", resp)
        return resp.json()

    def place_option_order(
        self,
        underlying: str,  # "NIFTY", "BANKNIFTY", etc.
        strike_price: int,
        option_type: str,  # CE or PE
        expiry: str,  # "2026-02-20"
        transaction_type: str,  # BUY or SELL
        quantity: int,
        order_type: str = "MARKET",
        product_type: str = "INTRADAY",
        price: float = 0,
        trigger_price: float = 0,
        tag: str = "PhilForge",
    ) -> dict:
        """
        Place an options order using real security_id from scrip master.
        Looks up the correct Dhan security ID for the specific
        strike + expiry + option_type contract.
        """
        # Look up real security_id from scrip master
        security_id = ScripMaster.lookup(underlying, strike_price, expiry, option_type)
        if not security_id:
            raise Exception(
                f"Cannot find security ID for {underlying} {strike_price}{option_type} "
                f"expiry {expiry}. Scrip master may not be loaded or contract doesn't exist."
            )

        _dhan_log.info("[DHAN] Resolved option contract for order submission")

        exchange_seg = option_exchange_segment(underlying)

        return self.place_order(
            security_id=security_id,
            exchange_segment=exchange_seg,
            transaction_type=transaction_type,
            quantity=quantity,
            order_type=order_type,
            product_type=product_type,
            price=price,
            trigger_price=trigger_price,
            tag=tag,
        )

    def place_sl_order(
        self,
        underlying: str,
        strike_price: int,
        option_type: str,
        expiry: str,
        transaction_type: str,  # opposite of entry: BUY→SELL, SELL→BUY
        quantity: int,
        trigger_price: float,
        price: float = 0,
        product_type: str = "INTRADAY",
        order_type: str = "SL",  # SL or SL-M
        tag: str = "PhilForge_SL",
    ) -> dict:
        """
        Place a stop-loss order for an option position.
        SL = Stop Loss Limit (needs both trigger and limit price)
        SL-M = Stop Loss Market (only trigger, market execution)
        """
        security_id = ScripMaster.lookup(underlying, strike_price, expiry, option_type)
        if not security_id:
            raise Exception(f"Cannot find security ID for SL order: {underlying} {strike_price}{option_type}")

        exchange_seg = option_exchange_segment(underlying)

        # A stop that executes at market carries no limit price. Compared on the
        # NORMALISED name so a caller using Dhan's own spelling is not missed.
        if _dhan_order_type(order_type) == "STOP_LOSS_MARKET":
            price = 0

        _dhan_log.info("[DHAN] Resolved option contract for stop-loss submission")

        return self.place_order(
            security_id=security_id,
            exchange_segment=exchange_seg,
            transaction_type=transaction_type,
            quantity=quantity,
            order_type=order_type,
            product_type=product_type,
            price=price,
            trigger_price=trigger_price,
            tag=tag,
        )

    def place_super_order(
        self,
        underlying: str,
        strike_price: int,
        option_type: str,
        expiry: str,
        transaction_type: str,
        quantity: int,
        target_price: float,
        stop_loss_price: float,
        order_type: str = "MARKET",
        product_type: str = "INTRADAY",
        price: float = 0,
        trailing_jump: float = 0,
        tag: str = "PhilForgeSO",
    ) -> dict:
        """Place a Dhan Super Order for an option contract."""
        security_id = ScripMaster.lookup(underlying, strike_price, expiry, option_type)
        if not security_id:
            raise Exception(
                f"Cannot find security ID for super order: {underlying} {strike_price}{option_type} expiry {expiry}"
            )

        exchange_seg = option_exchange_segment(underlying)
        tick = 0.05
        if exchange_seg == "MCX_COMM":
            quantity, tick = self._mcx_order_terms(underlying, quantity)
        payload = {
            "dhanClientId": self.client_id,
            "correlationId": (tag or "PhilForgeSO")[:30],
            "transactionType": transaction_type,
            "exchangeSegment": exchange_seg,
            "productType": product_type,
            "orderType": _dhan_order_type(order_type),
            "securityId": str(security_id),
            "quantity": int(quantity),
            "price": round_to_tick(float(price), tick) if price else 0.0,
            "targetPrice": round_to_tick(float(target_price), tick),
            "stopLossPrice": round_to_tick(float(stop_loss_price), tick),
            "trailingJump": round_to_tick(float(trailing_jump), tick) if trailing_jump else 0.0,
        }
        _dhan_log.info(
            "[DHAN] Submitting super order side=%s exchange=%s type=%s product=%s",
            transaction_type,
            exchange_seg,
            order_type,
            product_type,
        )

        resp = _request_with_retry(
            "POST",
            f"{self.base_url}/v2/super/orders",
            headers=self.headers,
            json=payload,
            timeout=10,
            max_retries=2,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
            retry_safe=False,
        )
        if resp.status_code not in (200, 201):
            body = resp.text or ""
            if resp.status_code == 400 and ("DH-905" in body or "Invalid IP" in body):
                raise Exception(
                    "Super order placement failed: broker rejected this server IP "
                    "(DH-905 Invalid IP). Whitelist the current production static IP with Dhan."
                )
            raise Exception(f"Super order placement failed {resp.status_code}: {body}")
        return resp.json()

    def modify_super_order(
        self,
        order_id: str,
        leg_name: str,
        *,
        order_type: str = None,
        quantity: int = None,
        price: float = None,
        target_price: float = None,
        stop_loss_price: float = None,
        trailing_jump: float = None,
        underlying: str = "",
    ) -> dict:
        """Modify a Dhan Super Order leg. `underlying` names an MCX order's
        commodity, so its quantity goes as lots and its prices on its tick."""
        payload = {
            "dhanClientId": self.client_id,
            "orderId": order_id,
            "legName": leg_name,
        }
        tick = option_tick_size(underlying)
        if order_type:
            payload["orderType"] = _dhan_order_type(order_type)
        if quantity is not None:
            if is_mcx_underlying(underlying):
                quantity, tick = self._mcx_order_terms(underlying, quantity)
            payload["quantity"] = int(quantity)
        if price is not None:
            payload["price"] = round_to_tick(float(price), tick) if price else 0.0
        if target_price is not None:
            payload["targetPrice"] = round_to_tick(float(target_price), tick) if target_price else 0.0
        if stop_loss_price is not None:
            payload["stopLossPrice"] = round_to_tick(float(stop_loss_price), tick) if stop_loss_price else 0.0
        if trailing_jump is not None:
            payload["trailingJump"] = round_to_tick(float(trailing_jump), tick) if trailing_jump else 0.0

        resp = _request_with_retry(
            "PUT",
            f"{self.base_url}/v2/super/orders/{order_id}",
            headers=self.headers,
            json=payload,
            timeout=10,
            max_retries=2,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
        )
        if resp.status_code not in (200, 201):
            raise Exception(f"Super order modify failed {resp.status_code}: {resp.text}")
        return resp.json()

    def cancel_super_order(self, order_id: str, leg_name: str = "ENTRY_LEG") -> dict:
        """Cancel a Dhan Super Order leg. ENTRY_LEG cancels the remaining super order."""
        resp = _request_with_retry(
            "DELETE",
            f"{self.base_url}/v2/super/orders/{order_id}/{leg_name}",
            headers=self.headers,
            timeout=10,
            max_retries=2,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
        )
        if resp.status_code not in (200, 202):
            try:
                data = resp.json()
            except Exception:
                data = {}
            error_message = str((data or {}).get("errorMessage", "") or resp.text)
            # Dhan returns 400 here if the order already traded before our
            # cancel reached the broker. Treat that as a terminal traded state,
            # not as a fatal cancel failure.
            if resp.status_code == 400 and "Order Has Traded" in error_message:
                return {
                    "orderId": order_id,
                    "orderStatus": "TRADED",
                    "errorMessage": error_message,
                    **(data if isinstance(data, dict) else {}),
                }
            raise Exception(f"Super order cancel failed {resp.status_code}: {resp.text}")
        try:
            return resp.json()
        except Exception:
            return {"orderId": order_id, "orderStatus": "CANCELLED"}

    def get_super_orders(self) -> list:
        """Fetch today's Dhan Super Order book."""
        resp = _request_with_retry(
            "GET",
            f"{self.base_url}/v2/super/orders",
            headers=self.headers,
            timeout=10,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
        )
        if resp.status_code != 200:
            raise Exception(f"Super order fetch failed {resp.status_code}: {resp.text}")
        data = resp.json()
        return self._rows_in_units(data) if isinstance(data, list) else []

    def get_forever_orders(self) -> list:
        """Fetch Dhan Forever/GTT orders."""
        resp = _request_with_retry(
            "GET",
            f"{self.base_url}/v2/forever/all",
            headers=self.headers,
            timeout=10,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
        )
        if resp.status_code != 200:
            # Some Dhan docs mention /forever/orders for retrieval; keep a
            # fallback so UI remains compatible if the broker route differs.
            resp = _request_with_retry(
                "GET",
                f"{self.base_url}/v2/forever/orders",
                headers=self.headers,
                timeout=10,
                allow_token_refresh=self._allow_token_refresh,
                refresh_token_func=self.refresh_access_token,
            )
        if resp.status_code != 200:
            raise Exception(f"Forever order fetch failed {resp.status_code}: {resp.text}")
        data = resp.json()
        return data if isinstance(data, list) else data.get("data", []) if isinstance(data, dict) else []

    def cancel_forever_order(self, order_id: str) -> dict:
        """Cancel a pending Dhan Forever/GTT order."""
        resp = _request_with_retry(
            "DELETE",
            f"{self.base_url}/v2/forever/orders/{order_id}",
            headers=self.headers,
            timeout=10,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
        )
        if resp.status_code not in (200, 202):
            raise Exception(f"Forever order cancel failed {resp.status_code}: {resp.text}")
        try:
            return resp.json()
        except Exception:
            return {"orderId": order_id, "orderStatus": "CANCELLED"}

    def get_order_book(self) -> list:
        """Get all orders for the day"""
        resp = _request_with_retry(
            "GET",
            f"{self.base_url}/v2/orders",
            headers=self.headers,
            timeout=10,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
        )
        if resp.status_code != 200:
            raise Exception(f"Order book failed: {resp.text}")
        data = resp.json()
        if isinstance(data, list):
            return self._rows_in_units(data)
        return self._rows_in_units(data.get("data", []) if isinstance(data, dict) else [])

    def get_trades(self, from_date: str = None, to_date: str = None) -> list:
        """Get all executed trades (trade book)

        Note: Dhan API may only support current day trades by default.
        For historical trades across multiple days, you may need to call this
        endpoint multiple times or check Dhan's reports/statements API.
        """
        if not self._is_configured():
            raise ConnectionError("Dhan credentials not configured")

        try:
            resp = _request_with_retry(
                "GET",
                f"{self.base_url}/v2/trades",
                headers=self.headers,
                timeout=10,
                allow_token_refresh=self._allow_token_refresh,
                refresh_token_func=self.refresh_access_token,
            )

            print(f"[DHAN] get_trades status: {resp.status_code}")

            if resp.status_code != 200:
                raise Exception(f"Trade book API returned {resp.status_code}: {resp.text[:200]}")

            data = resp.json()
            print(f"[DHAN] get_trades response type: {type(data).__name__}")

            # Return trades array - handle both possible response formats
            if isinstance(data, list):
                trades = data
            elif isinstance(data, dict) and "data" in data:
                trades = data["data"]
            else:
                trades = data if isinstance(data, list) else []

            print(f"[DHAN] ✅ Retrieved {len(trades)} trades")
            return self._rows_in_units(trades)

        except requests.exceptions.Timeout:
            raise Exception("Connection timeout - please check your internet")
        except requests.exceptions.ConnectionError:
            raise Exception("Connection error - unable to reach Dhan servers")

    # Sentinel returned by get_trade_history on rate-limit (distinct from empty [])
    RATE_LIMITED = "__RATE_LIMITED__"

    def get_trade_history(self, from_date: str, to_date: str, page: int = 0) -> list | str:
        """Get historical trade book for a date range.

        Uses Dhan Statement API: GET /v2/trades/{from-date}/{to-date}/{page}
        Returns paginated results - pass page=0 as default.
        Returns RATE_LIMITED sentinel string if rate-limited (caller should retry).

        Args:
            from_date: Start date in YYYY-MM-DD format
            to_date: End date in YYYY-MM-DD format
            page: Page number (0-indexed)
        """
        if not self._is_configured():
            raise ConnectionError("Dhan credentials not configured")

        try:
            url = f"{self.base_url}/v2/trades/{from_date}/{to_date}/{page}"
            resp = _http_session.get(url, headers=self.headers, timeout=15)

            # Auto-refresh token if expired
            if self._allow_token_refresh and _is_invalid_token_response(resp):
                _dhan_log.warning("[DHAN] get_trade_history → Invalid Token (400), refreshing...")
                if self.refresh_access_token():
                    resp = _http_session.get(url, headers=self.headers, timeout=15)

            _dhan_log.info("[DHAN] Trade-history request page=%s status=%s", page, resp.status_code)

            if resp.status_code == 429:
                _dhan_log.warning("[DHAN] Trade-history rate limited on page %s", page)
                return self.RATE_LIMITED

            if resp.status_code != 200:
                _dhan_log.warning("[DHAN] Trade-history request failed status=%s", resp.status_code)
                return []

            data = resp.json()
            # Detect rate-limit error returned as 200 with error JSON
            if isinstance(data, dict) and data.get("errorCode") == "DH-904":
                _dhan_log.warning("[DHAN] Trade-history DH-904 rate limit on page %s", page)
                return self.RATE_LIMITED

            trades = data if isinstance(data, list) else (data.get("data", []) if isinstance(data, dict) else [])
            _dhan_log.info("[DHAN] Retrieved %s historical trades", len(trades))
            # Already units: Dhan's trade-history report counts MCX in units, unlike
            # its live trade book (lots). Converting it made 20-Oct-2026's crude
            # trade 100 units and Rs 3,270 where Dhan's own P&L said Rs 327.
            return self._rows_already_units(trades)

        except Exception as e:
            _dhan_log.warning("[DHAN] Trade-history request error: %s", e)
            return []

    def cancel_order(self, order_id: str) -> dict:
        resp = _request_with_retry(
            "DELETE",
            f"{self.base_url}/v2/orders/{order_id}",
            headers=self.headers,
            timeout=10,
            max_retries=2,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
        )
        return resp.json()

    def get_positions(self) -> list:
        """Get current open positions"""
        resp = _request_with_retry(
            "GET",
            f"{self.base_url}/v2/positions",
            headers=self.headers,
            timeout=10,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
        )
        if resp.status_code != 200:
            raise Exception(f"Positions fetch failed: {resp.text}")
        payload = resp.json()
        if isinstance(payload, dict):
            rows = payload.get("data", [])
        elif isinstance(payload, list):
            rows = payload
        else:
            rows = []

        normalized = []
        queue = list(rows) if isinstance(rows, list) else [rows]
        while queue:
            item = queue.pop(0)
            if isinstance(item, dict):
                normalized.append(item)
            elif isinstance(item, list):
                queue[:0] = item
        return self._rows_in_units(normalized)

    def get_ledger(self, from_date: str, to_date: str) -> list | str:
        """The account's ledger statement for a date range (YYYY-MM-DD).

        GET /v2/ledger?from-date=&to-date= -- every money movement: trades,
        charges, and the fund pay-ins, payouts and settlements the Portfolio
        page's withdrawals are read from. Returns RATE_LIMITED when Dhan asks
        to slow down, and [] on any other refusal.
        """
        if not self._is_configured():
            raise ConnectionError("Dhan credentials not configured")
        url = f"{self.base_url}/v2/ledger"
        params = {"from-date": from_date, "to-date": to_date}
        try:
            resp = _http_session.get(url, headers=self.headers, params=params, timeout=20)
            if self._allow_token_refresh and _is_invalid_token_response(resp):
                _dhan_log.warning("[DHAN] get_ledger -> Invalid Token (400), refreshing...")
                if self.refresh_access_token():
                    resp = _http_session.get(url, headers=self.headers, params=params, timeout=20)
            if resp.status_code == 429:
                return self.RATE_LIMITED
            if resp.status_code != 200:
                _dhan_log.warning("[DHAN] Ledger request failed status=%s", resp.status_code)
                return []
            data = resp.json()
            if isinstance(data, dict) and data.get("errorCode") == "DH-904":
                return self.RATE_LIMITED
            rows = data if isinstance(data, list) else (data.get("data", []) if isinstance(data, dict) else [])
            return rows if isinstance(rows, list) else []
        except Exception as e:
            _dhan_log.warning("[DHAN] Ledger request error: %s", e)
            return []

    def get_funds(self) -> dict:
        """Get available margin/funds"""
        if not self._is_configured():
            raise ConnectionError("Dhan credentials not configured")

        try:
            resp = _request_with_retry(
                "GET",
                f"{self.base_url}/v2/fundlimit",
                headers=self.headers,
                timeout=10,
                allow_token_refresh=self._allow_token_refresh,
                refresh_token_func=self.refresh_access_token,
            )

            _dhan_log.info("[DHAN] Funds request status=%s", resp.status_code)

            if resp.status_code != 200:
                raise Exception(f"API returned {resp.status_code}: {resp.text[:200]}")

            data = resp.json()
            _dhan_log.info("[DHAN] Funds response received")

            # Dhan API returns different formats - handle both
            if "data" in data:
                return data["data"]
            elif "availabelBalance" in data or "sodLimit" in data:
                return data
            else:
                _dhan_log.warning("[DHAN] Unexpected funds response shape")
                return data

        except requests.exceptions.Timeout:
            raise Exception("Connection timeout - please check your internet")
        except requests.exceptions.ConnectionError:
            raise Exception("Connection error - unable to reach Dhan servers")

    def get_whitelisted_ip(self) -> dict:
        """Return the static IP currently saved in Dhan for this client."""
        if not self._is_configured():
            raise ConnectionError("Dhan credentials not configured")

        resp = _request_with_retry(
            "GET",
            f"{self.base_url}/v2/ip/getIP",
            headers=self.headers,
            timeout=10,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
        )
        if resp.status_code != 200:
            raise Exception(f"IP lookup failed {resp.status_code}: {resp.text[:200]}")
        try:
            payload = resp.json()
        except Exception:
            payload = {"raw": resp.text}
        return payload if isinstance(payload, dict) else {"data": payload}

    def get_ltp(self, security_ids: list, exchange_segment: str = "NSE_EQ") -> dict:
        """Get Last Traded Price for given securities"""
        # Dhan API requires security IDs as integers
        int_ids = [int(sid) for sid in security_ids]
        payload = {
            "NSE_EQ": int_ids if exchange_segment == "NSE_EQ" else [],
            "NSE_FNO": int_ids if exchange_segment == "NSE_FNO" else [],
            "BSE_FNO": int_ids if exchange_segment == "BSE_FNO" else [],
            "IDX_I": int_ids if exchange_segment == "IDX_I" else [],
        }
        # A segment outside the four (MCX_COMM for crude and gas, 2026-10-16)
        # was silently dropped, and its price came back empty.
        if exchange_segment not in payload:
            payload[exchange_segment] = int_ids
        _throttle_marketfeed()
        resp = _request_with_retry(
            "POST",
            f"{self.base_url}/v2/marketfeed/ltp",
            headers=self.headers,
            # One retry, not two: a quote refused once is better failed fast than
            # held on a sleeping worker thread (see _MF_FLOOR_INTERVAL).
            max_retries=2,
            json=payload,
            timeout=10,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
        )
        if resp.status_code != 200:
            raise Exception(f"LTP fetch failed: {resp.text}")
        return resp.json().get("data", {})

    def get_ltp_multi(self, segments: dict) -> dict:
        """Get LTP across multiple exchange segments in ONE API call.
        segments: {"IDX_I": [13, 51, 25], "NSE_FNO": [54880, 54881]}
        Returns raw data dict with all segments.
        """
        payload = {
            "NSE_EQ": [int(s) for s in segments.get("NSE_EQ", [])],
            "NSE_FNO": [int(s) for s in segments.get("NSE_FNO", [])],
            "BSE_FNO": [int(s) for s in segments.get("BSE_FNO", [])],
            "IDX_I": [int(s) for s in segments.get("IDX_I", [])],
        }
        # Any other segment asked for goes too -- MCX_COMM for crude and gas
        # (2026-10-16); the four above were all this ever sent.
        for seg, ids in (segments or {}).items():
            if seg not in payload and ids:
                payload[seg] = [int(s) for s in ids]
        _throttle_marketfeed()
        resp = _request_with_retry(
            "POST",
            f"{self.base_url}/v2/marketfeed/ltp",
            headers=self.headers,
            # One retry, not two: a quote refused once is better failed fast than
            # held on a sleeping worker thread (see _MF_FLOOR_INTERVAL).
            max_retries=2,
            json=payload,
            timeout=10,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
        )
        if resp.status_code != 200:
            raise Exception(f"LTP fetch failed: {resp.text}")
        return resp.json().get("data", {})

    # ── Option chain + basket margin (the Option Builder's data) ──
    # Dhan allows ONE unique option-chain request every 3 seconds per account;
    # option_builder.py caches and single-flights them so every viewer of the
    # same chain costs one call.
    def get_option_chain(self, underlying_scrip: int, underlying_seg: str, expiry: str) -> dict:
        """The full chain for one expiry: {"last_price": spot, "oc": {strike: {"ce": {...}, "pe": {...}}}}."""
        resp = _request_with_retry(
            "POST",
            f"{self.base_url}/v2/optionchain",
            headers=self.headers,
            json={"UnderlyingScrip": int(underlying_scrip), "UnderlyingSeg": underlying_seg, "Expiry": expiry},
            timeout=10,
            max_retries=1,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Option chain failed ({resp.status_code}): {resp.text[:200]}")
        return (resp.json() or {}).get("data") or {}

    def get_option_chain_expiries(self, underlying_scrip: int, underlying_seg: str) -> list:
        resp = _request_with_retry(
            "POST",
            f"{self.base_url}/v2/optionchain/expirylist",
            headers=self.headers,
            json={"UnderlyingScrip": int(underlying_scrip), "UnderlyingSeg": underlying_seg},
            timeout=10,
            max_retries=1,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Expiry list failed ({resp.status_code}): {resp.text[:200]}")
        return [str(x) for x in ((resp.json() or {}).get("data") or [])]

    def get_basket_margin(self, scrip_list: list, *, include_positions: bool = False) -> dict:
        """Dhan's margin for several orders together -- hedge benefit included,
        which a sum of single-order margins would miss entirely."""
        resp = _request_with_retry(
            "POST",
            f"{self.base_url}/v2/margincalculator/multi",
            headers=self.headers,
            json={
                "includePosition": bool(include_positions),
                "includeOrders": False,
                "dhanClientId": self.client_id,
                "scripList": scrip_list,
            },
            timeout=10,
            max_retries=1,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Margin calculator failed ({resp.status_code}): {resp.text[:200]}")
        body = resp.json() or {}
        return body.get("data", body) if isinstance(body, dict) else {}

    def get_ohlc_multi(self, segments: dict) -> dict:
        """Get OHLC + LTP across multiple exchange segments in ONE API call.
        Uses /v2/marketfeed/ohlc — returns last_price + ohlc{open,close,high,low}.
        ohlc.close = previous day's closing price.
        """
        payload = {
            "NSE_EQ": [int(s) for s in segments.get("NSE_EQ", [])],
            "NSE_FNO": [int(s) for s in segments.get("NSE_FNO", [])],
            "BSE_FNO": [int(s) for s in segments.get("BSE_FNO", [])],
            "IDX_I": [int(s) for s in segments.get("IDX_I", [])],
        }
        # Any other segment asked for goes too -- MCX_COMM for crude and gas
        # (2026-10-16); the four above were all this ever sent.
        for seg, ids in (segments or {}).items():
            if seg not in payload and ids:
                payload[seg] = [int(s) for s in ids]
        _throttle_marketfeed()
        resp = _request_with_retry(
            "POST",
            f"{self.base_url}/v2/marketfeed/ohlc",
            headers=self.headers,
            # One retry, not two: a quote refused once is better failed fast than
            # held on a sleeping worker thread (see _MF_FLOOR_INTERVAL).
            max_retries=2,
            json=payload,
            timeout=10,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
        )
        if resp.status_code != 200:
            raise Exception(f"OHLC fetch failed: {resp.text}")
        return resp.json().get("data", {})

    def get_quote_multi(self, segments: dict) -> dict:
        """Get full market quote (LTP + OHLC + net_change + volume + OI) in ONE call.
        Uses /v2/marketfeed/quote — includes net_change (absolute change from prev close).
        """
        payload = {
            "NSE_EQ": [int(s) for s in segments.get("NSE_EQ", [])],
            "NSE_FNO": [int(s) for s in segments.get("NSE_FNO", [])],
            "BSE_FNO": [int(s) for s in segments.get("BSE_FNO", [])],
            "IDX_I": [int(s) for s in segments.get("IDX_I", [])],
        }
        # Any other segment asked for goes too -- MCX_COMM for crude and gas
        # (2026-10-16); the four above were all this ever sent.
        for seg, ids in (segments or {}).items():
            if seg not in payload and ids:
                payload[seg] = [int(s) for s in ids]
        _throttle_marketfeed()
        resp = _request_with_retry(
            "POST",
            f"{self.base_url}/v2/marketfeed/quote",
            headers=self.headers,
            # One retry, not two: a quote refused once is better failed fast than
            # held on a sleeping worker thread (see _MF_FLOOR_INTERVAL).
            max_retries=2,
            json=payload,
            timeout=10,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
        )
        if resp.status_code != 200:
            raise Exception(f"Quote fetch failed: {resp.text}")
        return resp.json().get("data", {})

    def get_option_ltp(self, underlying: str, strike: int, expiry: str, option_type: str) -> float:
        """
        Get LTP for a specific option contract.
        Returns the last traded price, or 0 if not found.
        """
        security_id = ScripMaster.lookup(underlying, strike, expiry, option_type)
        if not security_id:
            print(f"[DHAN] Cannot get LTP — no security ID for {underlying} {strike}{option_type}")
            return 0.0

        exchange_seg = option_exchange_segment(underlying)
        try:
            data = self.get_ltp([security_id], exchange_segment=exchange_seg)
            # Dhan response: {"NSE_FNO": {"54880": {"last_price": 15.6}}}
            if isinstance(data, dict):
                seg_data = data.get(exchange_seg, {})
                if isinstance(seg_data, dict):
                    sid_data = seg_data.get(str(security_id), seg_data.get(int(security_id), {}))
                    if isinstance(sid_data, dict):
                        return float(sid_data.get("last_price", sid_data.get("ltp", 0)))
                    elif isinstance(sid_data, (int, float)):
                        return float(sid_data)
                # Fallback: iterate all nested values
                for key, val in data.items():
                    if isinstance(val, dict):
                        for k2, v2 in val.items():
                            if isinstance(v2, dict):
                                return float(v2.get("last_price", v2.get("ltp", 0)))
                            elif isinstance(v2, (int, float)):
                                return float(v2)
            return 0.0
        except Exception as e:
            print(f"[DHAN] Option LTP fetch failed: {e}")
            return 0.0

    def modify_order(
        self,
        order_id: str,
        order_type: str = None,
        quantity: int = None,
        price: float = None,
        trigger_price: float = None,
        underlying: str = "",
    ) -> dict:
        """Modify an existing order. `underlying` names an MCX order's
        commodity, so its quantity goes as lots and its prices on its tick."""
        payload = {"dhanClientId": self.client_id, "orderId": order_id}
        tick = option_tick_size(underlying)
        if order_type:
            payload["orderType"] = _dhan_order_type(order_type)
        if quantity:
            if is_mcx_underlying(underlying):
                quantity, tick = self._mcx_order_terms(underlying, quantity)
            payload["quantity"] = quantity
        if price is not None:
            payload["price"] = round_to_tick(float(price), tick) if price else 0.0
        if trigger_price is not None:
            payload["triggerPrice"] = round_to_tick(float(trigger_price), tick) if trigger_price else 0.0

        resp = _request_with_retry(
            "PUT",
            f"{self.base_url}/v2/orders/{order_id}",
            headers=self.headers,
            json=payload,
            timeout=10,
            max_retries=2,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
        )
        if resp.status_code not in (200, 201):
            raise Exception(f"Order modify failed: {resp.text}")
        return resp.json()

    def get_order_status(self, order_id: str) -> dict:
        """Get status of a specific order.

        Dhan answers /v2/orders/{id} with a single-element ARRAY, not an
        object -- every caller here does `status.get(...)`, which on a list
        raises AttributeError and reads through as a verification failure.
        Normalising here means one place knows the shape.
        """
        if not str(order_id or "").strip():
            return {"orderStatus": "UNKNOWN", "message": "no order id"}
        try:
            resp = _request_with_retry(
                "GET",
                f"{self.base_url}/v2/orders/{order_id}",
                headers=self.headers,
                timeout=10,
                allow_token_refresh=self._allow_token_refresh,
                refresh_token_func=self.refresh_access_token,
            )
            if resp.status_code != 200:
                return {"orderStatus": "UNKNOWN", "message": f"HTTP {resp.status_code}"}
            body = resp.json()
        except Exception as exc:
            return {"orderStatus": "UNKNOWN", "message": str(exc)}

        if isinstance(body, list):
            # An EMPTY array is Dhan saying it has no such order. That is not
            # an empty object -- returning one hands every caller a dict with
            # no status in it at all.
            if not body:
                return {"orderStatus": "UNKNOWN", "message": "order not found"}
            body = body[0]
        if not isinstance(body, dict):
            return {"orderStatus": "UNKNOWN", "message": "unrecognised order payload"}
        return self._rows_in_units([body])[0]

    # ──────────────────────────────────────────────────────────
    # Order Verification (#7) — poll until filled or timeout
    # ──────────────────────────────────────────────────────────
    def verify_order_fill(self, order_id: str, max_wait_sec: int = 15, poll_interval: float = 1.5) -> dict:
        """Poll order status until filled, rejected, or timeout.
        Returns dict with: order_id, status, filled_qty, avg_price, message.
        """
        import time as _t

        def _to_int(value, default=0):
            try:
                if value is None or value == "":
                    return default
                return int(float(value))
            except Exception:
                return default

        def _to_float(value, default=0.0):
            try:
                if value is None or value == "":
                    return default
                return float(value)
            except Exception:
                return default

        start = _t.time()
        last_status = {}
        while _t.time() - start < max_wait_sec:
            status = self.get_order_status(order_id)
            last_status = status
            os = str(status.get("orderStatus", status.get("status", "UNKNOWN")) or "UNKNOWN").upper()
            # ONLY a real fill key counts. This used to fall back to
            # `quantity` -- the ORDER quantity -- so a pending order whose
            # payload carried no fill key reported filled == requested and was
            # declared FILLED, with an average price of zero. The engine then
            # opened a position that did not exist. An absent fill key means
            # unknown, and unknown is not filled.
            filled_qty = 0
            for key in ("filledQty", "filled_qty", "tradedQuantity", "traded_quantity"):
                if status.get(key) not in (None, ""):
                    filled_qty = _to_int(status.get(key), 0)
                    break
            requested_qty = _to_int(status.get("quantity", status.get("orderQuantity", 0)), 0)
            avg_price = _first_positive_price(status, ("averageTradedPrice", "averagePrice", "price"))
            # Terminal states
            if os in ("TRADED", "FILLED", "COMPLETE") or (requested_qty > 0 and filled_qty >= requested_qty):
                return {
                    "order_id": order_id,
                    "status": "FILLED",
                    "raw_status": os,
                    "requested_qty": requested_qty,
                    "filled_qty": filled_qty or requested_qty,
                    "avg_price": avg_price,
                    "message": "Order filled successfully",
                }
            # EXPIRED is terminal too, and it is a clean nothing-happened --
            # leaving it out meant polling it for the full timeout and then
            # reporting TIMEOUT, which reads as "might have filled".
            if os in ("REJECTED", "CANCELLED", "EXPIRED"):
                return {
                    "order_id": order_id,
                    "status": os,
                    "raw_status": os,
                    "requested_qty": requested_qty,
                    "filled_qty": filled_qty,
                    "avg_price": avg_price,
                    "message": status.get("rejectionReason", status.get("omsErrorDescription", f"Order {os}")),
                }
            _t.sleep(poll_interval)
        # Timeout
        return {
            "order_id": order_id,
            "status": "TIMEOUT",
            "raw_status": str(last_status.get("orderStatus", last_status.get("status", "UNKNOWN"))).upper(),
            "requested_qty": _to_int(last_status.get("quantity", last_status.get("orderQuantity", 0)), 0),
            "filled_qty": _to_int(last_status.get("filledQty", last_status.get("tradedQuantity", 0)), 0),
            "avg_price": _first_positive_price(last_status, ("averageTradedPrice", "averagePrice", "price")),
            "message": f"Order not filled within {max_wait_sec}s. Last status: {last_status.get('orderStatus', 'UNKNOWN')}",
        }

    # ──────────────────────────────────────────────────────────
    # Cached versions of frequent API calls (#12)
    # ──────────────────────────────────────────────────────────
    def get_positions_cached(self, ttl: float = 5.0) -> list:
        """Get positions with TTL cache (avoid hammering API)."""
        cache_key = self._cache_key("positions")
        cached = _api_cache.get(cache_key)
        if cached is not None:
            return cached
        result = self.get_positions()
        _api_cache.set(cache_key, result, ttl)
        return result

    def get_funds_cached(self, ttl: float = 10.0) -> dict:
        """Get funds with TTL cache."""
        cache_key = self._cache_key("funds")
        cached = _api_cache.get(cache_key)
        if cached is not None:
            return cached
        result = self.get_funds()
        _api_cache.set(cache_key, result, ttl)
        return result

    def get_ltp_prices(self, security_ids: list, exchange_segment: str = "NSE_FNO", ttl: float = 3.0) -> dict:
        """The sync twin of :meth:`async_get_ltp_prices`, sharing ONE shelf.

        Paper scans strikes synchronously and live scans asynchronously. Caching
        only the async side would have left them on separate shelves -- paper
        would stock nothing, live would still fetch alone, and the 429 that
        started this would be unchanged. The cache key namespace (`ltp1:`) is
        deliberately identical so whichever engine asks first answers the other.
        """
        wanted = [int(s) for s in security_ids]
        prices: dict[int, float] = {}
        missing: list[int] = []
        for sid in wanted:
            hit = _api_cache.get(f"ltp1:{exchange_segment}:{sid}")
            if hit is None:
                missing.append(sid)
            else:
                prices[sid] = float(hit)
        if not missing:
            return prices
        raw = self.get_ltp(missing, exchange_segment=exchange_segment)
        for key, value in (raw.get(exchange_segment) or {}).items():
            try:
                price = float(value.get("last_price", value.get("ltp", 0)) if isinstance(value, dict) else value)
            except (TypeError, ValueError):
                continue
            if price > 0:
                sid = int(key)
                prices[sid] = price
                _api_cache.set(f"ltp1:{exchange_segment}:{sid}", price, ttl)
        return prices

    def get_ltp_cached(self, security_ids: list, exchange_segment: str = "NSE_EQ", ttl: float = 3.0) -> dict:
        """Get LTP with TTL cache."""
        key = f"ltp:{exchange_segment}:{','.join(str(s) for s in security_ids)}"
        cached = _api_cache.get(key)
        if cached is not None:
            return cached
        result = self.get_ltp(security_ids, exchange_segment)
        _api_cache.set(key, result, ttl)
        return result

    # ──────────────────────────────────────────────────────────
    # True-async hot-path methods (httpx — zero thread overhead)
    # ──────────────────────────────────────────────────────────
    async def async_place_order(
        self,
        security_id: str,
        exchange_segment: str,
        transaction_type: str,
        quantity: int,
        order_type: str = "MARKET",
        product_type: str = "INTRADAY",
        price: float = 0,
        trigger_price: float = 0,
        validity: str = "DAY",
        tag: str = "PhilForge",
    ) -> dict:
        """Place an order via httpx (true async — no thread pool)."""
        if not self._is_configured():
            raise ConnectionError("Dhan credentials not set.")
        tick = 0.05
        if exchange_segment == "MCX_COMM":
            quantity, tick = self._mcx_order_terms(ScripMaster.mcx_underlying_for(security_id), quantity)
        payload = {
            "dhanClientId": self.client_id,
            "transactionType": transaction_type,
            "exchangeSegment": exchange_segment,
            "productType": product_type,
            "orderType": _dhan_order_type(order_type),
            "validity": validity,
            "securityId": str(security_id),
            "quantity": int(quantity),
            "price": round_to_tick(float(price), tick) if price else 0.0,
            "triggerPrice": round_to_tick(float(trigger_price), tick) if trigger_price else 0.0,
            "correlationId": (tag or "")[:25],
        }
        _dhan_log.info(
            "[DHAN] Submitting async order side=%s exchange=%s type=%s product=%s",
            transaction_type,
            exchange_segment,
            order_type,
            product_type,
        )
        if not _circuit_breaker.call_allowed():
            raise Exception("Dhan API circuit breaker OPEN")
        try:
            resp = await _async_request_with_retry(
                "POST",
                f"{self.base_url}/v2/orders",
                headers=self.headers,
                json_data=payload,
                timeout=10.0,
                allow_token_refresh=self._allow_token_refresh,
                refresh_token_func=self.refresh_access_token,
                retry_safe=False,
            )
        except Exception as exc:
            _circuit_breaker.record_failure()
            raise AmbiguousOrderSubmission(
                "Order submission was not confirmed by Dhan; reconcile the broker order book before retrying."
            ) from exc
        if resp.status_code not in (200, 201):
            _circuit_breaker.record_failure()
            if resp.status_code in _RETRYABLE_STATUSES:
                raise AmbiguousOrderSubmission(
                    "Dhan returned a transient response after order submission; reconcile the broker order book before retrying."
                )
            _raise_dhan_order_error("Async order placement", resp)
        _circuit_breaker.record_success()
        return resp.json()

    async def async_place_option_order(
        self,
        underlying: str,
        strike_price: int,
        option_type: str,
        expiry: str,
        transaction_type: str,
        quantity: int,
        order_type: str = "MARKET",
        product_type: str = "INTRADAY",
        price: float = 0,
        trigger_price: float = 0,
        tag: str = "PhilForge",
    ) -> dict:
        """Place an options order via httpx (true async)."""
        security_id = ScripMaster.lookup(underlying, strike_price, expiry, option_type)
        if not security_id:
            raise Exception(f"Cannot find security ID for {underlying} {strike_price}{option_type} expiry {expiry}.")
        exchange_seg = option_exchange_segment(underlying)
        return await self.async_place_order(
            security_id=security_id,
            exchange_segment=exchange_seg,
            transaction_type=transaction_type,
            quantity=quantity,
            order_type=order_type,
            product_type=product_type,
            price=price,
            trigger_price=trigger_price,
            tag=tag,
        )

    async def async_place_sl_order(
        self,
        underlying: str,
        strike_price: int,
        option_type: str,
        expiry: str,
        transaction_type: str,
        quantity: int,
        trigger_price: float,
        price: float = 0,
        product_type: str = "INTRADAY",
        order_type: str = "SL",
        tag: str = "PhilForge_SL",
    ) -> dict:
        """Place a stop-loss order via httpx (true async)."""
        security_id = ScripMaster.lookup(underlying, strike_price, expiry, option_type)
        if not security_id:
            raise Exception(f"Cannot find security ID for SL: {underlying} {strike_price}{option_type}")
        exchange_seg = option_exchange_segment(underlying)
        if _dhan_order_type(order_type) == "STOP_LOSS_MARKET":
            price = 0
        return await self.async_place_order(
            security_id=security_id,
            exchange_segment=exchange_seg,
            transaction_type=transaction_type,
            quantity=quantity,
            order_type=order_type,
            product_type=product_type,
            price=price,
            trigger_price=trigger_price,
            tag=tag,
        )

    async def async_cancel_order(self, order_id: str) -> dict:
        """Cancel an order via httpx (true async)."""
        resp = await _async_request_with_retry(
            "DELETE",
            f"{self.base_url}/v2/orders/{order_id}",
            headers=self.headers,
            timeout=10.0,
            allow_token_refresh=self._allow_token_refresh,
            refresh_token_func=self.refresh_access_token,
        )
        return resp.json()

    async def async_get_ltp(self, security_ids: list, exchange_segment: str = "NSE_EQ", rank: int = MF_LIVE) -> dict:
        """Get LTP via httpx (true async)."""
        int_ids = [int(sid) for sid in security_ids]
        payload = {
            "NSE_EQ": int_ids if exchange_segment == "NSE_EQ" else [],
            "NSE_FNO": int_ids if exchange_segment == "NSE_FNO" else [],
            "BSE_FNO": int_ids if exchange_segment == "BSE_FNO" else [],
            "IDX_I": int_ids if exchange_segment == "IDX_I" else [],
        }
        # Each attempt takes its own turn in the one-a-second queue. Retrying
        # 0.3s after a 429 only asked again inside the second that refused it.
        for attempt in range(1, _MF_PRICE_ATTEMPTS + 1):
            await _throttle_marketfeed_async(rank)
            try:
                resp = await _async_request_with_retry(
                    "POST",
                    f"{self.base_url}/v2/marketfeed/ltp",
                    headers=self.headers,
                    max_retries=2,
                    retry_429=False,
                    json_data=payload,
                    timeout=10.0,
                    allow_token_refresh=self._allow_token_refresh,
                    refresh_token_func=self.refresh_access_token,
                )
                break
            except Exception as exc:
                price_refused(exc)  # for the signal report; every refusal, also one a retry mends
                if "Dhan API 429" not in str(exc) or attempt == _MF_PRICE_ATTEMPTS:
                    raise
        if resp.status_code != 200:
            refusal = Exception(f"LTP fetch failed: {resp.text}")
            price_refused(refusal)
            raise refusal
        return resp.json().get("data", {})

    async def async_get_ltp_prices(
        self, security_ids: list, exchange_segment: str = "NSE_FNO", ttl: float = 3.0, paper: bool = False
    ) -> dict:
        """Last prices for a batch of contracts, shared between callers.

        WHY THERE IS A SHELF HERE. Every engine that picks a strike asks the
        same question at the same instant -- the price of ~31 NIFTY strikes on
        the bar that just closed. On 2026-09-03 the three paper engines asked
        first at 09:20:01 and the LIVE engine asked at 09:20:03; Dhan refused
        the live one with a 429, it fell back to modelled premiums, and it
        bought a different strike than paper (23750 at Rs 294.73 rather than
        23800 at Rs 252.60). Live is LAST in that queue every time, so it is
        always the one refused.

        The prices are cached PER CONTRACT rather than per request, so two
        callers scanning slightly different strike ranges still share whatever
        they have in common. `/charts` already solved the identical problem
        this way -- see the note above `_candles_cache`.

        Returns {security_id: last_price}; ids with no usable quote are absent,
        which is how the caller tells a missing price from a real one.
        """
        wanted = [int(s) for s in security_ids]
        prices: dict[int, float] = {}
        missing: list[int] = []
        for sid in wanted:
            hit = _api_cache.get(f"ltp1:{exchange_segment}:{sid}")
            if hit is None:
                missing.append(sid)
            else:
                prices[sid] = float(hit)
        if not missing:
            return prices

        # ONE CALL, HOWEVER MANY ASK. The TTL shelf above only helps a caller
        # that arrives after an answer has come BACK. At a candle close the
        # engines ask in the same instant, so every one of them saw an empty
        # shelf and made its own identical request -- and Dhan answered the
        # last of them, the live one, with a 429. Whoever asks first here does
        # the fetch; the rest wait on that same fetch and then read the shelf
        # it filled. `shield` so a caller giving up does not cancel the fetch
        # the others are waiting on.
        loop = asyncio.get_running_loop()
        flight_key = (id(loop), exchange_segment, tuple(sorted(missing)))
        inflight = _ltp_inflight.get(flight_key)
        if inflight is not None:
            shared, failure = await asyncio.shield(inflight)
            if failure is not None:
                price_refused(failure)
                raise failure
            for sid in missing:
                hit = _api_cache.get(f"ltp1:{exchange_segment}:{sid}")
                if hit is not None:
                    prices[sid] = float(hit)
            return prices

        flight = loop.create_future()
        _ltp_inflight[flight_key] = flight
        raw: dict | None = None
        failure: BaseException | None = None
        try:
            if paper:
                raw = await self.async_get_ltp(missing, exchange_segment=exchange_segment, rank=MF_PAPER)
            else:
                raw = await self.async_get_ltp(missing, exchange_segment=exchange_segment)
            for key, value in (raw.get(exchange_segment) or {}).items():
                try:
                    price = float(value.get("last_price", value.get("ltp", 0)) if isinstance(value, dict) else value)
                except (TypeError, ValueError):
                    continue
                if price > 0:
                    sid = int(key)
                    prices[sid] = price
                    _api_cache.set(f"ltp1:{exchange_segment}:{sid}", price, ttl)
        except asyncio.CancelledError as exc:
            # The leader's own caller walked away. The waiters did not, and they
            # were never cancelled -- hand them something their retry can act on
            # rather than a cancellation that was never theirs.
            failure = RuntimeError("the shared LTP fetch was cancelled")
            raise exc
        except BaseException as exc:
            failure = exc
            raise
        finally:
            # ALWAYS resolve the flight, and only after the shelf is written, so
            # waiters read the answer rather than the empty shelf they were
            # waiting to have filled -- and never wait on a flight that ended.
            _ltp_inflight.pop(flight_key, None)
            if not flight.done():
                flight.set_result((raw, failure))
        return prices

    async def async_get_option_ltp(
        self, underlying: str, strike: int, expiry: str, option_type: str, *, ttl: float = 0.0
    ) -> float:
        """Get one option LTP through the shared per-contract quote shelf.

        Hot position monitoring deliberately keeps ``ttl=0``.  Entry
        preparation opts into the short shelf only to reuse the quote that
        selected the strike moments earlier.
        """
        security_id = ScripMaster.lookup(underlying, strike, expiry, option_type)
        if not security_id:
            return 0.0
        exchange_seg = option_exchange_segment(underlying)
        try:
            prices = await self.async_get_ltp_prices([security_id], exchange_segment=exchange_seg, ttl=ttl)
            return float(prices.get(int(security_id), 0.0) or 0.0)
        except Exception:
            return 0.0

    # ──────────────────────────────────────────────────────────
    # Thread-offloaded async wrappers (for non-hot-path calls)
    # ──────────────────────────────────────────────────────────
    async def async_get_historical_data(self, *a, **kw) -> pd.DataFrame:
        return await asyncio.to_thread(self.get_historical_data, *a, **kw)

    async def async_get_positions(self) -> list:
        return await asyncio.to_thread(self.get_positions_cached)

    async def async_get_funds(self) -> dict:
        return await asyncio.to_thread(self.get_funds_cached)

    async def async_get_order_book(self) -> list:
        return await asyncio.to_thread(self.get_order_book)

    async def async_verify_order_fill(self, order_id: str, max_wait_sec: int = 15) -> dict:
        return await asyncio.to_thread(self.verify_order_fill, order_id, max_wait_sec)
