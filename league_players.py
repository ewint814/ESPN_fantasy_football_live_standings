"""NFL players across the league's seasons: which rosters they finished on, and each person's
player stats (top scorers, best weeks, bench points, players who got away).

ESPN keeps end-of-season rosters back to 2011 and weekly rosters with lineup slots from 2018.
Finished seasons come from the saved snapshot (players_snapshot.json); the snapshot also
holds every player's season points, games and weekly points, which the draft grades use.
"""

from __future__ import annotations

import json
import logging
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from typing import Any

from espn_api.football import League

from constants import NON_STARTER_SLOTS
from espn_history import playoff_week_teams
from league_moves import best_lineup, league_end_week

logger = logging.getLogger(__name__)

FIRST_WEEKLY_YEAR = 2018
# Players fetched per season, most points first. Enough for every rostered or drafted player
# worth counting and for replacement levels.
PLAYER_LIMIT = 1500
POSITIONS = {1: "QB", 2: "RB", 3: "WR", 4: "TE", 5: "K", 16: "D/ST"}
ELIGIBLE = {
    "QB": ("QB", "OP"),
    "RB": ("RB", "RB/WR", "RB/WR/TE", "OP"),
    "WR": ("WR", "RB/WR", "WR/TE", "RB/WR/TE", "OP"),
    "TE": ("TE", "WR/TE", "RB/WR/TE", "OP"),
    "K": ("K",),
    "D/ST": ("D/ST",),
}
KICKERS_AND_DEFENSES = ("K", "D/ST")


@dataclass(frozen=True)
class PlayerSeason:
    year: int
    regular_weeks: int
    slots: tuple[tuple[str, int], ...]
    final: tuple[tuple[int, tuple[int, ...]], ...]  # team id -> player ids at season's end
    weeks: tuple[tuple[int, int, int, str, float], ...]  # (week, team id, player, slot, points)
    players: tuple[tuple[int, str, str], ...]  # (id, name, position)
    totals: tuple[tuple[int, float, int], ...]  # (id, season points, games played)
    points: tuple[tuple[int, tuple[tuple[int, float], ...]], ...]  # rostered player -> weeks


# --- reading ESPN ----------------------------------------------------------


def _player_stats(league: Any, year: int) -> list[dict[str, Any]]:
    filters = {
        "players": {
            "limit": PLAYER_LIMIT,
            "sortAppliedStatTotal": {"sortAsc": False, "sortPriority": 1, "value": f"00{year}"},
            # Without this ESPN sends a single week of the weekly splits.
            "filterStatsForTopScoringPeriodIds": {
                "value": 18,
                "additionalValue": [f"00{year}", f"10{year}"],
            },
        }
    }
    data = league.espn_request.league_get(
        params={"view": "kona_player_info", "scoringPeriodId": 0},
        headers={"x-fantasy-filter": json.dumps(filters)},
    )
    rows = []
    for entry in data.get("players", []) or []:
        player = entry.get("player", entry)
        total = None
        weeks: dict[int, float] = {}
        for stat in player.get("stats", []) or []:
            if stat.get("seasonId") != year or stat.get("statSourceId") != 0:
                continue
            if stat.get("statSplitTypeId") == 0:
                total = stat.get("appliedTotal")
            # A week he sat out comes back with no stats at all.
            elif stat.get("statSplitTypeId") == 1 and stat.get("stats"):
                weeks[int(stat["scoringPeriodId"])] = round(float(stat.get("appliedTotal") or 0), 2)
        rows.append(
            {
                "id": int(player["id"]),
                "name": str(player.get("fullName") or ""),
                "pos": POSITIONS.get(player.get("defaultPositionId"), ""),
                "pts": round(float(total or 0), 2),
                "weeks": weeks,
            }
        )
    return rows


