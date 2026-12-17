"""Bench blunders for the season recap: who left points, where, and what it cost.

A season stat reads only regular-season weeks saved with every manager's score. The
bench gap is the best legal lineup minus what was started. A best lineup is held
against the opponent's real score. The top-half line is the last winning score among
the others, the sixth-best of eleven in a 12-team week. History reads every saved
lineup from 2018 on, regular-season weeks only.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from league_recap import Recap, RecapMove

TOP_N = 3


@dataclass(frozen=True)
class BlunderRow:
    person: str
    lineup_pct: float
    lost: int
    wins: int
    losses: int
    best_wins: int
    best_losses: int
    top_half_lost: int
    perfect: int
    position: str
    position_points: float

    @property
    def record(self) -> str:
        return f"{self.wins}-{self.losses}"

    @property
    def best_record(self) -> str:
        return f"{self.best_wins}-{self.best_losses}"


@dataclass(frozen=True)
class WorstWeek:
    person: str
    week: int
    left: float
    moves: tuple[RecapMove, ...]


@dataclass(frozen=True)
class Swap:
    person: str
    week: int
    move: RecapMove

    @property
    def left(self) -> float:
        return round(self.move.bench_points - self.move.starter_points, 1)


@dataclass(frozen=True)
class PlayerCost:
    player: str
    person: str
    points: float
    weeks: int


@dataclass(frozen=True)
class PositionCost:
    position: str
    points: float


@dataclass(frozen=True)
class PastWeek:
    person: str
    year: int
    week: int
    left: float


@dataclass(frozen=True)
class PastSeason:
    person: str
    year: int
    points: float
    weeks: int

    @property
    def per_week(self) -> float:
        return round(self.points / self.weeks, 1) if self.weeks else 0.0


@dataclass(frozen=True)
class BlunderHistory:
    worst_week: PastWeek | None
    most: tuple[PastSeason, ...]
    this_season: PastSeason | None
    this_place: int
    fewest_per_week: PastSeason | None
    perfect: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class BlunderStats:
    rows: tuple[BlunderRow, ...]
    worst: WorstWeek | None
    swap: Swap | None
    heroes: tuple[PlayerCost, ...]
    sat: tuple[PlayerCost, ...]
    positions: tuple[PositionCost, ...]
    history: BlunderHistory | None

    def row(self, person: str) -> BlunderRow | None:
        return next((row for row in self.rows if row.person == person), None)

    @property
    def perfect(self) -> tuple[tuple[str, int], ...]:
        return tuple(
            (row.person, row.perfect)
            for row in sorted(self.rows, key=lambda row: (-row.perfect, row.person))
        )

    @property
    def top_half(self) -> tuple[tuple[str, int], ...]:
        return tuple(
            (row.person, row.top_half_lost)
            for row in sorted(self.rows, key=lambda row: (-row.top_half_lost, row.person))
        )


def _gap(move: RecapMove) -> float:
    return move.bench_points - move.starter_points


def _costs(found: dict[tuple[str, str], list[float]]) -> tuple[PlayerCost, ...]:
    ranked = sorted(found.items(), key=lambda item: (-sum(item[1]), item[0]))
    return tuple(
        PlayerCost(player, person, round(sum(gaps), 1), len(gaps))
        for (player, person), gaps in ranked[:TOP_N]
    )


def blunder_stats(
    recaps: Iterable[Recap],
    top_half: bool,
    regular: int,
    history: BlunderHistory | None = None,
) -> BlunderStats:
    """top_half: the season has the top-half game. regular: regular-season weeks."""
    weeks = [
        recap
        for recap in sorted(recaps, key=lambda item: item.week)
        if recap.scores and (not regular or recap.week <= regular)
    ]
    scored: dict[str, float] = defaultdict(float)
    left: dict[str, float] = defaultdict(float)
    played: Counter[str] = Counter()
    perfect: Counter[str] = Counter()
    lost: Counter[str] = Counter()
    wins: Counter[str] = Counter()
    losses: Counter[str] = Counter()
    top_lost: Counter[str] = Counter()
    by_position: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    league_position: dict[str, float] = defaultdict(float)
    heroes: dict[tuple[str, str], list[float]] = defaultdict(list)
    sat: dict[tuple[str, str], list[float]] = defaultdict(list)
    worst: WorstWeek | None = None
    swap: Swap | None = None

    for recap in weeks:
        gaps = {item.person: item for item in recap.blunders}
        scores = {item.person: item.score for item in recap.scores}
        for person, score in scores.items():
            played[person] += 1
            scored[person] += score
            gap = gaps[person].left if person in gaps else 0.0
            left[person] += gap
            if gap <= 0:
                perfect[person] += 1
        for item in recap.blunders:
            if worst is None or item.left > worst.left:
                worst = WorstWeek(item.person, recap.week, item.left, item.moves)
            for move in item.moves:
                points = _gap(move)
                by_position[item.person][move.bench_pos] += points
                league_position[move.bench_pos] += points
                heroes[(move.bench, item.person)].append(points)
                sat[(move.starter, item.person)].append(points)
                if swap is None or points > _gap(swap.move):
                    swap = Swap(item.person, recap.week, move)
        for game in recap.games:
            wins[game.win] += 1
            losses[game.lose] += 1
            gap = gaps[game.lose].left if game.lose in gaps else 0.0
            if game.lose_score + gap > game.win_score:
                lost[game.lose] += 1
        if top_half and len(scores) >= 2:
            half = len(scores) // 2
            for person, score in scores.items():
                others = sorted((value for who, value in scores.items() if who != person), reverse=True)
                line = others[half - 1]
                gap = gaps[person].left if person in gaps else 0.0
                if score < line <= score + gap:
                    top_lost[person] += 1

    rows: list[BlunderRow] = []
    for person in played:
        best = scored[person] + left[person]
        spots = by_position.get(person, {})
        position, points = max(spots.items(), key=lambda item: item[1]) if spots else ("", 0.0)
        rows.append(
            BlunderRow(
                person,
                round(100 * scored[person] / best, 1) if best else 100.0,
                lost[person],
                wins[person],
                losses[person],
                wins[person] + lost[person],
                losses[person] - lost[person],
                top_lost[person],
                perfect[person],
                position,
                round(points, 1),
            )
        )
    rows.sort(key=lambda row: (-left[row.person], row.person))
    positions = tuple(
        PositionCost(position, round(points, 1))
        for position, points in sorted(league_position.items(), key=lambda item: -item[1])
    )
    return BlunderStats(
        tuple(rows),
        worst,
        swap,
        _costs(heroes),
        _costs(sat),
        positions,
        history,
    )


def blunder_history(moves: dict[int, Any], year: int, finished: Iterable[int]) -> BlunderHistory | None:
    """Saved lineups from 2018 through ``year``. This year counts only its finished weeks."""
    done = set(finished)
    weeks: list[PastWeek] = []
    seasons: dict[tuple[str, int], list[float]] = defaultdict(list)
    complete: set[int] = set()
    for season_year in sorted(moves):
        if season_year > year:
            continue
        season = moves[season_year]
        people = {team.team_id: team.person for team in season.teams}
        regular = int(season.regular_weeks or 0)
        counted: set[int] = set()
        for row in season.lineups:
            person = people.get(row.team_id)
            if not person or row.week > regular:
                continue
            if season_year == year and row.week not in done:
                continue
            gap = row.best - row.actual
            counted.add(row.week)
            weeks.append(PastWeek(person, season_year, row.week, round(gap, 1)))
            seasons[(person, season_year)].append(gap)
        if regular and len(counted) == regular:
            complete.add(season_year)
    if not weeks:
        return None
    worst = max(weeks, key=lambda item: item.left)
    totals = [
        PastSeason(person, season_year, round(sum(gaps), 1), len(gaps))
        for (person, season_year), gaps in seasons.items()
    ]
    totals.sort(key=lambda item: (-item.points, item.year, item.person))
    mine = [item for item in totals if item.year == year]
    this_season = mine[0] if mine else None
    place = totals.index(this_season) + 1 if this_season is not None else 0
    finished_seasons = [item for item in totals if item.year in complete and item.weeks]
    fewest = min(finished_seasons, key=lambda item: (item.per_week, item.year)) if finished_seasons else None
    clean = Counter(item.person for item in weeks if item.left <= 0)
    return BlunderHistory(
        worst,
        tuple(totals[:TOP_N]),
        this_season,
        place,
        fewest,
        tuple(sorted(clean.items(), key=lambda item: (-item[1], item[0]))[:TOP_N]),
    )
