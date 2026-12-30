#!/usr/bin/env python3
"""Refuse a deploy while the NSE session is open and any engine is running.

Phil, 2026-08-17: a deploy at 09:58 IST ended a paper trade that was going fine.

The first lock never saw an engine. It searched ~/philforge/user_data while the
app keeps its books under PHILFORGE_USER_DATA_ROOT (set in .env, which the deploy
shell does not read), and it searched for `"running": true`, which no state file
has ever held. On 2026-12-30 at 09:18 it said "no engine is running" and went on.

It asks the running app first (/api/health, `runtime_running`: every engine
family). If the app does not answer, it reads the saved books: stopping a book
deletes its file, so a recent file is a running book. If neither can be read it
refuses, because not knowing is not the same as nothing running.

Exit 0: go ahead. Exit 78: refused.

Phil, 2026-12-30: "sometimes I need to push updates during live trades also but
sometimes I don't". When he says "push now", the pushed commit's message carries
the line `Deploy-Now: yes`; the GitHub deploy reads it from that commit alone and
sets FORCE_DEPLOY=1, so it opens the lock once and not for the next push.

Runs BEFORE the checkout moves, so a refusal leaves the old code in place.
Standard library only: it runs outside the venv.
"""

import json
import os
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

REFUSED = 78
OPEN, CLOSE = (9, 15), (15, 30)
RESUME_WINDOW_DAYS = 5  # app.py: _RESUME_WINDOW_DAYS


def log(message):
    print(f"[DEPLOY] {message}", flush=True)


def session_is_open(now):
    return now.weekday() < 5 and OPEN <= (now.hour, now.minute) < CLOSE


def app_says(port):
    """True or False from the running app, or None when it does not say."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=5) as reply:
            running = json.load(reply).get("runtime_running")
    except Exception:
        return None
    return running if isinstance(running, bool) else None


def books_root(app_dir):
    """Where the app saves its books: the environment, then .env, then its default."""
    value = os.environ.get("PHILFORGE_USER_DATA_ROOT", "")
    env_file = app_dir / ".env"
    if not value and env_file.exists():
        for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
            key, _, found = line.partition("=")
            if key.strip() == "PHILFORGE_USER_DATA_ROOT":
                value = found.strip().strip("\"'")
    return Path(value) if value else app_dir / "data" / "users"


def saved_books(root, today):
    names = []
    for kind in ("live", "paper"):
        for path in sorted(root.glob(f"*/engine_state/{kind}_state_*.json")):
            try:
                state = json.loads(path.read_text(encoding="utf-8"))
                holding = any((p or {}).get("status") != "closed" for p in state.get("positions") or [])
                age = (today - date.fromisoformat(str(state.get("session_date")))).days
                running = holding or 0 <= age <= RESUME_WINDOW_DAYS
            except Exception:
                running = True  # half-written or unreadable: somebody is using it
            if running:
                names.append(path.name)
    return names


def check(app_dir, port, now):
    if not session_is_open(now):
        return 0
    at = now.strftime("%H:%M")
    if os.environ.get("FORCE_DEPLOY") == "1":
        log(f"NSE session is open (IST {at}); the lock was skipped on purpose. Going ahead.")
        return 0
    running = app_says(port)
    if running is False:
        log(f"NSE session is open (IST {at}); the app says no engine is running. Going ahead.")
        return 0
    if running:
        why = "the app says engines are running"
    else:
        root = books_root(app_dir)
        if not root.is_dir():
            why = f"the app did not answer and there is no books folder at {root}"
        else:
            books = saved_books(root, now.date())
            if not books:
                log(f"NSE session is open (IST {at}); the app did not answer and no book is saved. Going ahead.")
                return 0
            why = "the app did not answer and these books are saved: " + ", ".join(books)
    log(f"REFUSING TO DEPLOY: NSE session is open (IST {at}) and {why}.")
    log("Nothing was changed. Wait for 15:30 IST, or push a commit that says `Deploy-Now: yes`.")
    return REFUSED


def main():
    app_dir = Path(os.environ.get("PHILFORGE_APP_DIR") or Path.home() / "philforge")
    port_file = Path.home() / ".philforge-active-port"
    port = port_file.read_text().strip() if port_file.exists() else "8000"
    return check(app_dir, port, datetime.now(timezone(timedelta(hours=5, minutes=30))))


if __name__ == "__main__":
    sys.exit(main())
