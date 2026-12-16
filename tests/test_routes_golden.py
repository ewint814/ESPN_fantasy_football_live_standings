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
    LATE_NIGHT_END_HOUR,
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
    import jobs

    appmod.datetime = Clock  # type: ignore[misc]
    jobs.datetime = Clock  # type: ignore[misc]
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
        "/badges",
        "/badges?p=Nobody&locked=1",
        "/history/data.json",
        "/rivals",
        "/rivals/game.json",
        "/rivals/game.json?year=abc",
        "/rivals/game.json?year=2024&a=1&b=2&n=1&kind=regular&label=Week%201",
        "/recap",
        "/recap?week=1",
        "/recap/week.json?year=2026&week=1",
        "/recap/week.json?year=2024&week=1",
        "/recap/ranks.json?kind=high&scope=regular&grain=week&since=0",
        "/recap/ranks.json?kind=nope&scope=regular&grain=week&since=0",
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
        "/team",
        "/team?p=Joe&kind=regular&sort=years&more=1",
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


def _expected_sleep(failures: int, games: bool, when: datetime) -> int:
    """The cadence, written out as numbers. Sunday and Monday stay fast until 1am ET."""
    if failures > 0:
        return min(
            RETRY_MAX_DELAY, RETRY_BASE_DELAY * (2 ** min(failures, MAX_CONSECUTIVE_FAILURES))
        )
    late_night = when.hour < LATE_NIGHT_END_HOUR and when.weekday() in (0, 1)
    fast = late_night or GAME_TIME_START_HOUR <= when.hour <= GAME_TIME_END_HOUR
    if games and fast:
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

    def run(failures_before_stop: int, games: bool, when: datetime) -> list[int]:
        sleeps: list[int] = []
        Clock.moment = when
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
                when = datetime(2026, 12, 6, hour, 0, 0)
                slept = run(0, games, when)
                rows.append({"failures": 0, "games": games, "hour": hour, "sleep": slept[0]})
        # Dec 6 2026 is a Sunday. These are the nights that stay on 10 seconds past midnight.
        tails = (
            (datetime(2026, 12, 7, 0, 30), True, 10),  # Monday 12:30am, still Sunday night
            (datetime(2026, 12, 7, 1, 0), True, 30),  # Monday 1:00am, back to off-hours
            (datetime(2026, 12, 8, 0, 30), True, 10),  # Tuesday 12:30am, still Monday night
            (datetime(2026, 12, 8, 1, 0), True, 30),
            (
                datetime(2026, 12, 9, 0, 30),
                True,
                30,
            ),  # Wednesday 12:30am, Tuesday night stops at midnight
            (
                datetime(2026, 12, 11, 0, 30),
                True,
                30,
            ),  # Friday 12:30am, Thursday night stops at midnight
            (datetime(2026, 12, 7, 0, 30), False, 120),
        )
        for when, games, want in tails:
            slept = run(0, games, when)
            if slept[0] != want:
                raise AssertionError(f"{when} games={games}: {slept[0]} != {want}")
            rows.append(
                {
                    "at": when.isoformat(timespec="minutes"),
                    "failures": 0,
                    "games": games,
                    "sleep": slept[0],
                }
            )
        slept = run(4, True, datetime(2026, 12, 6, 15, 0, 0))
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
    saved = (
        SCOREBOARD.status,
        list(SCOREBOARD.events),
        Clock.moment,
        tracker.games_check_date,
        tracker.games_today_cache,
    )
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
        # Monday 12:30am ET is still Sunday's slate. Tuesday 12:30am is still Monday's.
        SCOREBOARD.status = 200
        Clock.moment = datetime(2026, 12, 7, 0, 30)
        SCOREBOARD.events = [{"date": "2026-12-07T01:20:00Z"}]  # Sunday 8:20pm ET
        found["sunday_night_after_midnight"] = tracker._check_if_games_today()
        SCOREBOARD.events = [{"date": "2026-12-08T01:15:00Z"}]  # Monday 8:15pm ET
        found["monday_game_during_sunday_slate"] = tracker._check_if_games_today()
        Clock.moment = datetime(2026, 12, 8, 0, 30)
        found["monday_night_after_midnight"] = tracker._check_if_games_today()
        Clock.moment = datetime(2026, 12, 11, 0, 30)
        SCOREBOARD.events = [{"date": "2026-12-11T01:15:00Z"}]  # Thursday 8:15pm ET
        found["thursday_night_after_midnight"] = tracker._check_if_games_today()
        # The cache key is the slate, so Monday morning must not keep Sunday night's answer.
        tracker.games_check_date = None
        tracker.games_today_cache = None
        Clock.moment = datetime(2026, 12, 7, 0, 30)
        SCOREBOARD.events = [{"date": "2026-12-07T01:20:00Z"}]
        found["cache_sunday_night"] = tracker._check_if_games_today_cached()
        Clock.moment = datetime(2026, 12, 7, 8, 0)
        SCOREBOARD.events = []
        found["cache_monday_morning"] = tracker._check_if_games_today_cached()
        expect = {
            "sunday_night_after_midnight": True,
            "monday_game_during_sunday_slate": False,
            "monday_night_after_midnight": True,
            "thursday_night_after_midnight": False,
            "cache_sunday_night": True,
            "cache_monday_morning": False,
        }
        for name, want in expect.items():
            if found[name] != want:
                raise AssertionError(f"{name}: {found[name]} != {want}")
    finally:
        (
            SCOREBOARD.status,
            SCOREBOARD.events,
            Clock.moment,
            tracker.games_check_date,
            tracker.games_today_cache,
        ) = saved
    return found


def _snapshot() -> dict[str, Any]:
    tracker, threads = _build()
    if not tracker.espn_records or not tracker.espn_players or not tracker.draft_boards:
        raise AssertionError("snapshots did not load")
    cadence = _cadence(tracker)
    for row in cadence:
        if "sleeps" in row:
            expect = [_expected_sleep(i + 1, True, datetime(2026, 12, 6, 15)) for i in range(4)]
            if row["sleeps"] != expect:
                raise AssertionError(f"retry sleeps {row['sleeps']} != {expect}")
            continue
        if "at" in row:
            when = datetime.fromisoformat(row["at"])
        else:
            when = datetime(2026, 12, 6, row["hour"])
        expect_one = _expected_sleep(0, row["games"], when)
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
            "late_night_end_hour": LATE_NIGHT_END_HOUR,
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
