"""NFL game clocks and the live-projection math the standings use.

Currently playing comes from the ESPN scoreboard plus Sleeper's live flags.
Overtime stays live until the game is final.
"""

from __future__ import annotations

import logging
from typing import Any

import pytz
import requests

from constants import NON_STARTER_SLOTS
from espn_access import fetch_scoreboard

logger = logging.getLogger(__name__)

TEAM_ALIASES = {
    "WAS": "WSH",
    "WSH": "WAS",
    "LA": "LAR",
    "LAR": "LA",
    "JAC": "JAX",
    "JAX": "JAC",
}


def nfl_game_clocks(nfl_year: int, week: int) -> dict[str, dict[str, Any]]:
    """Merge ESPN scoreboard + Sleeper live flags for currently-playing."""
    return merge_game_clocks(espn_game_clocks(), sleeper_game_clocks(nfl_year, week))


def espn_game_clocks() -> dict[str, dict[str, Any]]:
    """Live clocks from the ESPN NFL scoreboard."""
    try:
        response = fetch_scoreboard()

        if response.status_code != 200:
            return {}

        data = response.json()
        games = data.get("events", [])
        game_clocks: dict[str, dict[str, Any]] = {}

        for game in games:
            competitors = game.get("competitions", [{}])[0].get("competitors", [])
            if len(competitors) < 2:
                continue

            team1 = competitors[0].get("team", {}).get("abbreviation", "")
            team2 = competitors[1].get("team", {}).get("abbreviation", "")

            status = game.get("status", {})
            status_type = status.get("type", {}) or {}
            clock = status.get("displayClock", "0:00")
            period = status.get("period", 1)
            game_status = status_type.get("name", "unknown")
            espn_state = str(status_type.get("state", "")).lower()  # pre, in, post
            short_detail = status_type.get("shortDetail", "") or status_type.get("detail", "")

            minutes_played = calculate_minutes_played(clock, period, game_status, espn_state)

            clock_info = {
                "clock": clock,
                "period": period,
                "status": game_status,
                "espn_state": espn_state,
                "short_detail": short_detail,
                "minutes_played": minutes_played,
                "game_progress": min(minutes_played / 60.0, 1.0),
            }

            index_clock(game_clocks, team1, clock_info)
            index_clock(game_clocks, team2, clock_info)

        return game_clocks

    except Exception:
        return {}


def sleeper_game_clocks(nfl_year: int, week: int) -> dict[str, dict[str, Any]]:
    """Live in-progress / overtime flags from Sleeper scores."""
    try:
        payload = {
            "operationName": "batch_scores",
            "variables": {},
            "query": (
                'query batch_scores { scores: scores(sport: "nfl", season_type: "regular", '
                f'season: "{nfl_year}", week: {int(week)}) '
                "{ date game_id status week metadata } }"
            ),
        }
        response = requests.post(
            "https://api.sleeper.app/graphql",
            json=payload,
            timeout=10,
            headers={"Content-Type": "application/json"},
        )
        if response.status_code != 200:
            return {}
        scores = (response.json() or {}).get("data", {}).get("scores") or []
        return clocks_from_sleeper_scores(scores)
    except Exception:
        return {}


