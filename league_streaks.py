"""Streaks from every season's games: winning and losing runs, top-half weeks, playoff runs.

Runs carry over from one season into the next, and a tie ends one. Win and loss
runs are head-to-head games only, so the top-half bonus wins since 2023 stay out;
top-half weeks are their own streak, counted for every season. Postseason runs
count both brackets. Sizes match the Records section: 2011's eight teams count
with the 10s.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from league_rules import fifth_place_week
from league_stats import SIZES, GameRecord, SeasonRecord, TeamRecord

SCOPES = ("regular", "post", "all")
TOP_STREAKS = 10
SHOWN_STREAKS = 3
HIGH_WEEK = 100.0

_KINDS = {
    "regular": ("regular",),
    "post": ("winners", "losers"),
    "all": ("regular", "winners", "losers"),
}


@dataclass(frozen=True)
class Streak:
    person: str
    length: int
    start: str
    end: str
    live: bool = False

    @property
    def span(self) -> str:
        return self.start if self.start == self.end else f"{self.start} – {self.end}"


@dataclass(frozen=True)
class StreakList:
    label: str
    unit: str
    rows: tuple[Streak, ...]
    note: str = ""


# One step in a person's run: when it happened and whether it counts.
_Step = tuple[str, bool]


def _size(record: SeasonRecord) -> str:
    return "12" if len(record.teams) >= 12 else "10"


def _week_number(game: GameRecord) -> int:
    parts = game.label.split()
    return int(parts[-1]) if parts and parts[-1].isdigit() else 0


def _when(year: int, game: GameRecord) -> str:
    if game.kind == "regular":
        return f"{year} Wk {_week_number(game)}"
    return f"{year} {game.label.replace(' (2 weeks)', '')}"


def _runs(steps: dict[str, list[_Step]], live_people: frozenset[str]) -> list[Streak]:
    """Every unbroken run of counting steps, per person."""
    out: list[Streak] = []
    for person, line in steps.items():
        length = 0
        start = ""
        for index, (when, counts) in enumerate(line):
            if not counts:
                length = 0
                continue
            if length == 0:
                start = when
            length += 1
            last = index + 1 == len(line)
            if last or not line[index + 1][1]:
                out.append(Streak(person, length, start, when, last and person in live_people))
    return out


def _top(rows: list[Streak]) -> tuple[Streak, ...]:
    """Longest first; on ties the earlier run (seasons sort as text by year)."""
    return tuple(sorted(rows, key=lambda row: (-row.length, row.start[:4]))[:TOP_STREAKS])


def _game_steps(
    records: list[SeasonRecord], kinds: tuple[str, ...], want_win: bool
) -> dict[str, list[_Step]]:
    steps: dict[str, list[_Step]] = defaultdict(list)
    for record in records:
        people = {team.team_id: team.person for team in record.teams}
        games = [
            game for game in record.games if game.kind in kinds and not fifth_place_week(game.label)
        ]
        # Postseason games are already in play order; "Round 1" is not a week number.
        games.sort(key=lambda game: _week_number(game) if game.kind == "regular" else 10_000)
        for game in games:
            for me, mine, theirs in (
                (game.home, game.home_score, game.away_score),
                (game.away, game.away_score, game.home_score),
            ):
                person = people.get(me)
                if not person:
                    continue
                counts = mine > theirs if want_win else mine < theirs
                steps[person].append((_when(record.year, game), counts))
    return steps


def _top_half(score: float, ordered: list[float]) -> bool:
    """At or above the line that wins the top-half game."""
    return score >= ordered[max(len(ordered) // 2 - 1, 0)]


def _week_steps(
    records: list[SeasonRecord], counts: Callable[[float, list[float]], bool]
) -> dict[str, list[_Step]]:
    """Regular-season weeks; counts(score, every score that week, high to low)."""
    steps: dict[str, list[_Step]] = defaultdict(list)
    for record in records:
        people = {team.team_id: team.person for team in record.teams}
        for week in sorted(record.weeks, key=lambda week: week.week):
            if not week.scores:
                continue
            ordered = sorted((score for _team, score in week.scores), reverse=True)
            for team_id, score in week.scores:
                person = people.get(team_id)
                if person:
                    steps[person].append((f"{record.year} Wk {week.week}", counts(score, ordered)))
    return steps


def _season_steps(
    records: list[SeasonRecord], counts: Callable[[TeamRecord], bool]
) -> dict[str, list[_Step]]:
    steps: dict[str, list[_Step]] = defaultdict(list)
    for record in records:
        for team in record.teams:
            steps[team.person].append((str(record.year), counts(team)))
    return steps


def _lists(
    records: list[SeasonRecord], scope: str, live_people: frozenset[str]
) -> tuple[StreakList, ...]:
    kinds = _KINDS[scope]
    both = "Both brackets count." if scope == "post" else ""
    out = [
        StreakList(
            "Longest head-to-head winning streak",
            "wins",
            _top(_runs(_game_steps(records, kinds, True), live_people)),
            both,
        )
    ]
    if scope != "post":
        out.append(
            StreakList(
                "Top-half weeks in a row",
                "weeks",
                _top(_runs(_week_steps(records, _top_half), live_people)),
                "Regular-season weeks in the top half of scores.",
            )
        )
    out.append(
        StreakList(
            "Longest losing streak",
            "losses",
            _top(_runs(_game_steps(records, kinds, False), live_people)),
            both,
        )
    )
    if scope != "post":
        out += [
            StreakList(
                "Winning seasons in a row",
                "years",
                _top(_runs(_season_steps(records, lambda t: t.wins > t.losses), live_people)),
                "Regular-season record, top-half wins included.",
            ),
            StreakList(
                f"{HIGH_WEEK:g}+ point weeks in a row",
                "weeks",
                _top(
                    _runs(
                        _week_steps(records, lambda score, _all: score >= HIGH_WEEK),
                        live_people,
                    )
                ),
                "Regular-season weeks.",
            ),
            StreakList(
                "Weekly high scores in a row",
                "weeks",
                _top(
                    _runs(
                        _week_steps(records, lambda score, ordered: score >= ordered[0]),
                        live_people,
                    )
                ),
                "Regular-season weeks with the league's top score.",
            ),
            StreakList(
                "Weeks in a row without the low score",
                "weeks",
                _top(
                    _runs(
                        _week_steps(records, lambda score, ordered: score > ordered[-1]),
                        live_people,
                    )
                ),
                "Regular-season weeks.",
            ),
        ]
    out += [
        StreakList(
            "Most playoff trips in a row",
            "years",
            _top(_runs(_season_steps(records, lambda t: bool(t.seed)), live_people)),
        ),
        StreakList(
            "Longest playoff drought",
            "years",
            _top(_runs(_season_steps(records, lambda t: not t.seed), live_people)),
        ),
    ]
    return tuple(item for item in out if item.rows)


def streaks_board(
    records: dict[int, SeasonRecord], active: frozenset[str] = frozenset()
) -> dict[str, dict[str, tuple[StreakList, ...]]]:
    """size ("all", "10", "12") -> scope ("regular", "post", "all") -> streak lists.

    A run still going at the end of the newest season is marked live for active owners.
    """
    ordered = [records[year] for year in sorted(records)]
    newest = ordered[-1] if ordered else None
    board: dict[str, dict[str, tuple[StreakList, ...]]] = {}
    for size in SIZES:
        chosen = [record for record in ordered if size == "all" or _size(record) == size]
        live: frozenset[str] = frozenset()
        if newest is not None and chosen and chosen[-1] is newest:
            live = frozenset(team.person for team in newest.teams) & active
        board[size] = {scope: _lists(chosen, scope, live) for scope in SCOPES}
    return board