def read_player_season(league: Any, year: int) -> PlayerSeason:
    """One season from a loaded League: final rosters first, since loading a week replaces
    each team's roster with that week's."""
    settings = league.settings
    names: dict[int, tuple[str, str]] = {}
    final = []
    for team in league.teams:
        ids = []
        for player in team.roster:
            ids.append(int(player.playerId))
            names[int(player.playerId)] = (str(player.name), str(player.position or ""))
        final.append((int(team.team_id), tuple(ids)))
    weeks: list[tuple[int, int, int, str, float]] = []
    if year >= FIRST_WEEKLY_YEAR:
        end = league_end_week(league)
        latest = int(getattr(league, "current_week", end) or end)
        for week in range(1, (min(end, latest) if end else latest) + 1):
            try:
                league.load_roster_week(week)
            except Exception as exc:
                logger.warning("Players %s week %s failed: %s", year, week, exc)
                continue
            for team in league.teams:
                for player in team.roster:
                    player_id = int(player.playerId)
                    names[player_id] = (str(player.name), str(player.position or ""))
                    points = (getattr(player, "stats", {}) or {}).get(week, {}).get("points", 0)
                    slot = str(getattr(player, "lineupSlot", "") or "")
                    weeks.append(
                        (week, int(team.team_id), player_id, slot, round(float(points or 0), 2))
                    )
    rostered = {player_id for _team, ids in final for player_id in ids}
    rostered |= {row[2] for row in weeks}
    totals = []
    points = []
    for row in _player_stats(league, year):
        names.setdefault(row["id"], (row["name"], row["pos"]))
        totals.append((row["id"], row["pts"], len(row["weeks"])))
        if row["id"] in rostered and row["weeks"]:
            points.append((row["id"], tuple(sorted(row["weeks"].items()))))
    slots = tuple(
        (slot, int(count))
        for slot, count in (getattr(settings, "position_slot_counts", {}) or {}).items()
        if count
    )
    return PlayerSeason(
        year=year,
        regular_weeks=int(settings.reg_season_count),
        slots=slots,
        final=tuple(final),
        weeks=tuple(weeks),
        players=tuple(
            (player_id, name, position) for player_id, (name, position) in sorted(names.items())
        ),
        totals=tuple(totals),
        points=tuple(points),
    )


def load_player_season(league_id: int, espn_s2: str, swid: str, year: int) -> PlayerSeason | None:
    try:
        league = League(league_id=league_id, year=year, espn_s2=espn_s2, swid=swid)
        return read_player_season(league, year)
    except Exception as exc:
        logger.warning("ESPN players %s failed: %s", year, exc)
        return None


# --- snapshot --------------------------------------------------------------


def dump_players(seasons: dict[int, PlayerSeason]) -> str:
    return json.dumps(
        [asdict(seasons[year]) for year in sorted(seasons)], separators=(",", ":"), sort_keys=True
    )


def load_players_snapshot(text: str) -> dict[int, PlayerSeason]:
    seasons = {}
    for data in json.loads(text):
        seasons[int(data["year"])] = PlayerSeason(
            year=int(data["year"]),
            regular_weeks=int(data["regular_weeks"]),
            slots=tuple((str(slot), int(count)) for slot, count in data["slots"]),
            final=tuple((int(team), tuple(int(p) for p in ids)) for team, ids in data["final"]),
            weeks=tuple(
                (int(w), int(t), int(p), str(s), float(pts)) for w, t, p, s, pts in data["weeks"]
            ),
            players=tuple((int(p), str(n), str(pos)) for p, n, pos in data["players"]),
            totals=tuple((int(p), float(pts), int(g)) for p, pts, g in data["totals"]),
            points=tuple(
                (int(p), tuple((int(w), float(v)) for w, v in weeks))
                for p, weeks in data["points"]
            ),
        )
    return seasons


# --- players and profiles --------------------------------------------------

PHASES = ("all", "regular", "playoffs", "consolation")
SIZES = ("all", "10", "12")
OUTCOME_CODES = {"title": "C", "last": "L", "loserfinal": "F", "missed": "M"}
LIST_LENGTH = 10
MIN_STARTS_PER_WEEK = 5


def year_span(years: list[int]) -> str:
    """2015, 2017, 2018, 2019 -> "2015, 2017–19"."""
    runs: list[list[int]] = []
    for year in sorted(set(years)):
        if runs and year == runs[-1][-1] + 1:
            runs[-1].append(year)
        else:
            runs.append([year])
    return ", ".join(
        str(run[0]) if len(run) == 1 else f"{run[0]}–{run[-1] % 100:02d}" for run in runs
    )


def _outcomes(titles: dict[int, Any], records: dict[int, Any]) -> dict[tuple[int, int], set[str]]:
    """(year, team id) -> title / last / loserfinal / missed."""
    outcome: dict[tuple[int, int], set[str]] = defaultdict(set)
    for year, record in records.items():
        by_name = {team.name.strip(): team.team_id for team in record.teams}
        for team in record.teams:
            if not team.seed:
                outcome[year, team.team_id].add("missed")
        title = titles.get(year)
        if title is None:
            continue
        place_of = {
            by_name[name.strip()]: place
            for place, name, _owner in title.places
            if name.strip() in by_name
        }
        if not place_of:
            champion = by_name.get(title.team_name.strip())
            if champion is not None:
                outcome[year, champion].add("title")
            continue
        last = max(place_of.values())
        for team_id, place in place_of.items():
            if place == 1:
                outcome[year, team_id].add("title")
            if place == last:
                outcome[year, team_id].add("last")
        for place, note in title.place_notes:
            if "losers' final" in note:
                for team_id, team_place in place_of.items():
                    if team_place == place:
                        outcome[year, team_id].add("loserfinal")
    return outcome


