"""Rivals: every meeting between two people, and ESPN box scores for games since 2019.

ESPN only keeps lineups from 2019 on, so older games show the final score only.
Box scores come from ESPN on demand; a finished week never changes, so callers can
cache them for good.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

import pytz

from constants import NON_STARTER_SLOTS
from league_rules import fifth_place_week
from league_stats import SeasonRecord

BOX_SCORE_FIRST_YEAR = 2019
EASTERN = pytz.timezone("America/New_York")

# ESPN app order; anything else (OP, IDP slots) follows in the order ESPN sends it.
SLOT_ORDER = ("QB", "RB", "WR", "TE", "RB/WR/TE", "WR/TE", "RB/WR", "OP", "D/ST", "K")
SLOT_NAMES = {"RB/WR/TE": "FLEX", "WR/TE": "W/T", "RB/WR": "R/W"}


def rivals_json(records: dict[int, SeasonRecord]) -> str:
    """Every game and each season's teams, for the page script.

    games: [year, kind, label, home team id, away team id, home score, away score]
    teams: year -> team id -> [team name, person, record]
    """
    games: list[list[Any]] = []
    teams: dict[str, dict[str, list[str]]] = {}
    for year in sorted(records):
        record = records[year]
        teams[str(year)] = {
            str(team.team_id): [
                team.name,
                team.person,
                f"{team.wins}-{team.losses}" + (f"-{team.ties}" if team.ties else ""),
            ]
            for team in record.teams
        }
        for game in record.games:
            if fifth_place_week(game.label):
                continue
            games.append(
                [
                    year,
                    game.kind,
                    game.label,
                    game.home,
                    game.away,
                    round(game.home_score, 2),
                    round(game.away_score, 2),
                ]
            )
    payload = {"games": games, "teams": teams, "boxFrom": BOX_SCORE_FIRST_YEAR}
    return json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")


@dataclass(frozen=True)
class BoxPlayer:
    name: str
    position: str
    pro_team: str
    game: str
    points: float
    projected: float


@dataclass(frozen=True)
class BoxRow:
    slot: str
    a: BoxPlayer | None
    b: BoxPlayer | None


@dataclass(frozen=True)
class BoxWeek:
    week: int
    a_points: float
    b_points: float
    a_projected: float
    b_projected: float
    starters: tuple[BoxRow, ...]
    bench: tuple[BoxRow, ...]


def _kickoff(player: Any) -> str:
    """'Sun 1:00 PM vs CAR' in Eastern time, or 'BYE'."""
    if getattr(player, "on_bye_week", False):
        return "BYE"
    opponent = getattr(player, "pro_opponent", "") or ""
    when = getattr(player, "game_date", None)
    if not isinstance(when, datetime):
        return f"vs {opponent}" if opponent and opponent != "None" else ""
    # espn_api builds game_date with fromtimestamp: naive, in the server's local zone.
    local = when.astimezone() if when.tzinfo is None else when
    text = local.astimezone(EASTERN).strftime("%a %-I:%M %p")
    return f"{text} vs {opponent}" if opponent and opponent != "None" else text


def _player(player: Any) -> BoxPlayer:
    return BoxPlayer(
        name=str(getattr(player, "name", "")),
        position=str(getattr(player, "position", "")),
        pro_team=str(getattr(player, "proTeam", "") or ""),
        game=_kickoff(player),
        points=round(float(getattr(player, "points", 0) or 0), 2),
        projected=round(float(getattr(player, "projected_points", 0) or 0), 2),
    )


def _slot_key(slot: str) -> tuple[int, str]:
    return (SLOT_ORDER.index(slot), "") if slot in SLOT_ORDER else (len(SLOT_ORDER), slot)


def _pair_rows(a: list[Any], b: list[Any], starters: bool) -> tuple[BoxRow, ...]:
    """Line both lineups up slot by slot; bench players pair up by points."""
    if not starters:
        left = sorted(a, key=lambda player: -float(player.points or 0))
        right = sorted(b, key=lambda player: -float(player.points or 0))
        return tuple(
            BoxRow(
                "BE",
                _player(left[i]) if i < len(left) else None,
                _player(right[i]) if i < len(right) else None,
            )
            for i in range(max(len(left), len(right)))
        )
    slots = sorted(
        {player.slot_position for player in a} | {player.slot_position for player in b},
        key=_slot_key,
    )
    rows: list[BoxRow] = []
    for slot in slots:
        mine = [player for player in a if player.slot_position == slot]
        theirs = [player for player in b if player.slot_position == slot]
        for i in range(max(len(mine), len(theirs))):
            rows.append(
                BoxRow(
                    SLOT_NAMES.get(slot, slot),
                    _player(mine[i]) if i < len(mine) else None,
                    _player(theirs[i]) if i < len(theirs) else None,
                )
            )
    return tuple(rows)


def _team_id(team: Any) -> int:
    return int(getattr(team, "team_id", team) or 0)


def box_week(box: Any, week: int, team_a: int) -> BoxWeek:
    """One ESPN box score, with team_a on the left."""
    flip = _team_id(box.home_team) != team_a
    a_lineup = list(box.away_lineup if flip else box.home_lineup)
    b_lineup = list(box.home_lineup if flip else box.away_lineup)

    def split(lineup: list[Any]) -> tuple[list[Any], list[Any]]:
        on = [player for player in lineup if player.slot_position not in NON_STARTER_SLOTS]
        off = [player for player in lineup if player.slot_position in NON_STARTER_SLOTS]
        return on, off

    a_on, a_off = split(a_lineup)
    b_on, b_off = split(b_lineup)

    def total(players: list[Any], field: str) -> float:
        return round(sum(float(getattr(player, field, 0) or 0) for player in players), 2)

    return BoxWeek(
        week=week,
        a_points=total(a_on, "points"),
        b_points=total(b_on, "points"),
        a_projected=total(a_on, "projected_points"),
        b_projected=total(b_on, "projected_points"),
        starters=_pair_rows(a_on, b_on, True),
        bench=_pair_rows(a_off, b_off, False),
    )


def _find(boxes: list[Any], pair: set[int]) -> Any | None:
    for box in boxes:
        if {_team_id(box.home_team), _team_id(box.away_team)} == pair:
            return box
    return None


def matchup_weeks(
    settings: Any,
    box_scores: Callable[[int], list[Any]],
    kind: str,
    label: str,
    team_a: int,
    team_b: int,
    meeting: int = 0,
) -> list[BoxWeek]:
    """Each scoring week of one game, or [] if ESPN doesn't have it.

    meeting: which of this pair's postseason games that year (0 = first), since two
    teams can meet twice in one consolation bracket.
    """
    periods: dict[str, list[int]] = {
        str(key): sorted(int(week) for week in weeks)
        for key, weeks in (getattr(settings, "matchup_periods", {}) or {}).items()
    }
    pair = {team_a, team_b}
    if kind == "regular":
        number = label.split()[-1]
        if not number.isdigit():
            return []
        candidates = [periods.get(number, [int(number)])]
    else:
        regular = int(getattr(settings, "reg_season_count", 0) or 0)
        candidates = [periods[key] for key in sorted(periods, key=int) if int(key) > regular]
    if "(2 weeks)" in label:
        return _two_week_boxes(candidates, box_scores, pair, team_a)
    seen = 0
    for weeks in candidates:
        if not weeks:
            continue
        first = _find(box_scores(weeks[0]), pair)
        if first is None:
            continue
        if kind != "regular" and seen < meeting:
            seen += 1
            continue
        out = [box_week(first, weeks[0], team_a)]
        for week in weeks[1:]:
            box = _find(box_scores(week), pair)
            if box is not None:
                out.append(box_week(box, week, team_a))
        return out
    return []


def _two_week_boxes(
    candidates: list[list[int]],
    box_scores: Callable[[int], list[Any]],
    pair: set[int],
    team_a: int,
) -> list[BoxWeek]:
    """Both scoring weeks of a two-week game, even when ESPN stores them apart."""
    if any(len(group) > 1 for group in candidates):
        for weeks in candidates:
            if len(weeks) < 2 or _find(box_scores(weeks[0]), pair) is None:
                continue
            out: list[BoxWeek] = []
            for week in weeks:
                box = _find(box_scores(week), pair)
                if box is not None:
                    out.append(box_week(box, week, team_a))
            return out
    weeks = sorted({week for group in candidates for week in group})
    found: list[BoxWeek] = []
    for week in weeks:
        box = _find(box_scores(week), pair)
        if box is None:
            if found:
                break
            continue
        found.append(box_week(box, week, team_a))
    return found


def weeks_to_dict(weeks: list[BoxWeek]) -> dict[str, Any]:
    return {"weeks": [asdict(week) for week in weeks]}
