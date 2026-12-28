"""Background loops: scores, history, moves, players, power, and warm-up.

The bodies used to live on FantasyTracker. They were moved here and deleted
from the class. Each loop still runs on that same object.
"""

from __future__ import annotations

import ctypes
import gc
import json
import logging
import os
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any

import pytz

from constants import (
    GAME_TIME_END_HOUR,
    GAME_TIME_START_HOUR,
    LATE_NIGHT_END_HOUR,
    MAX_CONSECUTIVE_FAILURES,
    MOVES_REFRESH_SECONDS,
    POWER_REFRESH_SECONDS,
    RETRY_BASE_DELAY,
    RETRY_MAX_DELAY,
    UPDATE_INTERVAL_ACTIVE_GAMES,
    UPDATE_INTERVAL_NO_GAMES,
    UPDATE_INTERVAL_OFF_HOURS,
)
from espn_history import load_season, load_snapshot
from league_drafts import load_draft_snapshot
from league_history import SEASONS
from league_moves import load_moves, load_moves_snapshot
from league_players import load_player_season, load_players_snapshot
from league_recap import Recap, dump_recaps, load_recaps
from league_rules import regular_weeks_for, rules_for
from pick_odds import Settings
from power_rankings import PowerSnapshot, dump_power, load_power

logger = logging.getLogger(__name__)


def release_memory() -> None:
    """Give back memory ESPN downloads have finished using.

    Python frees those objects, and the process can keep the empty space.
    On this Linux host that space is returned to the system.
    """
    gc.collect()
    try:
        trim = ctypes.CDLL("libc.so.6").malloc_trim
    except (OSError, AttributeError):
        return
    trim(0)


ROOT = os.path.dirname(os.path.abspath(__file__))
SNAPSHOT_FILE = "history_snapshot.json"
MOVES_SNAPSHOT_FILE = "moves_snapshot.json"
PLAYERS_SNAPSHOT_FILE = "players_snapshot.json"
DRAFT_SNAPSHOT_FILE = "draft_snapshot.json"
RECAP_SNAPSHOT_FILE = "recap_snapshot.json"
POWER_SNAPSHOT_FILE = "power_snapshot.json"
WARM_SECONDS = 60


def slate_date(now_et: datetime) -> date:
    """The football day this moment belongs to, in Eastern time.

    Before 1:00am ET on Monday the day is still Sunday, and before 1:00am ET
    on Tuesday it is still Monday, so a night game keeps its slate after midnight.
    """
    if now_et.hour < LATE_NIGHT_END_HOUR and now_et.weekday() in (0, 1):
        return (now_et - timedelta(days=1)).date()
    return now_et.date()


def in_fast_window(now_et: datetime) -> bool:
    """True when scores update every 10 seconds.

    Noon through 11pm ET on any day, plus midnight until 1:00am ET after Sunday
    or Monday.
    """
    if now_et.hour < LATE_NIGHT_END_HOUR and now_et.weekday() in (0, 1):
        return True
    return GAME_TIME_START_HOUR <= now_et.hour <= GAME_TIME_END_HOUR


def update_scores(tracker: Any) -> None:
    """Background function with aggressive real-time updates."""
    consecutive_failures = 0

    while True:
        try:
            old_scores = json.dumps(tracker.live_scores, sort_keys=True)
            tracker.live_scores = tracker._get_live_scores()
            tracker.last_update = datetime.now(pytz.UTC)  # Store as UTC
            new_scores = json.dumps(tracker.live_scores, sort_keys=True)

            if old_scores != new_scores:
                tracker.data_changed = True
                logger.info("📊 Scores updated - pushing to clients")

            consecutive_failures = 0
            tracker.api_error = None
            tracker._kick_live()

        except Exception as e:
            consecutive_failures += 1
            logger.error(f"❌ Update failed (attempt {consecutive_failures}): {e}")

            if "429" in str(e) or "rate" in str(e).lower():
                tracker.api_error = "⚠️ API rate limited"
            elif consecutive_failures > MAX_CONSECUTIVE_FAILURES:
                tracker.api_error = f"⚠️ Connection issues ({consecutive_failures} failures)"

        # 10s from noon to 11pm ET, and until 1am after Sunday or Monday.
        now = datetime.now(tracker.eastern)
        has_games = tracker._check_if_games_today_cached()
        is_game_time = in_fast_window(now)

        if consecutive_failures > 0:
            sleep_time = min(
                RETRY_MAX_DELAY,
                RETRY_BASE_DELAY * (2 ** min(consecutive_failures, MAX_CONSECUTIVE_FAILURES)),
            )
        elif has_games and is_game_time:
            sleep_time = UPDATE_INTERVAL_ACTIVE_GAMES
        elif has_games:
            sleep_time = UPDATE_INTERVAL_OFF_HOURS
        else:
            sleep_time = UPDATE_INTERVAL_NO_GAMES

        time.sleep(sleep_time)