@dataclass(frozen=True)
class _WeekRow:
    year: int
    week: int
    team_id: int
    player_id: int
    slot: str
    points: float
    phase: str


def _phase(week: int, regular_weeks: int, seeded: bool) -> str:
    if week <= regular_weeks:
        return "regular"
    return "playoffs" if seeded else "consolation"


def _sizes(size: int) -> tuple[str, ...]:
    return ("all", str(size)) if str(size) in SIZES else ("all",)


def _keys(phase: str, size: int) -> list[str]:
    return [f"{p}-{s}" for p in ("all", phase) for s in _sizes(size)]


def _player_rows(
    seasons: dict[int, PlayerSeason], records: dict[int, Any], moves: dict[int, Any]
) -> list[_WeekRow]:
    """Weekly roster rows for weeks the team had a game."""
    rows = []
    for year, season in seasons.items():
        record = records.get(year)
        if record is None:
            continue
        seeded = {team.team_id: bool(team.seed) for team in record.teams}
        played = set(getattr(moves.get(year), "played", ()) or ())
        playoff = playoff_week_teams(record)
        bye_weeks = (
            {season.regular_weeks + 1, season.regular_weeks + 2}
            if len(record.teams) >= 12
            else set()
        )
        for week, team_id, player_id, slot, points in season.weeks:
            sitting = (
                week in bye_weeks
                and week in playoff
                and len(playoff[week]) < len(record.teams)
                and team_id not in playoff[week]
            )
            if sitting or (played and (week, team_id) not in played):
                continue
            phase = _phase(week, season.regular_weeks, seeded.get(team_id, False))
            rows.append(_WeekRow(year, week, team_id, player_id, slot, points, phase))
    return rows


def _flip_games(records: dict[int, Any]) -> dict[tuple[int, int, int], tuple[float, float]]:
    """(year, week, team id) -> (score, opponent's score) for regular-season games."""
    games = {}
    for year, record in records.items():
        for game in record.games:
            if game.kind != "regular" or not game.label.startswith("Week "):
                continue
            week = int(game.label.split()[1])
            games[year, week, game.home] = (game.home_score, game.away_score)
            games[year, week, game.away] = (game.away_score, game.home_score)
    return games


def _eligible(position: str, slots: dict[str, int]) -> tuple[str, ...]:
    return tuple(slot for slot in ELIGIBLE.get(position, ()) if slots.get(slot))


def players_view(
    seasons: dict[int, PlayerSeason],
    titles: dict[int, Any],
    records: dict[int, Any],
    moves: dict[int, Any],
    people: frozenset[str],
) -> dict[str, Any]:
    """Players page data: every player on an end-of-season roster with how those seasons
    ended, and each current person's profile lists for every phase and league size."""
    seasons = {year: season for year, season in seasons.items() if year in records}
    names: dict[int, tuple[str, str]] = {}
    for year in sorted(seasons):
        for player_id, name, position in seasons[year].players:
            names[player_id] = (name, position)
    person = {
        (year, team.team_id): team.person for year, record in records.items() for team in record.teams
    }
    size = {year: len(record.teams) for year, record in records.items()}
    outcome = _outcomes(titles, records)
    rows = _player_rows(seasons, records, moves)

    first_week: dict[tuple[int, int, int], int] = {}
    presence: dict[tuple[int, int, int], set[int]] = defaultdict(set)
    team_weeks: dict[tuple[int, int], set[int]] = defaultdict(set)
    last_week: dict[int, int] = {}
    for year, season in seasons.items():
        if season.weeks:
            last_week[year] = max(row[0] for row in season.weeks)
        for week, team_id, player_id, _slot, _points in season.weeks:
            key = (year, team_id, player_id)
            first_week[key] = min(first_week.get(key, week), week)
    for row in rows:
        presence[row.year, row.team_id, row.player_id].add(row.week)
        team_weeks[row.year, row.team_id].add(row.week)

    start_points: dict[int, float] = defaultdict(float)
    for row in rows:
        if row.slot not in NON_STARTER_SLOTS:
            start_points[row.player_id] += row.points

    lines: dict[int, list[list[Any]]] = defaultdict(list)
    on_team: dict[tuple[str, int], set[int]] = defaultdict(set)
    for year, season in seasons.items():
        for team_id, ids in season.final:
            who = person.get((year, team_id), "")
            codes = "".join(
                sorted(OUTCOME_CODES[o] for o in outcome.get((year, team_id), set()))
            )
            for player_id in ids:
                late = year in last_week and first_week.get((year, team_id, player_id)) == (
                    last_week[year]
                )
                lines[player_id].append([year, who, codes, int(late)])
                on_team[who, player_id].add(year)
    for year, team_id, player_id in presence:
        on_team[person.get((year, team_id), ""), player_id].add(year)

    players: list[dict[str, Any]] = []
    for player_id, seasons_on in lines.items():
        name, position = names.get(player_id, (str(player_id), ""))
        players.append(
            {
                "id": player_id,
                "n": name,
                "p": position,
                "pts": round(start_points.get(player_id, 0.0)),
                "s": sorted(seasons_on),
            }
        )
    players.sort(key=lambda row: row["n"])

    profiles = {
        who: _profile(who, rows, names, person, size, on_team, seasons, records, moves, presence,
                      team_weeks, titles)
        for who in sorted(people)
    }
    return {"players": players, "profiles": profiles, "teams": _pro_teams()}


