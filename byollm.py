"""BYOLLM (bring your own LLM): the league's data as one JSON file for any AI chat.

Every section names the site page it backs. A new page gets a section here, and
tests/test_byollm.py fails while any page has none, so the export keeps up with the site.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import date, datetime
from typing import IO, Any

from espn_history import Title
from league_badges import badges_export
from league_blunders import blunder_history, blunder_stats
from league_history import finishes, ring_counts
from league_marks import season_marks
from league_moves import SeasonMoves, moves_view
from league_recap import Recap, season_counts
from league_rules import fifth_place_week, regular_weeks_for, rules_for
from league_stats import SeasonRecord, head_to_head, stats_view
from league_streaks import streaks_board
from league_team import LiveTeam, team_export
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
    "value_vs_slot": "Draft pick's points per week above a replacement player, minus what "
    "that draft slot usually returns. day + market = value_vs_slot.",
    "day": "What a player at that ADP usually returns minus what the slot returns "
    "(a steal or reach on draft night).",
    "market": "What the player returned minus what his ADP predicted.",
    "outcomes": "title, last (last place), loserfinal (losers' final), missed (missed playoffs).",
    "late": "First on that roster in the championship week.",
    "points_missed": "Players who got away: each later week, his points minus the weakest "
    "starter he could have replaced, never below 0.",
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
    drafts: Mapping[str, Any] = field(default_factory=dict)  # league_drafts.draft_view
    players: Mapping[str, Any] = field(default_factory=dict)  # league_players.players_view
    lineups: Mapping[int, Any] = field(default_factory=dict)  # saved weekly lineups by year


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
            if fifth_place_week(game.label):
                continue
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


def _badges(src: Sources) -> Any:
    return badges_export(dict(src.records), finishes(src.titles))


def _team_badges(src: Sources, person: str) -> Any:
    data = _badges(src)
    data["people"] = [row for row in data["people"] if row["person"] == person]
    return data


def _recaps(src: Sources) -> dict[str, Any]:
    weeks = {week: recap for week, recap in sorted(src.recaps.items()) if recap is not None}
    return {"year": src.nfl_year, "weeks": plain(weeks)}


def _season(src: Sources) -> dict[str, Any]:
    finished = [recap for recap in src.recaps.values() if recap is not None]
    book = dict(src.records)
    if src.current is not None:
        book[src.current.year] = src.current
    regular = regular_weeks_for(src.nfl_year)
    history = blunder_history(dict(src.moves), src.nfl_year, [recap.week for recap in finished])
    blunders = blunder_stats(finished, rules_for(src.nfl_year).top_half_game, regular, history)
    return {
        "year": src.nfl_year,
        "counts": plain(season_counts(finished, regular)),
        "blunders": plain(blunders),
        "marks": plain(season_marks(book, src.nfl_year, regular, dict(src.lineups))),
    }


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


DRAFT_PICK_FIELDS = (
    "round", "overall", "player", "position", "points", "value_vs_slot", "via_trade", "adp",
    "day", "market", "games", "value_per_game",
)
OUTCOMES = {"C": "title", "L": "last", "F": "loserfinal", "M": "missed"}


def _draft_years(src: Sources, person: str | None) -> dict[str, Any]:
    years = {}
    for year, view in (src.drafts.get("years") or {}).items():
        teams = view["teams"]
        picks: dict[str, list[dict[str, Any]]] = {team["person"]: [] for team in teams}
        for row in view["picks"]:
            owner = teams[row[0]]["person"]
            picks[owner].append(dict(zip(DRAFT_PICK_FIELDS, row[1:13], strict=True)))
        years[year] = [
            {**team, "picks": picks[team["person"]]}
            for team in teams
            if person is None or team["person"] == person
        ]
    return years


def _hits(rows: list[list[Any]], value: str) -> list[dict[str, Any]]:
    keys = ("year", "person", "round", "player", "position", value, "adp")
    return [dict(zip(keys, row[:7], strict=True)) for row in rows]


def _drafts(src: Sources) -> dict[str, Any]:
    lists = src.drafts.get("lists") or {}
    return {
        "years": _draft_years(src, None),
        "career": [
            dict(zip(("person", "average_grade", "day_grade", "drafts", "a_drafts",
                      "best_grade", "best_year"), row[:7], strict=True))
            for row in src.drafts.get("career") or []
        ],
        "steals": _hits(lists.get("steals", []), "value_vs_slot"),
        "early_busts": _hits(lists.get("busts", []), "value_vs_slot"),
        "draft_day_values": _hits(lists.get("values", []), "day"),
        "reaches": _hits(lists.get("reaches", []), "day"),
        "draft_vs_scoring_correlation": src.drafts.get("r_pf"),
        "draft_vs_win_pct_correlation": src.drafts.get("r_win"),
    }


def _team_drafts(src: Sources, person: str) -> dict[str, Any]:
    whole = _drafts(src)
    return {
        "years": _draft_years(src, person),
        "career": [row for row in whole["career"] if row["person"] == person],
        **{
            key: [row for row in whole[key] if row["person"] == person]
            for key in ("steals", "early_busts", "draft_day_values", "reaches")
        },
    }


def _player_rows(src: Sources, person: str | None) -> list[dict[str, Any]]:
    rows = []
    for player in src.players.get("players") or []:
        seasons = [
            {"year": year, "person": who,
             "outcomes": [OUTCOMES[code] for code in codes], "late": bool(late)}
            for year, who, codes, late in player["s"]
            if person is None or who == person
        ]
        if seasons:
            rows.append({"player": player["n"], "position": player["p"],
                         "start_points": player["pts"], "seasons": seasons})
    return rows


PROFILE_FIELDS = {
    "top": ("player", "position", "points", "weeks_started", "points_per_week"),
    "per_week": ("player", "position", "points_per_week", "weeks_started", "points"),
    "week": ("player", "position", "points", "year", "week"),
    "bench": ("player", "position", "points", "weeks"),
    "away": ("year", "player", "position", "how", "left_week", "went_to", "points_missed",
             "weeks_better", "games_flipped"),
}


def _profile(profile: Mapping[str, Any]) -> dict[str, Any]:
    views = profile["views"]
    out: dict[str, Any] = {"titles": profile["titles"]}
    for key, names in PROFILE_FIELDS.items():
        out[key] = [dict(zip(names, row, strict=False)) for row in views["all-all"][key]]
    out["most_seasons"] = [
        dict(zip(("player", "position", "seasons", "years"), row, strict=False))
        for row in views["seasons-all"]
    ]
    return out


def _players(src: Sources) -> dict[str, Any]:
    profiles = src.players.get("profiles") or {}
    return {
        "players": _player_rows(src, None),
        "profiles": {who: _profile(profile) for who, profile in profiles.items()},
    }


def _team_players(src: Sources, person: str) -> dict[str, Any]:
    profile = (src.players.get("profiles") or {}).get(person)
    return {
        "players": _player_rows(src, person),
        "profile": _profile(profile) if profile else None,
    }


def _live(src: Sources) -> dict[str, Any]:
    return {"year": src.nfl_year, "week": src.week, "teams": src.live}


def _team_live(src: Sources, person: str) -> dict[str, Any]:
    record = src.current
    names = {team.name for team in record.teams if team.person == person} if record else set()
    teams = [team for team in src.live if str(team.get("team_name", "")).strip() in names]
    return {"year": src.nfl_year, "week": src.week, "teams": teams}


def _team_page_live(src: Sources) -> tuple[LiveTeam, ...]:
    if src.current is None:
        return ()
    return tuple(
        LiveTeam(team.person, team.name, team.wins, team.losses, team.ties, team.points_for)
        for team in src.current.teams
    )


def _team_page_league(src: Sources) -> Any:
    profiles = (src.players or {}).get("profiles") or {}
    recaps = [recap for recap in src.recaps.values() if recap is not None]
    return team_export(
        src.records,
        active=src.active,
        live=_team_page_live(src),
        year=src.nfl_year,
        recaps=recaps,
        profiles=profiles,
        titles=src.titles,
    )


def _team_page_one(src: Sources, person: str) -> Any:
    board = _team_page_league(src)
    if isinstance(board, list):
        return next((row for row in board if row.get("person") == person), {})
    return board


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
        "Pickups, drops, trades and ESPN's season counters, plus the Moves page leaderboards. "
        "A start counts only in a week the team had a game. A playoff bye is not a game.",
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
    Section(
        "badges",
        "badges",
        "Achievement badges through the last finished season. Tiered badges run bronze, "
        "silver, gold, platinum. The bars are set so the leaders just reach silver. "
        "Special badges are one-time. The hall of shame is earned either way.",
        _badges,
        _team_badges,
    ),
    Section(
        "recaps",
        "recap",
        "This season's weekly recap cards. A playoff bye is left out, including the "
        "losers' bracket byes ESPN still schedules.",
        _recaps,
        _same(_recaps),
    ),
    Section(
        "season",
        "recap",
        "Season recap counts from this season's regular-season weeks. Top scorer and low scorer "
        "are how many weeks that person had the highest or lowest score. Week's biggest "
        "blowout is how many times they won the game with the largest margin. Week's closest "
        "win is how many times they won the closest game. Player of the week counts the "
        "manager, and the player list gives each winning week and score. Blunders are how "
        "many weeks they left points on the bench. Blunder points add up every gap. A week "
        "saved with only the biggest blunder still counts that one. blunders reads "
        "regular-season weeks saved with every manager's score. Per manager: lineup_pct is "
        "points scored out of the best lineup's points; lost is head-to-head losses the best "
        "lineup would have won against the opponent's real score; wins and losses are the "
        "real head-to-head record and best_wins and best_losses the record with the best "
        "lineup; top_half_lost is weeks the best lineup would have cleared the top-half line "
        "(the sixth-best of the other scores); perfect is weeks with nothing left on the "
        "bench; position is where he left the most points. Season-wide: worst is the worst "
        "week with its moves, swap the biggest single bench-for-starter gap, heroes the bench "
        "players who scored the most on one manager's bench, sat the starters who cost one "
        "manager the most, positions the league's points left by position. history reads "
        "every saved lineup from 2018, regular-season weeks: the worst week, the most blunder "
        "points in a season, where this season's leader places, the fewest per week in a "
        "finished season, and the most perfect weeks. The season page opens on Records: "
        "the record blocks, then one list at a time (the highest score each week, highest "
        "first; the lowest score each week, lowest first; or the player of the week), then "
        "the count columns. Blunders holds the blunder columns and the blunder cards. "
        "Records compare this season with the saved "
        "history: broken, tied, close, or still open. Each one leads with the milestone "
        "(12 teams, the top-half game, or six playoff teams) and keeps a line back to 2011. "
        "A tap on a record opens those as short lines: milestone, old mark, who, when, and "
        "the result (Passed, Tied, or how short). "
        "On the page the number sits beside the record name. Person view leaves that person "
        "off the line, and week view leaves that week off. "
        "Each record names the person, and the week when it belongs to one week. "
        "A week of 0 is a season-long mark.",
        _season,
        _same(_season),
    ),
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
        "Power rankings and simulated playoff/bye/title odds by week. Sacko is the chance of "
        "losing the six-team losers' bracket. On the latest week, others is each other game's "
        "effect on that team after his own game; the other results interact, so they need not "
        "add up exactly to the everyone-else part. A playoff bye is not a matchup. "
        "Live uses the standings fetch and updates "
        "with those scores. Live arrows compare to the last finished week. "
        "A Live row can include the game so far and the same Why split.",
        _power,
        _team_power,
    ),
    Section(
        "drafts",
        "drafts",
        "Draft grades 2019 on: every pick from the league sheet's boards, graded against "
        "what that draft slot usually returns, with ADP splitting it into day and market.",
        _drafts,
        _team_drafts,
    ),
    Section(
        "players",
        "players",
        "NFL players on end-of-season rosters 2011 on, with how those seasons ended, and each "
        "manager's player profile (top scorers, best weeks, bench, players who got away). "
        "A playoff bye week is left out.",
        _players,
        _team_players,
    ),
    Section("live", "dashboard", "This week's live scores and projections.", _live, _team_live),
    Section(
        "team_page",
        "team",
        "One manager's page. It opens on this season's record and the career line. "
        "Head to head against every rival sits below. "
        "The head-to-head total and kryptonite are one short line. "
        "Rivals are head-to-head against the current league, split into overall, "
        "regular season, winners' bracket and losers' bracket. "
        "Edges are how opponents score against him in the regular season; plus means more than "
        "they usually do. The first edge is kryptonite and the last is the easiest matchup. "
        "This season's recap counts, Badges, and started players sit below. "
        "Players are his top scorers. A dash in years means that player is outside the short list.",
        _team_page_league,
        _team_page_one,
    ),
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


def _raw_readme(year: int) -> str:
    return (
        f"ESPN's raw API responses for {year}, untouched. 'season' is the league "
        f"({', '.join(RAW_SEASON_VIEWS)}). 'weeks' has one response per scoring period "
        "with every team's lineup (from 2018; ESPN doesn't keep them for older seasons). "
        "ESPN uses numeric codes: lineupSlotId 0 QB, 2 RB, 4 WR, 6 TE, 16 D/ST, 17 K, "
        "20 bench, 21 IR, 23 FLEX."
    )


def _raw_payload(data: Any) -> Any:
    if isinstance(data, list):
        return data[0] if data else {}
    return data


def _raw_season_response(get: Callable[..., Any]) -> Any:
    return _raw_payload(get(params={"view": list(RAW_SEASON_VIEWS)}))


def _raw_weeks(get: Callable[..., Any], year: int, season: Any) -> Iterator[dict[str, Any]]:
    """One scoring-period response at a time. The caller drops each one after it is written."""
    if year < RAW_LINEUPS_FIRST_YEAR:
        return
    status = season.get("status") or {}
    last = int(status.get("latestScoringPeriod") or status.get("finalScoringPeriod") or 0)
    periods = (season.get("settings") or {}).get("scheduleSettings", {}).get("matchupPeriods", {})
    for matchup, scoring in sorted(periods.items(), key=lambda item: int(item[0])):
        for period in scoring:
            if int(period) > last:
                continue
            payload = _raw_payload(
                get(
                    params={"view": list(RAW_WEEK_VIEWS), "scoringPeriodId": int(period)},
                    headers={
                        "x-fantasy-filter": json.dumps(
                            {"schedule": {"filterMatchupPeriodIds": {"value": [int(matchup)]}}}
                        )
                    },
                )
            )
            yield {
                "scoring_period": int(period),
                "matchup_period": int(matchup),
                "response": payload,
            }


def raw_season(get: Callable[..., Any], year: int) -> dict[str, Any]:
    """ESPN's own responses for one season, untouched.

    ``get`` is espn_api's league_get. From 2018 each scoring period is fetched too,
    because only those responses carry every team's weekly lineup.
    """
    season = _raw_season_response(get)
    return {
        "readme": _raw_readme(year),
        "year": year,
        "season": season,
        "weeks": list(_raw_weeks(get, year, season)),
    }


def write_raw_season(get: Callable[..., Any], year: int, handle: IO[str]) -> None:
    """Write the raw season JSON without keeping every week, or a second copy, in memory."""
    season = _raw_season_response(get)
    handle.write('{"readme":')
    json.dump(_raw_readme(year), handle, ensure_ascii=False, separators=(",", ":"))
    handle.write(',"year":')
    json.dump(year, handle, ensure_ascii=False, separators=(",", ":"))
    handle.write(',"season":')
    json.dump(season, handle, ensure_ascii=False, separators=(",", ":"))
    handle.write(',"weeks":[')
    first = True
    for week in _raw_weeks(get, year, season):
        if not first:
            handle.write(",")
        json.dump(week, handle, ensure_ascii=False, separators=(",", ":"))
        first = False
    handle.write("]}")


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