def clocks_from_sleeper_scores(scores: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Turn Sleeper score objects into the same per-team clock map ESPN uses."""
    game_clocks: dict[str, dict[str, Any]] = {}
    for game in scores:
        clock_info = sleeper_clock_from_game(game)
        if not clock_info:
            continue
        metadata = game.get("metadata") or {}
        index_clock(game_clocks, metadata.get("home_team", ""), clock_info)
        index_clock(game_clocks, metadata.get("away_team", ""), clock_info)
    return game_clocks


def sleeper_clock_from_game(game: dict[str, Any]) -> dict[str, Any]:
    """Map one Sleeper game to clock fields, including live OT flags."""
    metadata = game.get("metadata") or {}
    in_progress = bool(metadata.get("is_in_progress"))
    is_over = bool(metadata.get("is_over"))
    is_overtime = bool(metadata.get("is_overtime"))
    if in_progress:
        state = "in"
    elif is_over or str(game.get("status") or "").lower() == "complete":
        state = "post"
    else:
        state = "pre"

    quarter_num = metadata.get("quarter_num")
    try:
        period = int(quarter_num) if quarter_num not in ("", None) else 0  # type: ignore[arg-type]
    except (TypeError, ValueError):
        period = 0
    if not period:
        if is_overtime:
            period = 5
        elif is_over:
            period = 4

    clock = str(metadata.get("time_remaining") or "0:00")
    status = str(game.get("status") or metadata.get("status") or "")
    short_detail = str(metadata.get("quarter") or "")
    minutes_played = calculate_minutes_played(clock, period or 1, status, state)
    return {
        "clock": clock,
        "period": period,
        "status": status,
        "espn_state": state,
        "short_detail": short_detail,
        "minutes_played": minutes_played,
        "game_progress": min(minutes_played / 60.0, 1.0),
        "sleeper_in_progress": in_progress,
        "sleeper_is_over": is_over,
        "sleeper_is_overtime": is_overtime,
    }


def merge_game_clocks(
    espn_clocks: dict[str, dict[str, Any]],
    sleeper_clocks: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Prefer ESPN clocks; attach Sleeper live flags. Use Sleeper if ESPN missed a team."""
    merged: dict[str, dict[str, Any]] = {}
    for team in set(espn_clocks) | set(sleeper_clocks):
        espn = espn_clocks.get(team) or {}
        sleeper = sleeper_clocks.get(team) or {}
        info = dict(espn) if espn else dict(sleeper)
        if sleeper:
            info["sleeper_in_progress"] = bool(sleeper.get("sleeper_in_progress"))
            info["sleeper_is_over"] = bool(sleeper.get("sleeper_is_over"))
            info["sleeper_is_overtime"] = bool(sleeper.get("sleeper_is_overtime"))
            if not info.get("espn_state"):
                info["espn_state"] = sleeper.get("espn_state", "")
            if not info.get("period") and sleeper.get("period"):
                info["period"] = sleeper["period"]
            if not info.get("short_detail") and sleeper.get("short_detail"):
                info["short_detail"] = sleeper["short_detail"]
        merged[team] = info
    return merged


def index_clock(dest: dict[str, dict[str, Any]], abbr: str, clock_info: dict[str, Any]) -> None:
    """Store scoreboard clock under a team abbr and common aliases."""
    if not abbr:
        return
    keys = {abbr, abbr.upper()}
    alias = TEAM_ALIASES.get(abbr.upper())
    if alias:
        keys.add(alias)
        keys.add(alias.upper())
    for key in keys:
        dest[key] = clock_info


def is_nfl_game_live(clock_data: dict[str, Any]) -> bool:
    """True when the NFL game is in progress, including overtime.

    ESPN scoreboard + Sleeper live flags both count. espn-api's
    game_played=100 (kickoff + 3 hours) is ignored.
    Live wins if either source still says the game is going.
    """
    if not clock_data:
        return False
    if clock_data.get("sleeper_in_progress") or clock_data.get("espn_state") == "in":
        return True
    if clock_data.get("espn_state") == "post" or clock_data.get("sleeper_is_over"):
        return False
    status = str(clock_data.get("status") or "").lower()
    detail = str(clock_data.get("short_detail") or "").lower()
    if "final" in status or "final" in detail:
        return False
    if "progress" in status or "halftime" in status:
        return True
    if (clock_data.get("period") or 0) >= 5:
        return True
    if clock_data.get("sleeper_is_overtime") and not clock_data.get("sleeper_is_over"):
        return True
    if "ot" in detail:
        return True
    return False


def clock_for_team(game_clocks: dict[str, dict[str, Any]], pro_team: str) -> dict[str, Any]:
    """Look up scoreboard clock data for an NFL team abbreviation."""
    if not pro_team or str(pro_team).strip() in ("", "None"):
        return {}
    if pro_team in game_clocks:
        return game_clocks[pro_team]
    target = str(pro_team).upper()
    for key in (target, TEAM_ALIASES.get(target, "")):
        if not key:
            continue
        if key in game_clocks:
            return game_clocks[key]
        for abbr, info in game_clocks.items():
            if str(abbr).upper() == key:
                return info
    return {}


def calculate_minutes_played(clock: str, period: int, status: str, espn_state: str = "") -> float:
    """Calculate minutes played in game."""
    try:
        status_lower = (status or "").lower()
        state = (espn_state or "").lower()

        # Do not treat STATUS_END_PERIOD as final — that fires between quarters and before OT
        if state == "post" or "final" in status_lower:
            return 70.0 if "overtime" in status_lower else 60.0

        if state == "pre" or any(
            word in status_lower for word in ["scheduled", "pregame", "upcoming"]
        ):
            return 0.0

        remaining_in_period = 0.0
        if ":" in clock:
            parts = clock.split(":")
            if len(parts) == 2:
                minutes = int(parts[0])
                seconds = int(parts[1])
                remaining_in_period = minutes + seconds / 60.0

        # NFL OT is period 5+, 10-minute periods
        period_length = 10.0 if period >= 5 else 15.0
        regulation_minutes = 60.0
        if period >= 5:
            ot_completed = max(0, period - 5)
            minutes_in_ot = period_length - remaining_in_period
            return regulation_minutes + (ot_completed * period_length) + minutes_in_ot

        completed_quarters = max(0, period - 1)
        minutes_in_current_quarter = 15.0 - remaining_in_period
        return (completed_quarters * 15.0) + minutes_in_current_quarter

    except Exception:
        return 30.0


def calculate_live_projection(pre_game: float, current: float, minutes: float) -> float:
    """ESPN in-game player projection.

    Points already scored, plus the pregame projection scaled by regulation
    time still left. This is the fantasycast formula (not a pace blend).
    Before kickoff the result is the pregame line. After regulation,
    including overtime, it is points already scored.
    """
    try:
        current = max(float(current or 0.0), 0.0)
        pre_game = max(float(pre_game or 0.0), 0.0)
        minutes = max(float(minutes or 0.0), 0.0)

        if minutes <= 0:
            return pre_game
        if minutes >= 60:
            return current

        remaining = (60.0 - minutes) / 60.0
        return current + (pre_game * remaining)

    except Exception as e:
        logger.debug(f"Projection calculation error: {e}, returning pre_game: {pre_game}")
        return max(pre_game, current, 0.0)


def espn_live_team_projection(espn_projected: Any) -> float | None:
    """ESPN matchup live total (totalProjectedPointsLive), or None if absent.

    Box scores expose this as home_projected / away_projected. ESPN uses
    the league's scoring settings, and the value updates during games.
    Missing data comes through as -1.
    """
    try:
        value = float(espn_projected)
    except (TypeError, ValueError):
        return None
    if value < 0:
        return None
    return value


def format_kickoff(player: Any, eastern: Any) -> str:
    """Format a player's NFL kickoff time in Eastern Time."""
    game_date = getattr(player, "game_date", None)
    if not game_date:
        return ""
    try:
        if getattr(game_date, "tzinfo", None) is None:
            game_date = pytz.UTC.localize(game_date)
        et = game_date.astimezone(eastern)
        hour = et.strftime("%I").lstrip("0") or "0"
        return str(et.strftime(f"%a {hour}:%M %p ET"))
    except Exception:
        return ""


def player_status_flags(player: Any) -> dict[str, Any]:
    """Injury / bye flags for preview UI."""
    on_bye = bool(getattr(player, "on_bye_week", False))
    injury = getattr(player, "injuryStatus", None) or getattr(player, "injury_status", None)
    if injury in (True, "True"):
        injury = "INJ"
    if isinstance(injury, str):
        injury = injury.strip().upper()
    else:
        injury = ""
    if injury in ("ACTIVE", "HEALTHY", "N/A", "NONE"):
        injury = ""
    return {"on_bye": on_bye, "injury": injury or ""}


def is_starter_slot(player: Any) -> bool:
    """False for bench and IR slots — they are not yet-to-play starters."""
    slot = (
        str(getattr(player, "slot_position", None) or getattr(player, "lineupSlot", None) or "")
        .strip()
        .upper()
    )
    if not slot:
        return True
    if slot in NON_STARTER_SLOTS or slot.startswith("IR"):
        return False
    return True


def player_detail(player: Any, points: float, projection: float, eastern: Any) -> dict[str, Any]:
    flags = player_status_flags(player)
    return {
        "name": getattr(player, "name", "Unknown"),
        "points": float(points or 0.0),
        "projection": float(projection or 0.0),
        "kickoff": format_kickoff(player, eastern),
        "injury": flags["injury"],
        "on_bye": flags["on_bye"],
    }