def _pro_teams() -> dict[int, str]:
    from espn_api.football.constant import PRO_TEAM_MAP

    return {int(team_id): str(abbr).lower() for team_id, abbr in PRO_TEAM_MAP.items() if team_id}


def _profile(
    who: str,
    rows: list[_WeekRow],
    names: dict[int, tuple[str, str]],
    person: dict[tuple[int, int], str],
    size: dict[int, int],
    on_team: dict[tuple[str, int], set[int]],
    seasons: dict[int, PlayerSeason],
    records: dict[int, Any],
    moves: dict[int, Any],
    presence: dict[tuple[int, int, int], set[int]],
    team_weeks: dict[tuple[int, int], set[int]],
    titles: dict[int, Any],
) -> dict[str, Any]:
    def label(player_id: int) -> list[Any]:
        name, position = names.get(player_id, (str(player_id), ""))
        return [name, position]

    starts: dict[str, dict[int, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))
    weeks: dict[str, list[list[Any]]] = defaultdict(list)
    bench: dict[str, dict[int, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))
    for row in rows:
        if person.get((row.year, row.team_id)) != who:
            continue
        for key in _keys(row.phase, size[row.year]):
            if row.slot == "BE":
                bench[key][row.player_id][0] += row.points
                bench[key][row.player_id][1] += 1
            elif row.slot not in NON_STARTER_SLOTS:
                starts[key][row.player_id][0] += row.points
                starts[key][row.player_id][1] += 1
                weeks[key].append([*label(row.player_id), round(row.points, 1), row.year,
                                   row.week, row.player_id])

    away = _got_away(who, rows, names, person, size, seasons, records, moves, presence,
                     team_weeks)

    views: dict[str, Any] = {}
    for phase in PHASES:
        for league_size in SIZES:
            key = f"{phase}-{league_size}"
            started = starts.get(key, {})
            top = sorted(started.items(), key=lambda item: -item[1][0])
            per_week = sorted(
                (item for item in started.items() if item[1][1] >= MIN_STARTS_PER_WEEK),
                key=lambda item: -item[1][0] / item[1][1],
            )
            benched = sorted(bench.get(key, {}).items(), key=lambda item: -item[1][0])
            views[key] = {
                "top": [
                    [*label(p), round(v[0], 1), int(v[1]), round(v[0] / v[1], 1), p]
                    for p, v in top[:LIST_LENGTH]
                ],
                "per_week": [
                    [*label(p), round(v[0] / v[1], 1), int(v[1]), round(v[0], 1), p]
                    for p, v in per_week[:LIST_LENGTH]
                ],
                "week": sorted(weeks.get(key, []), key=lambda r: -r[2])[:LIST_LENGTH],
                "bench": [
                    [*label(p), round(v[0], 1), int(v[1]), p] for p, v in benched[:LIST_LENGTH]
                ],
                "away": sorted(away.get(key, []), key=lambda r: -r[6])[:LIST_LENGTH],
            }
    for league_size in SIZES:
        held = []
        for (owner, player_id), years in on_team.items():
            if owner != who:
                continue
            kept = sorted(
                y for y in years if league_size == "all" or str(size.get(y, 0)) == league_size
            )
            if kept:
                points = starts.get(f"all-{league_size}", {}).get(player_id, [0.0, 0])[0]
                held.append((player_id, kept, points))
        held.sort(key=lambda item: (-len(item[1]), -item[2], names.get(item[0], ("", ""))[0]))
        for key, keep in (("seasons", held), ("seasons_skill", [
            item for item in held if names.get(item[0], ("", ""))[1] not in KICKERS_AND_DEFENSES
        ])):
            views.setdefault(f"{key}-{league_size}", [
                [*label(p), len(years), year_span(years), p] for p, years, _ in keep[:LIST_LENGTH]
            ])
    won = sorted(
        year
        for year, title in titles.items()
        for (y, _team), owner in person.items()
        if y == year and owner == who and _champion_team(title, records.get(year)) == _team
    )
    return {"views": views, "titles": won}


