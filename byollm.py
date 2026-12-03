"""BYOLLM (bring your own LLM): the league's data as one JSON file for any AI chat.

Every section names the site page it backs. A new page gets a section here, and
tests/test_byollm.py fails while any page has none, so the export keeps up with the site.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields, is_dataclass
from datetime import date, datetime
from typing import Any

from espn_history import Title
from league_history import finishes, ring_counts
from league_moves import SeasonMoves, moves_view
from league_recap import Recap
from league_rules import rules_for
from league_stats import SeasonRecord, head_to_head, stats_view
from league_streaks import streaks_board
from pick_odds import PickState

FORMAT_VERSION = 1
TOP_HALF_WINNERS = 6

ABOUT = (
    "Data from the Schmacked fantasy football league site (ESPN league, 2011 to now). "
    "Each top-level key below 'readme' is one section; readme.sections explains each one "
    "and readme.fields explains the less obvious fields. People are the league's names "
    "for each manager, the same across seasons even when ESPN team names change. "
    "Times are US Eastern. Points are fantasy points as ESPN scored them."
)

FIELDS: dict[str, str] = {
    "kind": "regular = regular season; winners = winners' bracket; losers = losers' bracket.",
    "round": "Week number for regular-season games, the bracket round for playoff games.",
    "top_half": "From 2023 each week also counts as a second game: the 6 highest scores win.",
    "best_possible": "Most points the roster could have started that week (best lineup).",
    "left_on_bench": "best_possible minus points actually started.",
    "how": "WAIVER (claimed on waivers) or FREEAGENT (picked up as a free agent).",
    "faab_bid": "Free-agent budget dollars bid on the pickup.",
    "strength": "Power model's expected points per week for the team.",
    "playoffs / bye / title": "Simulated odds, in percent.",
    "in_progress": "This season isn't finished; its numbers change every week.",
    "standings.rank": "Order by wins, then losses, then points. Playoff seeding has its own "
    "rules by year (see league.rules); the power section has playoff odds.",
    "seed": "Playoff seed, when the team made the winners' bracket.",
}


@dataclass(frozen=True)
class Sources:
    """Everything the site has loaded. Pages and the export read the same data."""

    titles: Mapping[int, Title]
    records: Mapping[int, SeasonRecord]  # finished seasons
    current: SeasonRecord | None  # this season so far
    moves: Mapping[int, SeasonMoves]
    active: frozenset[str]
    power: list[dict[str, Any]]
    power_year: int
    recaps: Mapping[int, Recap | None]  # this season's weeks
    picks: PickState | None
    live: list[dict[str, Any]]
    nfl_year: int
    week: int


@dataclass(frozen=True)
class Section:
    key: str
    page: str  # template name of the page this backs; "" for league-wide context
    about: str
    league: Callable[[Sources], Any]
    team: Callable[[Sources, str], Any]


def plain(value: Any) -> Any:
    """Dataclasses, tuples and sets as plain JSON values."""
    if is_dataclass(value) and not isinstance(value, type):
        return {item.name: plain(getattr(value, item.name)) for item in fields(value)}
    if isinstance(value, Mapping):
        return {str(key): plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted((plain(item) for item in value), key=str)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _all_records(src: Sources) -> dict[int, SeasonRecord]:
    records = dict(src.records)
    if src.current is not None and src.current.year not in records:
        records[src.current.year] = src.current
    return records


def _people(record: SeasonRecord) -> dict[int, str]:
    return {team.team_id: team.person for team in record.teams}


def people(src: Sources) -> list[str]:
    """Everyone who has managed a team, active managers first."""
    names = {team.person for record in _all_records(src).values() for team in record.teams}
    return sorted(names, key=lambda name: (name not in src.active, name))


def _in_progress(src: Sources, year: int) -> bool:
    return year not in src.records


# --- sections ----------------------------------------------------------------


def _league(src: Sources) -> dict[str, Any]:
    records = _all_records(src)
    years = sorted(set(records) | {season.year for season in finishes(src.titles)})
    seasons_of: dict[str, list[int]] = {}
    for year in sorted(records):
        for team in records[year].teams:
            seasons_of.setdefault(team.person, []).append(year)
    return {
        "managers": [
            {"name": name, "active": name in src.active, "seasons": seasons_of.get(name, [])}
            for name in people(src)
        ],
        "teams": {
            str(year): [
                {"team_id": team.team_id, "name": team.name, "person": team.person}
                for team in records[year].teams
            ]
            for year in sorted(records)
        },
        "rules": [plain(rules_for(year)) for year in years],
        "championships": plain(ring_counts(finishes(src.titles))),
    }


def _team_league(src: Sources, _person: str) -> dict[str, Any]:
    return _league(src)


def _season_rows(src: Sources) -> list[dict[str, Any]]:
    records = _all_records(src)
    rows: list[dict[str, Any]] = []
    for season in finishes(src.titles):
        title = src.titles.get(season.year)
        notes = dict(title.place_notes) if title else {}
        record = records.get(season.year)
        teams = {team.person: team for team in record.teams} if record else {}
        places = []
        for place, name in enumerate(season.places, start=1):
            team = teams.get(name or "")
            places.append(
                {
                    "place": place,
                    "person": name,
                    "team": team.name if team else None,
                    "wins": team.wins if team else None,
                    "losses": team.losses if team else None,
                    "ties": team.ties if team else None,
                    "points_for": team.points_for if team else None,
                    "seed": team.seed if team else None,
                    "how": notes.get(place),
                }
            )
        rows.append(
            {
                "year": season.year,
                "champion": season.places[0] if season.places else None,
                "joined": list(season.joined),
                "places": places,
            }
        )
    if src.current is not None and _in_progress(src, src.current.year):
        ordered = sorted(
            src.current.teams, key=lambda team: (-team.wins, team.losses, -team.points_for)
        )
        rows.insert(
            0,
            {
                "year": src.current.year,
                "in_progress": True,
                "standings": [
                    {
                        "rank": rank,
                        "person": team.person,
                        "team": team.name,
                        "wins": team.wins,
                        "losses": team.losses,
                        "ties": team.ties,
                        "points_for": team.points_for,
                    }
                    for rank, team in enumerate(ordered, start=1)
                ],
            },
        )
    return rows


def _seasons(src: Sources) -> list[dict[str, Any]]:
    return _season_rows(src)


def _team_seasons(src: Sources, person: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in _season_rows(src):
        key = "standings" if row.get("in_progress") else "places"
        mine = [item for item in row[key] if item["person"] == person]
        if not mine:
            continue
        entry: dict[str, Any] = {"year": row["year"]}
        if key == "standings":
            entry["in_progress"] = True
        entry.update({name: value for name, value in mine[0].items() if name != "person"})
        rows.append(entry)
    return rows


def _games(src: Sources) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for year, record in sorted(_all_records(src).items()):
        names = {team.team_id: team.name for team in record.teams}
        who = _people(record)
        for game in record.games:
            winner = None
            if game.home_score != game.away_score:
                winner = who.get(game.home if game.home_score > game.away_score else game.away)
            out.append(
                {
                    "year": year,
                    "kind": game.kind,
                    "round": game.label,
                    "home": who.get(game.home),
                    "home_team": names.get(game.home),
                    "home_score": game.home_score,
                    "away": who.get(game.away),
                    "away_team": names.get(game.away),
                    "away_score": game.away_score,
                    "winner": winner,
                    **({"in_progress": True} if _in_progress(src, year) else {}),
                }
            )
    return out


def _team_games(src: Sources, person: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for game in _games(src):
        if person not in (game["home"], game["away"]):
            continue
        home = game["home"] == person
        score = game["home_score"] if home else game["away_score"]
        other = game["away_score"] if home else game["home_score"]
        out.append(
            {
                "year": game["year"],
                "kind": game["kind"],
                "round": game["round"],
                "team": game["home_team"] if home else game["away_team"],
                "opponent": game["away"] if home else game["home"],
                "opponent_team": game["away_team"] if home else game["home_team"],
                "score": score,
                "opponent_score": other,
                "margin": round(score - other, 2),
                "result": "W" if score > other else "L" if score < other else "T",
                **({"in_progress": True} if game.get("in_progress") else {}),
            }
        )
    return out


def _week_rows(src: Sources) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for year, record in sorted(_all_records(src).items()):
        who = _people(record)
        top_half = rules_for(year).top_half_game
        for week in record.weeks:
            scores = sorted((score for _team, score in week.scores), reverse=True)
            cut = scores[TOP_HALF_WINNERS - 1] if top_half and len(scores) >= 12 else None
            out.append(
                {
                    "year": year,
                    "week": week.week,
                    "scores": [
                        {
                            "person": who.get(team_id),
                            "score": score,
                            "rank": 1 + sum(other > score for other in scores),
                            **({"top_half": score >= cut} if cut is not None else {}),
                        }
                        for team_id, score in sorted(week.scores, key=lambda item: -item[1])
                    ],
                }
            )
    return out


def _weekly(src: Sources) -> list[dict[str, Any]]:
    return _week_rows(src)


def _team_weekly(src: Sources, person: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in _week_rows(src):
        for item in row["scores"]:
            if item["person"] == person:
                rest = {key: value for key, value in item.items() if key != "person"}
                out.append(
                    {"year": row["year"], "week": row["week"], **rest, "of": len(row["scores"])}
                )
    return out


def _team_people(season: SeasonMoves) -> dict[int, str]:
    return {team.team_id: team.person for team in season.teams}


def _lineup_rows(src: Sources) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for year in sorted(src.moves):
        season = src.moves[year]
        who = _team_people(season)
        players = {pid: (name, pos) for pid, name, pos in season.players}
        for row in season.lineups:
            out.append(
                {
                    "year": year,
                    "week": row.week,
                    "person": who.get(row.team_id),
                    "points": row.actual,
                    "best_possible": row.best,
                    "left_on_bench": round(row.best - row.actual, 2),
                    "starters": [
                        {
                            "player": players.get(pid, (str(pid), ""))[0],
                            "pos": players.get(pid, ("", ""))[1],
                            "points": points,
                        }
                        for pid, points in row.starters
                    ],
                }
            )
    return out


def _lineups(src: Sources) -> list[dict[str, Any]]:
    return _lineup_rows(src)


def _team_lineups(src: Sources, person: str) -> list[dict[str, Any]]:
    return [
        {key: value for key, value in row.items() if key != "person"}
        for row in _lineup_rows(src)
        if row["person"] == person
    ]


def _moves_years(src: Sources, person: str | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for year in sorted(src.moves):
        season = src.moves[year]
        who = _team_people(season)
        players = {pid: (name, pos) for pid, name, pos in season.players}

        def mine(team_id: int, who: dict[int, str] = who) -> bool:
            return person is None or who.get(team_id) == person

        trades = [
            {
                "week": trade.week,
                "pieces": [
                    {
                        "player": players.get(piece.player_id, (str(piece.player_id), ""))[0],
                        "from": who.get(piece.from_team),
                        "to": who.get(piece.to_team),
                    }
                    for piece in trade.pieces
                ],
            }
            for trade in season.trades
            if any(mine(piece.from_team) or mine(piece.to_team) for piece in trade.pieces)
        ]
        out.append(
            {
                "year": year,
                **({"in_progress": True} if year >= src.nfl_year else {}),
                "counters": [plain(team) for team in season.teams if mine(team.team_id)],
                "pickups": [
                    {
                        "week": pickup.week,
                        "person": who.get(pickup.team_id),
                        "player": players.get(pickup.player_id, (str(pickup.player_id), ""))[0],
                        "pos": players.get(pickup.player_id, ("", ""))[1],
                        "how": pickup.kind,
                        "faab_bid": pickup.bid,
                    }
                    for pickup in season.pickups
                    if mine(pickup.team_id)
                ],
                "drops": [
                    {"week": week, "person": who.get(team_id)}
                    for week, team_id in season.drops
                    if mine(team_id)
                ],
                "trades": trades,
                "score_adjustments": [
                    {"week": week, "person": who.get(team_id), "points": points, "reason": reason}
                    for week, team_id, points, reason in season.adjustments
                    if mine(team_id)
                ],
                "notes": list(season.notes),
            }
        )
    return out


def _moves_board(src: Sources) -> Any:
    return plain(moves_view(dict(src.moves), dict(src.records)))


def _moves(src: Sources) -> dict[str, Any]:
    return {"seasons": _moves_years(src, None), "leaderboards": _moves_board(src)}


def _team_moves(src: Sources, person: str) -> dict[str, Any]:
    return {"seasons": _moves_years(src, person), "leaderboards": _moves_board(src)}


def _rivals(src: Sources) -> Any:
    return plain(head_to_head(dict(src.records)))


def _team_rivals(src: Sources, person: str) -> Any:
    return plain(head_to_head(dict(src.records)).get(person, {}))


def _stats(src: Sources) -> Any:
    view = stats_view(dict(src.records), finishes(src.titles), src.active)
    data = plain(view)
    data["head_to_head"] = json.loads(view.head_to_head)
    data["matchups"] = json.loads(view.matchups)
    return data


def _streaks(src: Sources) -> Any:
    return plain(streaks_board(dict(src.records), src.active))


def _recaps(src: Sources) -> dict[str, Any]:
    weeks = {week: recap for week, recap in sorted(src.recaps.items()) if recap is not None}
    return {"year": src.nfl_year, "weeks": plain(weeks)}


def _picks(src: Sources) -> Any:
    if src.picks is None:
        return {"available": False}
    names = {team.team_id: team.person for team in src.picks.teams}
    return {
        "available": True,
        "people_by_team_id": plain(names),
        "state": plain(src.picks),
    }


def _power(src: Sources) -> dict[str, Any]:
    return {"year": src.power_year, "weeks": src.power}


def _team_power(src: Sources, person: str) -> dict[str, Any]:
    weeks = [
        {
            "week": week.get("week"),
            **next((row for row in week.get("rows", []) if row.get("person") == person), {}),
        }
        for week in src.power
    ]
    return {"year": src.power_year, "weeks": weeks}


def _live(src: Sources) -> dict[str, Any]:
    return {"year": src.nfl_year, "week": src.week, "teams": src.live}


def _team_live(src: Sources, person: str) -> dict[str, Any]:
    record = src.current
    names = {team.name for team in record.teams if team.person == person} if record else set()
    teams = [team for team in src.live if str(team.get("team_name", "")).strip() in names]
    return {"year": src.nfl_year, "week": src.week, "teams": teams}


def _same(build: Callable[[Sources], Any]) -> Callable[[Sources, str], Any]:
    """League-wide boards: a team file gets them whole, for comparison."""
    return lambda src, _person: build(src)


SECTIONS: tuple[Section, ...] = (
    Section(
        "league",
        "",
        "Managers, team names by season, rules by season, championships.",
        _league,
        _team_league,
    ),
    Section(
        "seasons",
        "history",
        "Final places, records, seeds and how each place was decided. "
        "This season's standings so far are first when it's in progress.",
        _seasons,
        _team_seasons,
    ),
    Section(
        "matchups",
        "rivals",
        "Every head-to-head game, regular season and playoffs.",
        _games,
        _team_games,
    ),
    Section(
        "weekly_scores",
        "",
        "Every team's score each regular-season week, ranked.",
        _weekly,
        _team_weekly,
    ),
    Section(
        "lineups",
        "moves",
        "Each team's starters and points every week from 2018, "
        "with the best lineup it could have started.",
        _lineups,
        _team_lineups,
    ),
    Section(
        "moves",
        "moves",
        "Pickups, drops, trades and ESPN's season counters, plus the Moves page leaderboards.",
        _moves,
        _team_moves,
    ),
    Section(
        "head_to_head",
        "rivals",
        "All-time record between every pair of managers.",
        _rivals,
        _team_rivals,
    ),
    Section(
        "stats",
        "history",
        "Career rows, league records, brackets and weekly highs/lows from the History page.",
        _stats,
        _same(_stats),
    ),
    Section("streaks", "history", "Win, loss and scoring streaks.", _streaks, _same(_streaks)),
    Section("recaps", "recap", "This season's weekly recap cards.", _recaps, _same(_recaps)),
    Section(
        "picks",
        "picks",
        "Pick-week state: records, standings, projections and pairings.",
        _picks,
        _same(_picks),
    ),
    Section(
        "power",
        "power",
        "Power rankings and simulated playoff/bye/title odds by week.",
        _power,
        _team_power,
    ),
    Section("live", "dashboard", "This week's live scores and projections.", _live, _team_live),
)


RAW_SEASON_VIEWS = (
    "mTeam",
    "mRoster",
    "mMatchup",
    "mMatchupScore",
    "mSettings",
    "mDraftDetail",
    "mStandings",
    "mStatus",
)
RAW_WEEK_VIEWS = ("mMatchupScore", "mScoreboard")
RAW_LINEUPS_FIRST_YEAR = 2018


def raw_season(get: Callable[..., Any], year: int) -> dict[str, Any]:
    """ESPN's own responses for one season, untouched.

    ``get`` is espn_api's league_get. From 2018 each scoring period is fetched too,
    because only those responses carry every team's weekly lineup.
    """
    season = get(params={"view": list(RAW_SEASON_VIEWS)})
    if isinstance(season, list):
        season = season[0] if season else {}
    weeks: list[dict[str, Any]] = []
    if year >= RAW_LINEUPS_FIRST_YEAR:
        status = season.get("status") or {}
        last = int(status.get("latestScoringPeriod") or status.get("finalScoringPeriod") or 0)
        periods = (
            (season.get("settings") or {}).get("scheduleSettings", {}).get("matchupPeriods", {})
        )
        for matchup, scoring in sorted(periods.items(), key=lambda item: int(item[0])):
            for period in scoring:
                if int(period) > last:
                    continue
                payload = get(
                    params={"view": list(RAW_WEEK_VIEWS), "scoringPeriodId": int(period)},
                    headers={
                        "x-fantasy-filter": json.dumps(
                            {"schedule": {"filterMatchupPeriodIds": {"value": [int(matchup)]}}}
                        )
                    },
                )
                if isinstance(payload, list):
                    payload = payload[0] if payload else {}
                weeks.append(
                    {
                        "scoring_period": int(period),
                        "matchup_period": int(matchup),
                        "response": payload,
                    }
                )
    return {
        "readme": (
            f"ESPN's raw API responses for {year}, untouched. 'season' is the league "
            f"({', '.join(RAW_SEASON_VIEWS)}). 'weeks' has one response per scoring period "
            "with every team's lineup (from 2018; ESPN doesn't keep them for older seasons). "
            "ESPN uses numeric codes: lineupSlotId 0 QB, 2 RB, 4 WR, 6 TE, 16 D/ST, 17 K, "
            "20 bench, 21 IR, 23 FLEX."
        ),
        "year": year,
        "season": season,
        "weeks": weeks,
    }


def export(src: Sources, person: str | None, exported: datetime, version: str) -> dict[str, Any]:
    """The whole league, or one manager's share of it."""
    data: dict[str, Any] = {
        "readme": {
            "about": ABOUT,
            "scope": f"team: {person}" if person else "whole league",
            "exported": exported.isoformat(timespec="seconds"),
            "site_version": version,
            "format_version": FORMAT_VERSION,
            "sections": {section.key: section.about for section in SECTIONS},
            "fields": FIELDS,
        }
    }
    if person:
        data["readme"]["team_note"] = (
            f"Sections about games, lineups, moves and power are filtered to {person}. "
            "League-wide boards (stats, streaks, recaps, picks) are whole, for comparison."
        )
    for section in SECTIONS:
        try:
            data[section.key] = section.team(src, person) if person else section.league(src)
        except Exception as exc:  # one broken section shouldn't sink the download
            data[section.key] = {"error": f"Couldn't build this section: {exc}"}
    return data