def power_loop(tracker: Any) -> None:
    while True:
        try:
            tracker._refresh_power()
        except Exception as exc:
            logger.warning("Power rankings failed: %s", exc)
            tracker.power_error = "ESPN isn't answering right now. Try again in a minute."
        finally:
            tracker.power_building = False
        time.sleep(POWER_REFRESH_SECONDS)


def load_history_then_moves(tracker: Any) -> None:
    load_history_snapshot(tracker)
    threading.Thread(target=tracker._power_loop, daemon=True).start()
    fill_history_from_espn(tracker)
    load_espn_moves(tracker)
    release_memory()
    while True:
        time.sleep(MOVES_REFRESH_SECONDS)
        load_moves_year(tracker, tracker.nfl_year)
        load_history_year(tracker, tracker.nfl_year)


def players_loop(tracker: Any) -> None:
    """Snapshots first, then ESPN for missing finished seasons and this season, hourly."""
    try:
        with open(os.path.join(ROOT, DRAFT_SNAPSHOT_FILE), encoding="utf-8") as handle:
            tracker.draft_boards = load_draft_snapshot(handle.read())
    except Exception as exc:
        logger.warning("Draft snapshot failed: %s", exc)
    try:
        with open(os.path.join(ROOT, PLAYERS_SNAPSHOT_FILE), encoding="utf-8") as handle:
            saved = load_players_snapshot(handle.read())
        tracker.espn_players = {
            year: season for year, season in saved.items() if year < tracker.nfl_year
        }
    except Exception as exc:
        logger.warning("Players snapshot failed: %s", exc)
    while True:
        try:
            if (
                tracker.config.espn_league_id
                and tracker.config.espn_s2
                and tracker.config.espn_swid
            ):
                first = min(season.year for season in SEASONS)
                for year in range(first, tracker.nfl_year + 1):
                    if year in tracker.espn_players and year < tracker.nfl_year:
                        continue
                    season = load_player_season(
                        int(tracker.config.espn_league_id),
                        tracker.config.espn_s2,
                        tracker.config.espn_swid,
                        year,
                    )
                    if season is not None:
                        tracker.espn_players = {**tracker.espn_players, year: season}
                        tracker.players_version += 1
        except Exception as exc:
            logger.warning("ESPN players failed: %s", exc)
        finally:
            tracker.players_loading = False
            release_memory()
        time.sleep(MOVES_REFRESH_SECONDS)


def _warm_once(tracker: Any) -> None:
    # ESPN first, so a recap tap is already stored before the slower pages are built.
    league = tracker._recap_league()
    if league is not None:
        weeks = tracker._finished_weeks(league, refresh=True)
        tracker._warm_recaps(league, weeks)
    from routes_season import warm_ranks

    try:
        warm_ranks(tracker)
    except Exception as exc:
        logger.warning("Recap ranks failed: %s", exc)
    from routes_league import prime_pages

    prime_pages(tracker)
    tracker._drafts_view()
    tracker._players_view()
    state = tracker._pick_state()
    if state is not None:
        tracker._pick_board(state, (), Settings.read("", "", ""), False, False)


def warm_loop(tracker: Any) -> None:
    """Build the slow views in the background so the first click doesn't wait for them."""
    booted = False
    while True:
        try:
            _warm_once(tracker)
        except Exception as exc:
            logger.warning("Warm-up failed: %s", exc)
        if not booted:
            release_memory()
            booted = True
        time.sleep(WARM_SECONDS)


def load_history_year(tracker: Any, year: int) -> None:
    """This season's final places, once ESPN has every playoff game.

    Until then nothing is kept, so career totals stay on finished seasons.
    """
    if year in tracker.espn_titles and tracker.espn_titles[year].places:
        return
    if (
        not tracker.config.espn_league_id
        or not tracker.config.espn_s2
        or not tracker.config.espn_swid
    ):
        return
    title, record = load_season(
        int(tracker.config.espn_league_id),
        tracker.config.espn_s2,
        tracker.config.espn_swid,
        year,
    )
    if title is None or not title.places or record is None:
        return
    tracker.espn_titles = {**tracker.espn_titles, year: title}
    tracker.espn_records = {**tracker.espn_records, year: record}


def load_moves_year(tracker: Any, year: int) -> None:
    if (
        not tracker.config.espn_league_id
        or not tracker.config.espn_s2
        or not tracker.config.espn_swid
    ):
        return
    season = load_moves(
        int(tracker.config.espn_league_id),
        tracker.config.espn_s2,
        tracker.config.espn_swid,
        year,
    )
    if season is not None:
        tracker.espn_moves = {**tracker.espn_moves, year: season}


