"""One manager's page: this season's record, career, head to head, and players.

Numbers come from the same boards as History, Rivals, Recap, and Players.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from league_history import finishes, ordinal
from league_recap import Recap, season_counts
from league_rules import regular_weeks_for
from league_stats import (
    KINDS,
    KRYPTONITE_MIN_GAMES,
    CareerRow,
    SeasonRecord,
    careers,
    head_to_head,
    matchups,
)

KIND_LABELS: dict[str, str] = {
    "overall": "All",
    "regular": "Regular",
    "winners": "Winners",
    "losers": "Losers",
}
SORTS: tuple[str, ...] = ("points", "starts", "years", "position")
PLAYER_START = 4
MARKS: tuple[tuple[str, str], ...] = (
    ("top", "Top score"),
    ("low", "Low score"),
    ("blowout", "Blowout"),
    ("closest", "Nail-biter"),
    ("potw", "Player of the week"),
    ("blunders", "Bench blunder"),
)


@dataclass(frozen=True)
class LiveTeam:
    """This season's line from the live league, when ESPN is connected."""

    person: str
    name: str
    wins: int
    losses: int
    ties: int
    points_for: float


@dataclass(frozen=True)
class RivalLine:
    person: str
    record: str
    games: int
    wins: int
    losses: int
    ties: int


@dataclass(frozen=True)
class EdgeLine:
    person: str
    edge: str
    games: int
    against: str
    usual: str


@dataclass(frozen=True)
class MarkLine:
    label: str
    count: int


@dataclass(frozen=True)
class PlayerLine:
    name: str
    pos: str
    points: str
    starts: int
    years: str


@dataclass(frozen=True)
class TeamPage:
    """The page for one manager. `ready` is false until history has loaded."""

    ready: bool
    people: tuple[str, ...]
    person: str
    team: str
    record: str
    points: str
    note: str
    place: str
    career: str
    titles: str
    playoffs: str
    finished: str
    recap_note: str
    marks: tuple[MarkLine, ...]
    kind: str
    rivals: tuple[RivalLine, ...]
    rival_total: str
    edges: tuple[EdgeLine, ...]
    krypto: EdgeLine | None
    easy: EdgeLine | None
    min_games: int
    sort: str
    players: tuple[PlayerLine, ...]
    hidden: int
    more: bool


def live_from_teams(teams: Sequence[Any], person: Callable[[Any], str]) -> tuple[LiveTeam, ...]:
    """Wins, losses, and points off the live league's team objects."""
    rows: list[LiveTeam] = []
    for team in teams:
        rows.append(
            LiveTeam(
                person(team),
                str(getattr(team, "team_name", "") or "").strip(),
                int(team.wins),
                int(team.losses),
                int(getattr(team, "ties", 0) or 0),
                round(float(team.points_for), 1),
            )
        )
    return tuple(rows)


def team_page(
    records: Mapping[int, SeasonRecord],
    *,
    person: str,
    active: frozenset[str],
    live: Sequence[LiveTeam] = (),
    year: int,
    recaps: Sequence[Recap] = (),
    profiles: Mapping[str, Any] | None = None,
    titles: Mapping[int, Any] | None = None,
    kind: str = "overall",
    sort: str = "points",
    more: bool = False,
) -> TeamPage:
    """The phone page for `person`. An unknown name opens on the current leader."""
    built = _build(records, active, live, year, recaps, profiles or {}, titles)
    if built is None:
        return _empty(kind, sort, more)
    names, rows = built
    who = person if person in rows else names[0]
    return _view(names, rows[who], kind, sort, more)


def team_export(
    records: Mapping[int, SeasonRecord],
    *,
    active: frozenset[str],
    live: Sequence[LiveTeam] = (),
    year: int,
    recaps: Sequence[Recap] = (),
    profiles: Mapping[str, Any] | None = None,
    titles: Mapping[int, Any] | None = None,
    person: str | None = None,
) -> Any:
    """The same numbers as the page, for the BYOLLM download."""
    built = _build(records, active, live, year, recaps, profiles or {}, titles)
    if built is None:
        return {} if person else []
    _names, rows = built
    if person is not None:
        row = rows.get(person)
        return _export_one(row) if row is not None else {}
    return [_export_one(rows[name]) for name in rows]


