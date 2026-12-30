"""The deploy lock must see the books that are really running.

2026-12-30, 09:18 IST, market open: "no engine is running -- deploying". The lock
looked in the wrong folder, for a word no state file holds.
"""

import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import tempfile
import threading
import unittest
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("market_hours_lock", ROOT / "deploy" / "market_hours_lock.py")
lock = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lock)

OPEN = datetime(2026, 12, 30, 9, 18)


class TheLock(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = Path(self.tmp.name) / "philforge"
        self.app.mkdir()
        self.books = Path(self.tmp.name) / "share" / "users"
        (self.books / "1" / "engine_state").mkdir(parents=True)
        (self.app / ".env").write_text(f"ADMIN=x\nPHILFORGE_USER_DATA_ROOT={self.books}\n")
        clean = {k: v for k, v in os.environ.items() if k not in ("PHILFORGE_USER_DATA_ROOT", "FORCE_DEPLOY")}
        patch = mock.patch.dict(os.environ, clean, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def _book(self, name="live_state_PE.json", **state):
        path = self.books / "1" / "engine_state" / name
        path.write_text(json.dumps({"session_date": "2026-12-30", "positions": [], **state}))

    def _check(self, now=OPEN, port=1):  # nothing listens on port 1: the app is silent
        self.said = io.StringIO()
        with contextlib.redirect_stdout(self.said):
            return lock.check(self.app, port, now)

    def _app(self, body):
        class Health(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def log_message(self, *_):
                pass

        server = HTTPServer(("127.0.0.1", 0), Health)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_port

    def test_the_app_saying_engines_run_refuses(self):
        self.assertEqual(self._check(port=self._app({"runtime_running": True})), 78)

    def test_the_app_saying_nothing_runs_goes_ahead(self):
        self.assertEqual(self._check(port=self._app({"runtime_running": False})), 0)

    def test_a_silent_app_is_judged_by_the_folder_named_in_env(self):
        self._book()
        self.assertEqual(self._check(), 78)
        self.assertIn("live_state_PE.json", self.said.getvalue())

    def test_a_flat_book_from_yesterday_still_counts(self):
        self._book("paper_state_PE.json", session_date="2026-12-29")
        self.assertEqual(self._check(), 78)

    def test_an_old_flat_book_does_not_but_an_old_open_position_does(self):
        self._book(session_date="2026-11-20")
        self.assertEqual(self._check(), 0)
        self._book(session_date="2026-11-20", positions=[{"status": "open"}])
        self.assertEqual(self._check(), 78)

    def test_not_knowing_refuses(self):
        (self.app / ".env").write_text("PHILFORGE_USER_DATA_ROOT=/nowhere/at/all\n")
        self.assertEqual(self._check(), 78)
        self._book()
        self.books.joinpath("1/engine_state/live_state_PE.json").write_text("{half")
        (self.app / ".env").write_text(f"PHILFORGE_USER_DATA_ROOT='{self.books}'\n")
        self.assertEqual(self._check(), 78)

    def test_outside_the_session_or_forced_it_stays_out_of_the_way(self):
        self._book()
        self.assertEqual(self._check(now=datetime(2026, 12, 30, 9, 14)), 0)
        self.assertEqual(self._check(now=datetime(2026, 12, 30, 15, 30)), 0)
        self.assertEqual(self._check(now=datetime(2027, 1, 2, 11, 0)), 0)  # Saturday
        with mock.patch.dict(os.environ, FORCE_DEPLOY="1"):
            self.assertEqual(self._check(), 0)


class ItMatchesTheAppAndTheDeploy(unittest.TestCase):
    def test_the_app_still_says_what_the_lock_asks(self):
        app = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertIn('"runtime_running": runtime_running', app)
        self.assertIn(f"_RESUME_WINDOW_DAYS = {lock.RESUME_WINDOW_DAYS}\n", app)

    def test_it_is_asked_before_anything_moves(self):
        flow = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
        self.assertLess(flow.index("market_hours_lock.py"), flow.index("git checkout main"))
        self.assertLess(flow.index("Deploy-Now: yes"), flow.index("market_hours_lock.py"))
        self.assertLess(flow.index("git checkout main"), flow.index("git reset --hard"))
        script = (ROOT / "deploy" / "cd-deploy.sh").read_text(encoding="utf-8")
        asked = script.index('deploy/market_hours_lock.py"')
        self.assertLess(asked, script.index("pip install"))
        self.assertTrue(re.search(r"^set -euo pipefail$", script[:asked], re.M), "a refusal must end the script")

    def test_push_now_opens_the_lock_for_that_commit_only(self):
        """The workflow's own line, run by bash against real commits."""
        flow = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
        line = next(x.strip() for x in flow.splitlines() if "Deploy-Now: yes" in x)
        line = line.replace("""'"${TARGET_SHA}"'""", "HEAD").removesuffix("&&")

        def forced(repo, message):
            git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
            subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", message], cwd=repo, check=True)
            script = f"unset FORCE_DEPLOY; {line}; echo ${{FORCE_DEPLOY:-0}}"
            return subprocess.run(["bash", "-c", script], cwd=repo, check=True, capture_output=True, text=True).stdout

        with tempfile.TemporaryDirectory() as repo:
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            self.assertEqual(forced(repo, "Fix\n\nDeploy-Now: yes\nCo-Authored-By: x"), "1\n")
            self.assertEqual(forced(repo, "The next push"), "0\n")
            self.assertEqual(forced(repo, "Text that mentions Deploy-Now: yes in passing"), "0\n")


if __name__ == "__main__":
    unittest.main()