def load_espn_moves(tracker: Any) -> None:
    """Saved seasons first, then ESPN for the rest, oldest first, and this season last."""
    snapshot = os.path.join(ROOT, MOVES_SNAPSHOT_FILE)
    if os.path.exists(snapshot):
        try:
            with open(snapshot, encoding="utf-8") as handle:
                saved = load_moves_snapshot(handle.read())
            tracker.espn_moves = {
                year: season for year, season in saved.items() if year < tracker.nfl_year
            }
        except Exception as exc:
            logger.warning("Moves snapshot failed: %s", exc)
    try:
        if (
            not tracker.config.espn_league_id
            or not tracker.config.espn_s2
            or not tracker.config.espn_swid
        ):
            return
        first = min(season.year for season in SEASONS)
        for year in range(first, tracker.nfl_year + 1):
            if year in tracker.espn_moves:
                continue
            load_moves_year(tracker, year)
        logger.info("ESPN moves loaded for %s seasons", len(tracker.espn_moves))
    except Exception as exc:
        logger.warning("ESPN moves failed: %s", exc)
    finally:
        tracker.moves_loading = False


def load_recap_snapshot(tracker: Any) -> None:
    """Finished weeks saved with the deploy. A fresh process can show them before ESPN answers."""
    path = os.path.join(ROOT, RECAP_SNAPSHOT_FILE)
    if not os.path.exists(path):
        return
    try:
        with open(path, encoding="utf-8") as handle:
            loaded = load_recaps(handle.read())
    except Exception as exc:
        logger.warning("Recap snapshot failed: %s", exc)
        return
    now = time.monotonic()
    with tracker.recap_lock:
        for key, recap in loaded.items():
            year, week = key
            regular = regular_weeks_for(year)
            # A 12-team bye week has ten scores. Twelve means ESPN's bye pairing was saved.
            if (
                rules_for(year).byes
                and week in (regular + 1, regular + 2)
                and len(recap.scores) > 10
            ):
                continue
            tracker.recaps[key] = recap
            tracker.recap_checked[key] = now


def load_power_snapshot(tracker: Any) -> None:
    """Finished power-ranking weeks saved with the deploy. A fresh process reuses them."""
    tracker.power_snapshot = None
    path = os.path.join(ROOT, POWER_SNAPSHOT_FILE)
    if not os.path.exists(path):
        return
    try:
        with open(path, encoding="utf-8") as handle:
            snap = load_power(handle.read())
    except Exception as exc:
        logger.warning("Power snapshot failed: %s", exc)
        return
    if snap.year != tracker.nfl_year:
        logger.info("Power snapshot is %s; this season is %s", snap.year, tracker.nfl_year)
        return
    tracker.power_snapshot = snap
    if snap.views:
        tracker.power_views = dict(snap.views)
        tracker.power_building = False


def save_power_snapshot(snap: PowerSnapshot) -> None:
    path = os.path.join(ROOT, POWER_SNAPSHOT_FILE)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(dump_power(snap))
    os.replace(temporary, path)


def save_recap_snapshot(recaps: dict[tuple[int, int], Recap]) -> None:
    path = os.path.join(ROOT, RECAP_SNAPSHOT_FILE)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(dump_recaps(recaps))
    os.replace(temporary, path)


def load_history_snapshot(tracker: Any) -> None:
    """Finished seasons from the saved file, so pages can open before ESPN answers."""
    snapshot = os.path.join(ROOT, SNAPSHOT_FILE)
    if not os.path.exists(snapshot):
        return
    try:
        with open(snapshot, encoding="utf-8") as handle:
            tracker.espn_titles, tracker.espn_records = load_snapshot(handle.read())
    except Exception as exc:
        logger.warning("History snapshot failed: %s", exc)


def fill_history_from_espn(tracker: Any) -> None:
    """ESPN for any finished year the snapshot lacks, then this season once it is final."""
    if (
        not tracker.config.espn_league_id
        or not tracker.config.espn_s2
        or not tracker.config.espn_swid
    ):
        return
    try:
        first = min(season.year for season in SEASONS)
        for year in range(first, tracker.nfl_year):
            if year in tracker.espn_records:
                continue
            title, record = load_season(
                int(tracker.config.espn_league_id),
                tracker.config.espn_s2,
                tracker.config.espn_swid,
                year,
            )
            if title is not None:
                tracker.espn_titles = {**tracker.espn_titles, year: title}
            if record is not None:
                tracker.espn_records = {**tracker.espn_records, year: record}
        load_history_year(tracker, tracker.nfl_year)
        logger.info("ESPN history loaded for %s seasons", len(tracker.espn_records))
    except Exception as exc:
        logger.warning("ESPN history failed: %s", exc)


def load_espn_history(tracker: Any) -> None:
    """Past seasons from the saved snapshot, then ESPN for any year it lacks."""
    load_history_snapshot(tracker)
    fill_history_from_espn(tracker)
