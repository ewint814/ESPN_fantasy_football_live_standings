#!/usr/bin/env python3
"""Pin every page, JSON endpoint, and download.

The app is built with no ESPN credentials, no background threads, and a frozen
clock. Saved snapshots supply history, moves, players, and drafts. Network
calls are rejected. Re-run with UPDATE_ROUTE_GOLDEN=1 after an intentional
output change, then read the golden-file diff.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import sys
import tempfile
import threading
import time
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests
from flask.testing import FlaskClient

import fantasy_tracker_realtime as appmod
import nfl_utils
from config import Config
from constants import (
    GAME_TIME_END_HOUR,
    GAME_TIME_START_HOUR,
    MAX_CONSECUTIVE_FAILURES,
    RETRY_BASE_DELAY,
    RETRY_MAX_DELAY,
    UPDATE_INTERVAL_ACTIVE_GAMES,
    UPDATE_INTERVAL_NO_GAMES,
    UPDATE_INTERVAL_OFF_HOURS,
)

GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "route_golden.json")
MOMENT = datetime(2026, 12, 6, 15, 0, 0)


class StopLoop(Exception):
    """Ends a background loop after its snapshot load."""


class Clock(datetime):
    """datetime.now() stands still, including tz-aware now()."""

    moment: datetime = MOMENT

    @classmethod
    def now(cls, tz: Any = None) -> datetime:
        if tz is None:
            return cls.moment
        if hasattr(tz, "localize"):
            return tz.localize(cls.moment)  # type: ignore[no-any-return]
        return cls.moment.replace(tzinfo=tz)


class Scoreboard:
    """The only HTTP call the app may make: the ESPN NFL scoreboard."""

    status: int = 200
    events: list[dict[str, Any]] = []

    def __call__(self, url: str, timeout: int = 10) -> Any:
        if "site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard" not in url:
            raise AssertionError(f"unexpected request: {url}")
        if self.status == 0:
            raise TimeoutError("scoreboard down")
        body = {"week": {"number": 14}, "events": self.events}
        return type("Resp", (), {"status_code": self.status, "json": lambda self: body})()


SCOREBOARD = Scoreboard()
STATE: dict[str, Any] = {}


def _patch_clock() -> None:
    appmod.datetime = Clock  # type: ignore[misc]
    nfl_utils.datetime = Clock  # type: ignore[misc]
    requests.get = SCOREBOARD  # type: ignore[method-assign]


def _build() -> tuple[appmod.FantasyTracker, list[str]]:
    if "tracker" in STATE:
        return STATE["tracker"], STATE["threads"]
    _patch_clock()
    os.environ.pop("RENDER_GIT_COMMIT", None)
    os.environ.pop("LOG_PASSWORD", None)
    os.environ["VISIT_LOG_PATH"] = os.path.join(tempfile.mkdtemp(), "visits.log")
    started: list[str] = []

    def block_start(thread: threading.Thread) -> None:
        target = thread._target
        started.append(getattr(target, "__name__", repr(target)))

    threading.Thread.start = block_start  # type: ignore[method-assign]
    tracker = appmod.FantasyTracker(Config())
    tracker._load_espn_history()
    tracker._load_espn_moves()
    original = time.sleep
    time.sleep = lambda _seconds: (_ for _ in ()).throw(StopLoop())
    try:
        tracker._players_loop()
    except StopLoop:
        pass
    finally:
        time.sleep = original
    STATE["tracker"] = tracker
    STATE["threads"] = started
    return tracker, started


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _headers(response: Any) -> dict[str, str]:
    return {
        "content_type": response.content_type or "",
        "content_disposition": response.headers.get("Content-Disposition", ""),
        "location": response.headers.get("Location", ""),
        "cache_control": response.headers.get("Cache-Control", ""),
        "vary": response.headers.get("Vary", ""),
        "www_authenticate": response.headers.get("WWW-Authenticate", ""),
    }


def _payload_sha(response: Any) -> str:
    data = response.data
    if response.headers.get("Content-Encoding") == "gzip":
        data = gzip.decompress(data)
    return _sha(data)


def _record(response: Any, method: str, path: str, gzip_response: Any) -> dict[str, Any]:
    plain = _payload_sha(response)
    encoded = _payload_sha(gzip_response)
    if plain != encoded:
        raise AssertionError(f"{method} {path}: gzip body differs from the plain body")
    row = {
        "method": method,
        "path": path,
        "status": response.status_code,
        "sha256": plain,
        "gzip_status": gzip_response.status_code,
        "gzip_encoding": gzip_response.headers.get("Content-Encoding", ""),
    }
    row.update(_headers(response))
    row["gzip_vary"] = gzip_response.headers.get("Vary", "")
    return row


def _routes(tracker: appmod.FantasyTracker) -> list[dict[str, Any]]:
    person = tracker._export_people()[0]
    client: FlaskClient = tracker.app.test_client()
    gets = [
        "/",
        "/history",
        "/history/data.json",
        "/rivals",
        "/rivals/game.json",
        "/rivals/game.json?year=abc",
        "/rivals/game.json?year=2024&a=1&b=2&n=1&kind=regular&label=Week%201",
        "/recap",
        "/recap?week=1",
        "/moves",
        "/moves/data.json",
        "/picks",
        "/picks?use=espn",
        "/picks?made=1-2&src=proj&others=chalk&goal=title&chaos=1&view=compare",
        "/power",
        "/power/whatif.json",
        "/power/whatif.json?week=12&pairs=1-2,3-4",
        "/drafts",
        "/players",
        "/players/profiles.json",
        "/players/data.json",
        "/byollm",
        "/byollm/league.json",
        "/byollm/team.json?" + urlencode({"person": person}),
        "/byollm/team.json?person=not-a-manager",
        "/byollm/raw",
        "/byollm/raw?year=2024",
        "/byollm/raw?year=nope",
        "/byollm/raw/2024.json",
        "/byollm/raw/1990.json",
        "/manifest.webmanifest",
        "/api/scores",
        "/version",
        "/health",
    ]
    rows = [
        _record(
            client.get(path, follow_redirects=False),
            "GET",
            path,
            client.get(path, headers={"Accept-Encoding": "gzip"}, follow_redirects=False),
        )
        for path in gets
    ]
    os.environ["LOG_PASSWORD"] = "golden-secret"
    log = client.get("/log", follow_redirects=False)
    log_gz = client.get("/log", headers={"Accept-Encoding": "gzip"}, follow_redirects=False)
    rows.append(_record(log, "GET", "/log (no auth)", log_gz))
    denied = client.get("/log", auth=("anyone", "wrong"), follow_redirects=False)
    denied_gz = client.get(
        "/log",
        auth=("anyone", "wrong"),
        headers={"Accept-Encoding": "gzip"},
        follow_redirects=False,
    )
    rows.append(_record(denied, "GET", "/log (wrong password)", denied_gz))
    opened = client.get("/log", auth=("anyone", "golden-secret"), follow_redirects=False)
    opened_gz = client.get(
        "/log",
        auth=("anyone", "golden-secret"),
        headers={"Accept-Encoding": "gzip"},
        follow_redirects=False,
    )
    rows.append(_record(opened, "GET", "/log (signed in, empty)", opened_gz))
    os.environ.pop("LOG_PASSWORD", None)
    missing = client.get("/log", follow_redirects=False)
    missing_gz = client.get("/log", headers={"Accept-Encoding": "gzip"}, follow_redirects=False)
    rows.append(_record(missing, "GET", "/log (no password set)", missing_gz))
    visit = client.post("/visit", data={"event": "open", "detail": "dashboard"})
    visit_gz = client.post(
        "/visit",
        data={"event": "open", "detail": "dashboard"},
        headers={"Accept-Encoding": "gzip"},
    )
    rows.append(_record(visit, "POST", "/visit", visit_gz))
    return rows


def _sse(tracker: appmod.FantasyTracker) -> list[str]:
    saved = (tracker.live_scores, tracker.last_update, tracker.data_changed, tracker.api_error)
    tracker.live_scores = []
    tracker.last_update = None
    tracker.data_changed = True
    frames = tracker._event_stream()
    first = next(frames)
    second = next(frames)
    tracker.live_scores, tracker.last_update, tracker.data_changed, tracker.api_error = saved
    return [first, second]


def _expected_sleep(failures: int, games: bool, hour: int) -> int:
    """The cadence as it behaves today, written out as numbers."""
    if failures > 0:
        return min(
            RETRY_MAX_DELAY, RETRY_BASE_DELAY * (2 ** min(failures, MAX_CONSECUTIVE_FAILURES))
        )
    if games and GAME_TIME_START_HOUR <= hour <= GAME_TIME_END_HOUR:
        return UPDATE_INTERVAL_ACTIVE_GAMES
    if games:
        return UPDATE_INTERVAL_OFF_HOURS
    return UPDATE_INTERVAL_NO_GAMES


def _cadence(tracker: appmod.FantasyTracker) -> list[dict[str, Any]]:
    saved = (
        tracker.live_scores,
        tracker.last_update,
        tracker.api_error,
        tracker.data_changed,
        Clock.moment,
    )
    original_cached = tracker._check_if_games_today_cached
    original_scores = tracker._get_live_scores
    rows: list[dict[str, Any]] = []

    def run(failures_before_stop: int, games: bool, hour: int) -> list[int]:
        sleeps: list[int] = []
        Clock.moment = datetime(2026, 12, 6, hour, 0, 0)
        tracker._check_if_games_today_cached = lambda: games  # type: ignore[method-assign]

        def scores() -> list[dict[str, Any]]:
            if failures_before_stop:
                raise RuntimeError("espn down")
            return []

        tracker._get_live_scores = scores  # type: ignore[method-assign]

        def stop(seconds: float) -> None:
            sleeps.append(int(seconds))
            if len(sleeps) >= max(failures_before_stop, 1):
                raise StopLoop

        original = time.sleep
        time.sleep = stop
        try:
            tracker._update_scores()
        except StopLoop:
            pass
        finally:
            time.sleep = original
        return sleeps

    try:
        for games in (False, True):
            for hour in range(24):
                slept = run(0, games, hour)
                rows.append({"failures": 0, "games": games, "hour": hour, "sleep": slept[0]})
        slept = run(4, True, 15)
        rows.append({"failures": 4, "games": True, "hour": 15, "sleeps": slept})
    finally:
        (
            tracker.live_scores,
            tracker.last_update,
            tracker.api_error,
            tracker.data_changed,
            Clock.moment,
        ) = saved
        tracker._check_if_games_today_cached = original_cached  # type: ignore[method-assign]
        tracker._get_live_scores = original_scores  # type: ignore[method-assign]
    return rows


def _games_today(tracker: appmod.FantasyTracker) -> dict[str, bool]:
    found: dict[str, bool] = {}
    cases = {
        "game_today": [{"date": "2026-12-06T18:00:00Z"}],
        "game_another_day": [{"date": "2026-12-13T18:00:00Z"}],
        "no_events": [],
        "bad_date": [{"date": "not-a-date"}],
    }
    saved = (SCOREBOARD.status, list(SCOREBOARD.events), Clock.moment)
    Clock.moment = MOMENT
    try:
        for name, events in cases.items():
            SCOREBOARD.status = 200
            SCOREBOARD.events = events
            found[name] = tracker._check_if_games_today()
        SCOREBOARD.status = 500
        SCOREBOARD.events = []
        found["http_error"] = tracker._check_if_games_today()
        SCOREBOARD.status = 0
        found["network_error"] = tracker._check_if_games_today()
    finally:
        SCOREBOARD.status, SCOREBOARD.events, Clock.moment = saved
    return found


def _snapshot() -> dict[str, Any]:
    tracker, threads = _build()
    if not tracker.espn_records or not tracker.espn_players or not tracker.draft_boards:
        raise AssertionError("snapshots did not load")
    cadence = _cadence(tracker)
    for row in cadence:
        if "sleeps" in row:
            expect = [_expected_sleep(i + 1, True, 15) for i in range(4)]
            if row["sleeps"] != expect:
                raise AssertionError(f"retry sleeps {row['sleeps']} != {expect}")
            continue
        expect_one = _expected_sleep(0, row["games"], row["hour"])
        if row["sleep"] != expect_one:
            raise AssertionError(f"cadence {row} != {expect_one}")
    return {
        "threads": threads,
        "pinned_intervals": {
            "active_games": UPDATE_INTERVAL_ACTIVE_GAMES,
            "off_hours": UPDATE_INTERVAL_OFF_HOURS,
            "no_games": UPDATE_INTERVAL_NO_GAMES,
            "game_time_start_hour": GAME_TIME_START_HOUR,
            "game_time_end_hour": GAME_TIME_END_HOUR,
            "retry_base": RETRY_BASE_DELAY,
            "retry_max": RETRY_MAX_DELAY,
            "max_failures": MAX_CONSECUTIVE_FAILURES,
        },
        "games_today": _games_today(tracker),
        "sse": _sse(tracker),
        "cadence": cadence,
        "routes": _routes(tracker),
    }


def _check(actual: dict[str, Any], expected: dict[str, Any]) -> list[str]:
    diffs: list[str] = []
    for key in ("threads", "pinned_intervals", "games_today", "sse", "cadence"):
        if actual[key] != expected.get(key):
            diffs.append(f"{key} changed")
    got = {(row["method"], row["path"]): row for row in actual["routes"]}
    want = {(row["method"], row["path"]): row for row in expected.get("routes", [])}
    for name in sorted(set(got) | set(want)):
        if name not in want:
            diffs.append(f"new route {name[0]} {name[1]}")
        elif name not in got:
            diffs.append(f"missing route {name[0]} {name[1]}")
        elif got[name] != want[name]:
            changed = [k for k in got[name] if got[name][k] != want[name].get(k)]
            diffs.append(f"{name[0]} {name[1]}: {', '.join(changed)}")
    return diffs


def test_routes_golden() -> None:
    """Pages, downloads, SSE frames, and the update interval all match the pin."""
    actual = _snapshot()
    if os.getenv("UPDATE_ROUTE_GOLDEN") == "1":
        with open(GOLDEN, "w", encoding="utf-8") as handle:
            json.dump(actual, handle, indent=2, sort_keys=True)
            handle.write("\n")
        print(f"wrote {GOLDEN}")
        return
    with open(GOLDEN, encoding="utf-8") as handle:
        expected = json.load(handle)
    diffs = _check(actual, expected)
    if diffs:
        print("\n".join(diffs))
        raise AssertionError(f"{len(diffs)} golden mismatches")
    print(f"route golden ok ({len(actual['routes'])} responses)")


if __name__ == "__main__":
    try:
        test_routes_golden()
    except Exception as exc:
        print(f"failed: {exc}")
        sys.exit(1)