def _champion_team(title: Any, record: Any) -> int | None:
    if record is None:
        return None
    for team in record.teams:
        if team.name.strip() == title.team_name.strip():
            return int(team.team_id)
    return None


def _got_away(
    who: str,
    rows: list[_WeekRow],
    names: dict[int, tuple[str, str]],
    person: dict[tuple[int, int], str],
    size: dict[int, int],
    seasons: dict[int, PlayerSeason],
    records: dict[int, Any],
    moves: dict[int, Any],
    presence: dict[tuple[int, int, int], set[int]],
    team_weeks: dict[tuple[int, int], set[int]],
) -> dict[str, list[list[Any]]]:
    """Players who left `who`'s roster mid-season, scored against what that team started.

    Each later week counts his points over the weakest starter he could have replaced
    (best lineup with him added, minus the best lineup of who actually started), never below 0.
    """
    starters: dict[tuple[int, int, int], list[_WeekRow]] = defaultdict(list)
    phase_of: dict[tuple[int, int, int], str] = {}
    holders: dict[tuple[int, int], dict[int, int]] = defaultdict(dict)
    for row in rows:
        phase_of[row.year, row.week, row.team_id] = row.phase
        if row.slot not in NON_STARTER_SLOTS:
            starters[row.year, row.week, row.team_id].append(row)
        holders[row.year, row.player_id][row.week] = row.team_id
    games = _flip_games(records)
    traded = {
        (year, piece.player_id, piece.from_team)
        for year, season in moves.items()
        for trade in getattr(season, "trades", ())
        for piece in trade.pieces
    }
    weekly_points = {
        year: {player_id: dict(points) for player_id, points in season.points}
        for year, season in seasons.items()
    }
    positions = {player_id: position for player_id, (_n, position) in names.items()}

    found: dict[str, list[list[Any]]] = defaultdict(list)
    for (year, team_id, player_id), on_weeks in presence.items():
        if person.get((year, team_id)) != who:
            continue
        last_on = max(on_weeks)
        later = sorted(w for w in team_weeks[year, team_id] if w > last_on)
        if not later:
            continue
        slots = dict(seasons[year].slots)
        eligible = _eligible(positions.get(player_id, ""), slots)
        if not eligible:
            continue
        points = weekly_points.get(year, {}).get(player_id, {})
        totals: dict[str, list[float]] = defaultdict(lambda: [0.0, 0, 0])
        for week in later:
            his = points.get(week, 0.0)
            if his <= 0:
                continue
            lineup = [
                (_eligible(positions.get(row.player_id, ""), slots), row.points)
                for row in starters[year, week, team_id]
            ]
            gain = round(
                best_lineup([*lineup, (eligible, his)], slots) - best_lineup(lineup, slots), 2
            )
            if gain <= 0:
                continue
            score = games.get((year, week, team_id))
            flipped = bool(score and score[0] < score[1] and score[0] + gain > score[1])
            for key in _keys(phase_of.get((year, week, team_id), "regular"), size[year]):
                totals[key][0] += gain
                totals[key][1] += 1
                totals[key][2] += int(flipped)
        if not totals:
            continue
        after = Counter(
            person.get((year, holder), "")
            for week, holder in holders[year, player_id].items()
            if week > last_on and holder != team_id
        )
        to = after.most_common(1)[0][0] if after else ""
        how = "traded" if (year, player_id, team_id) in traded else "dropped"
        name, position = names.get(player_id, (str(player_id), ""))
        for key, (missed, started, flipped_games) in totals.items():
            if missed >= 0.05:
                found[key].append(
                    [year, name, position, how, later[0], to, round(missed, 1), int(started),
                     int(flipped_games), player_id]
                )
    return found