def _empty(kind: str, sort: str, more: bool) -> TeamPage:
    return TeamPage(
        False,
        (),
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        "",
        (),
        kind if kind in KIND_LABELS else "overall",
        (),
        "",
        (),
        None,
        None,
        KRYPTONITE_MIN_GAMES,
        sort if sort in SORTS else "points",
        (),
        0,
        more,
    )


def _record(wins: int, losses: int, ties: int = 0) -> str:
    line = f"{wins}-{losses}"
    return f"{line}-{ties}" if ties else line


def _points(value: float) -> str:
    return f"{value:,.1f}"


def _counted(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


@dataclass(frozen=True)
class _Row:
    person: str
    team: str
    record: str
    points: float | None
    note: str
    place: str
    career: str
    titles: int
    playoffs: int
    finished: str
    recap_note: str
    marks: tuple[MarkLine, ...]
    rivals: dict[str, tuple[RivalLine, ...]]
    edges: tuple[EdgeLine, ...]
    players: tuple[tuple[str, str, float, int, str], ...]


def _build(
    records: Mapping[int, SeasonRecord],
    active: frozenset[str],
    live: Sequence[LiveTeam],
    year: int,
    recaps: Sequence[Recap],
    profiles: Mapping[str, Any],
    titles: Mapping[int, Any] | None,
) -> tuple[tuple[str, ...], dict[str, _Row]] | None:
    saved = dict(records)
    names = (
        set(active)
        if active
        else {team.person for record in saved.values() for team in record.teams}
    )
    if not names:
        return None
    live_by = {team.person: team for team in live}
    order = _order(names, live_by, saved)
    places = finishes(titles) if titles is not None else ()
    career_rows = {row.person: row for row in careers(saved, places, active or None)}
    board = head_to_head(saved)
    edges = matchups(saved)
    regular = regular_weeks_for(year)
    season_recaps = [recap for recap in recaps if recap.week <= regular]
    counted = {line.person: line for line in season_counts(season_recaps, regular).managers}
    note = _recap_note(year, season_recaps)
    last_year = max((season for season in saved if season < year), default=None)
    rows = {
        name: _row(
            name,
            live_by.get(name),
            saved,
            last_year,
            places,
            career_rows.get(name),
            board.get(name, {}),
            edges.get(name, ()),
            counted.get(name),
            note,
            profiles.get(name) or {},
            order,
        )
        for name in order
    }
    return order, rows


def people_by_standings(
    names: set[str],
    live: Sequence[LiveTeam],
    records: Mapping[int, SeasonRecord],
) -> tuple[str, ...]:
    """Current standings order: live wins and points, then the last finished season."""
    return _order(names, {team.person: team for team in live}, records)


def _order(
    names: set[str],
    live_by: Mapping[str, LiveTeam],
    records: Mapping[int, SeasonRecord],
) -> tuple[str, ...]:
    latest = max(records) if records else None
    last = {team.person: team for team in records[latest].teams} if latest is not None else {}

    def key(name: str) -> tuple[int, float, float, str]:
        team = live_by.get(name)
        if team is not None:
            return (0, -team.wins, -team.points_for, name)
        finished = last.get(name)
        if finished is not None:
            return (1, -finished.wins, -finished.points_for, name)
        return (2, 0, 0.0, name)

    return tuple(sorted(names, key=key))


def _place(places: Sequence[Any], season: int, person: str) -> str:
    for column in places:
        if column.year == season and person in column.places:
            return ordinal(column.places.index(person) + 1)
    return ""


def _row(
    person: str,
    live: LiveTeam | None,
    records: Mapping[int, SeasonRecord],
    last_year: int | None,
    places: Sequence[Any],
    career: CareerRow | None,
    rivals: Mapping[str, Mapping[str, list[int]]],
    edges: Sequence[Any],
    marks: Any,
    recap_note: str,
    profile: Mapping[str, Any],
    league: Sequence[str],
) -> _Row:
    finished = ""
    if live is not None:
        team, record, points, note, place = (
            live.name,
            _record(live.wins, live.losses, live.ties),
            live.points_for,
            "This season",
            "",
        )
        if last_year is not None:
            earlier = _season_line(records, last_year, person, places)
            if earlier is not None:
                year, line, spot = earlier
                finished = f"{year} · {line}" + (f" · {spot}" if spot else "")
    else:
        earlier = (
            _season_line(records, last_year, person, places) if last_year is not None else None
        )
        if earlier is None:
            team, record, points, note, place = "", "", None, "", ""
        else:
            year, line, spot = earlier
            club = next(item for item in records[year].teams if item.person == person)
            team, record, points, note, place = club.name, line, club.points_for, str(year), spot
    league_set = set(league)
    return _Row(
        person,
        team,
        record,
        points,
        note,
        place,
        career.record if career is not None else "0-0",
        career.titles if career is not None else 0,
        career.playoffs if career is not None else 0,
        finished,
        recap_note,
        _marks(marks),
        {kind: _rivals(rivals, kind, league_set) for kind in KINDS},
        _edges(edges, league_set),
        _players(profile),
    )


def _season_line(
    records: Mapping[int, SeasonRecord],
    year: int,
    person: str,
    places: Sequence[Any],
) -> tuple[int, str, str] | None:
    record = records.get(year)
    if record is None:
        return None
    club = next((team for team in record.teams if team.person == person), None)
    if club is None:
        return None
    return year, _record(club.wins, club.losses, club.ties), _place(places, year, person)


def _marks(line: Any) -> tuple[MarkLine, ...]:
    if line is None:
        return ()
    rows = [
        MarkLine(label, int(getattr(line, field)))
        for field, label in MARKS
        if int(getattr(line, field))
    ]
    return tuple(sorted(rows, key=lambda item: (-item.count, item.label)))


def _recap_note(year: int, recaps: Sequence[Recap]) -> str:
    weeks = sorted({recap.week for recap in recaps})
    if not weeks:
        return ""
    if len(weeks) == 1:
        return f"{year}, week {weeks[0]}."
    if weeks == list(range(weeks[0], weeks[-1] + 1)):
        return f"{year}, weeks {weeks[0]}–{weeks[-1]}."
    return f"{year}, weeks {', '.join(str(week) for week in weeks)}."


def _rivals(
    board: Mapping[str, Mapping[str, list[int]]],
    kind: str,
    league: set[str],
) -> tuple[RivalLine, ...]:
    rows: list[RivalLine] = []
    for opponent, lines in board.items():
        if opponent not in league:
            continue
        wins, losses, ties = lines.get(kind, [0, 0, 0])
        games = wins + losses + ties
        if games:
            rows.append(RivalLine(opponent, _record(wins, losses, ties), games, wins, losses, ties))
    rows.sort(
        key=lambda item: (
            -((item.wins + item.ties / 2) / item.games),
            -(item.wins + item.losses),
            item.person,
        )
    )
    return tuple(rows)


def _rival_total(rows: Sequence[RivalLine]) -> str:
    wins = sum(row.wins for row in rows)
    losses = sum(row.losses for row in rows)
    ties = sum(row.ties for row in rows)
    return _record(wins, losses, ties) if rows else ""


def _signed(value: float) -> str:
    if value > 0:
        return f"+{value:.1f}"
    if value < 0:
        return f"−{abs(value):.1f}"
    return "0.0"


def _edges(rows: Sequence[Any], league: set[str]) -> tuple[EdgeLine, ...]:
    kept = [row for row in rows if row.opponent in league]
    return tuple(
        EdgeLine(
            row.opponent,
            _signed(row.edge),
            row.games,
            f"{row.against:.1f}",
            f"{row.usual:.1f}",
        )
        for row in sorted(kept, key=lambda item: (-item.edge, -item.games, item.opponent))
    )


def _players(profile: Mapping[str, Any]) -> tuple[tuple[str, str, float, int, str], ...]:
    views = profile.get("views") or {}
    top = (views.get("all-all") or {}).get("top") or []
    years: dict[Any, str] = {}
    for row in views.get("seasons-all") or []:
        if len(row) >= 3:
            years[row[-1]] = str(int(row[2]))
    found: list[tuple[str, str, float, int, str]] = []
    for row in top:
        if len(row) < 6:
            continue
        name, pos, points, starts = str(row[0]), str(row[1]), float(row[2]), int(row[3])
        found.append((name, pos, points, starts, years.get(row[-1], "—")))
    return tuple(found)


def _view(
    names: tuple[str, ...],
    row: _Row,
    kind: str,
    sort: str,
    more: bool,
) -> TeamPage:
    chosen = kind if kind in KIND_LABELS else "overall"
    chosen_sort = sort if sort in SORTS else "points"
    players = _sorted(row.players, chosen_sort)
    extra = max(0, len(players) - PLAYER_START)
    opened = bool(more and extra)
    shown = players if opened else players[:PLAYER_START]
    return TeamPage(
        True,
        names,
        row.person,
        row.team,
        row.record,
        _points(row.points) if row.points is not None else "",
        row.note,
        row.place,
        row.career,
        _counted(row.titles, "title"),
        _counted(row.playoffs, "playoff"),
        row.finished,
        row.recap_note,
        row.marks,
        chosen,
        row.rivals.get(chosen, ()),
        _rival_total(row.rivals.get(chosen, ())),
        row.edges,
        row.edges[0] if row.edges else None,
        row.edges[-1] if len(row.edges) > 1 else None,
        KRYPTONITE_MIN_GAMES,
        chosen_sort,
        tuple(
            PlayerLine(name, pos, _points(points), starts, years)
            for name, pos, points, starts, years in shown
        ),
        0 if opened else extra,
        opened,
    )


def _sorted(
    players: Sequence[tuple[str, str, float, int, str]],
    sort: str,
) -> tuple[tuple[str, str, float, int, str], ...]:
    def years_key(row: tuple[str, str, float, int, str]) -> tuple[bool, int, str]:
        text = row[4]
        missing = text == "—"
        return (missing, 0 if missing else -int(text), row[0])

    if sort == "starts":
        ordered = sorted(players, key=lambda row: (-row[3], row[0]))
    elif sort == "years":
        ordered = sorted(players, key=years_key)
    elif sort == "position":
        ordered = sorted(players, key=lambda row: (row[1], row[0]))
    else:
        ordered = sorted(players, key=lambda row: (-row[2], row[0]))
    return tuple(ordered)


def _export_one(row: _Row) -> dict[str, Any]:
    return {
        "person": row.person,
        "team": row.team,
        "record": row.record,
        "points": row.points,
        "note": row.note,
        "place": row.place,
        "career": row.career,
        "titles": row.titles,
        "playoffs": row.playoffs,
        "last": row.finished,
        "recap_note": row.recap_note,
        "marks": [{"label": mark.label, "count": mark.count} for mark in row.marks],
        "rivals": {
            kind: [{"person": line.person, "record": line.record} for line in lines]
            for kind, lines in row.rivals.items()
        },
        "edges": [
            {
                "person": line.person,
                "edge": line.edge,
                "games": line.games,
                "against": line.against,
                "usual": line.usual,
            }
            for line in row.edges
        ],
        "players": [
            {"name": name, "pos": pos, "points": points, "starts": starts, "years": years}
            for name, pos, points, starts, years in row.players
        ],
    }
