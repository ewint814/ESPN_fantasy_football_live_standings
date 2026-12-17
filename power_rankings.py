"""Power rankings: playoff, bye, and title odds after each finished week, and why they moved.

The model was tuned on every week of 2011-2025, each season played under its own rules:

- Each team's strength is its average score with SHRINK_WEEKS weeks of league average
  blended in. Week 0 uses last season's league average for everyone.
- ESPN's projection for next week is blended in (ESPN_NEXT_WEEK for next week,
  ESPN_LATER_WEEKS for every week after it). Tested on 2019-2025, the years ESPN
  keeps projections for. For the latest week only, the weeks after next use each
  roster's best lineup from ESPN's rest-of-season projections instead (injured reserve and
  suspended players left out); ESPN doesn't keep those for past weeks, so that part is
  untested.
- Weekly scores vary by the spread of each score from its team's strength, widened by
  SPREAD_WIDEN. Before there are enough scores, EARLY_SPREAD stands in.
- The rest of the regular season and the playoffs are played SIMULATIONS times. Pick-your-
  opponent weeks are simulated until that week starts or ESPN's matchups differ from the
  saved placeholder (PLACEHOLDER_FILE); the league enters a week's picks all at once, so any
  change means that week is set. Each picker takes a team left with chance proportional to
  exp(-expected score / PICK_TEMPERATURE), so weaker teams go first but not always.
"""

from __future__ import annotations

import json
import math
import os
import random
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any

from clinch import REALISTIC_SWING, SOLVE_SECONDS, Race, can_make, can_miss
from league_rules import Rules, rules_for
from pick_odds import PICK_WEEKS, pick_order

SIMULATIONS = 20_000
# The table stays at SIMULATIONS. A what-if is a comparison, and the best-opponent
# search is eleven of those. A few thousand draws is enough to rank a matchup;
# more draws steady the tenths and don't change the model.
WHAT_IF_RUNS = 4_000
BEST_RUNS = 2_000
SHRINK_WEEKS = 22
EARLY_SPREAD = 26.0
SPREAD_WIDEN = 1.15
ESPN_NEXT_WEEK = 0.85
ESPN_LATER_WEEKS = 0.3
# Points. Fit by maximum likelihood on the league's 25 real picks (2025 weeks 12-14,
# 2026 weeks 12-13): a team 7 points weaker is e (2.7x) as likely to be picked.
PICK_TEMPERATURE = 7.0
DEFAULT_LEAGUE_AVERAGE = 120.0
# Scores needed before the league's own spread replaces EARLY_SPREAD.
SPREAD_MIN_SCORES = 25
# Time allowed for each exact check on earlier weeks' views; the latest week gets the full time.
EARLIER_SOLVE_SECONDS = 10
# Every view uses the same random draws, so differences between views aren't noise.
SEED = 4242
# ESPN's placeholder matchups for each season's unpicked pick weeks, saved before any picks.
PLACEHOLDER_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "pick_placeholders.json"
)

# Model playoff chance (grouped by 10%) against how often those teams made it,
# 2019-2025 with this model: [low %, high %, predictions, % that made it].
CALIBRATION: tuple[tuple[int, int, int, float], ...] = (
    (0, 10, 166, 1.8),
    (10, 20, 88, 21.6),
    (20, 30, 94, 31.9),
    (30, 40, 89, 33.7),
    (40, 50, 88, 53.4),
    (50, 60, 110, 51.8),
    (60, 70, 83, 61.4),
    (70, 80, 78, 66.7),
    (80, 90, 48, 79.2),
    (90, 100, 156, 96.8),
)


@dataclass(frozen=True)
class Season:
    """One season from ESPN: the schedule, finished scores, and ESPN projections."""

    year: int
    people: dict[int, str]
    # ESPN's matchups for every regular-season week, week 1 first.
    schedule: tuple[tuple[tuple[int, int], ...], ...]
    # Team scores for each finished week, week 1 first.
    scores: tuple[dict[int, float], ...]
    # ESPN's projected team score by week.
    projected: dict[int, dict[int, float]] = field(default_factory=dict)
    # Weeks whose matchups are final: finished weeks plus a started week.
    set_weeks: int = 0
    league_average: float = DEFAULT_LEAGUE_AVERAGE
    # Pick weeks whose ESPN matchups no longer match the placeholder.
    picked: frozenset[int] = frozenset()
    # Best-lineup points from ESPN's rest-of-season projections, by week, as of now.
    rest: dict[int, dict[int, float]] = field(default_factory=dict)

    @property
    def teams(self) -> tuple[int, ...]:
        return tuple(sorted(self.people))

    @property
    def played(self) -> int:
        return len(self.scores)

    @property
    def regular_weeks(self) -> int:
        return len(self.schedule)


@dataclass(frozen=True)
class Odds:
    playoffs: float
    bye: float
    title: float
    # With the points spot (2025-): seeds 1-5 by record, and the 6 seed by points.
    top_five: float = 0.0
    points_spot: float = 0.0
    # Lost the six-team losers' bracket: the Sacko.
    sacko: float = 0.0


@dataclass(frozen=True)
class Record:
    wins: int
    losses: int
    ties: int
    points_for: float

    @property
    def standing_wins(self) -> float:
        return self.wins + self.ties / 2


@dataclass(frozen=True)
class Game:
    """A team's game in the week just finished."""

    opponent: int
    score: float
    opponent_score: float
    # The lowest score that won the top-half game, or None before the top-half game existed.
    cut: float | None
    expected: float


@dataclass(frozen=True)
class Part:
    """One piece of a week's change in odds, in percentage points."""

    playoffs: float
    title: float


@dataclass(frozen=True)
class Effect:
    """How one of the other games that week moved a team, in percentage points."""

    home: int
    away: int
    home_score: float
    away_score: float
    playoffs: float
    title: float


@dataclass(frozen=True)
class Row:
    team: int
    person: str
    rank: int
    move: int
    odds: Odds
    record: Record
    strength: float
    previous_strength: float | None = None
    game: Game | None = None
    # Own game, everyone else's games, and the strength update.
    parts: tuple[Part, Part, Part] | None = None
    # Each of the other games, on top of this team's own result. The other results also
    # interact with each other, so these need not add up exactly to the everyone-else part.
    others: tuple[Effect, ...] | None = None
    # "in" / "out" when mathematically settled, otherwise None.
    playoffs_settled: str | None = None
    bye_settled: str | None = None
    # Every simulation made the playoffs, and a miss needs more than a 165-point week.
    playoffs_full: bool = False


@dataclass(frozen=True)
class WeekView:
    week: int
    spread: float
    rows: tuple[Row, ...]


@dataclass(frozen=True)
class Model:
    """Expected scores for each remaining week, and how much a weekly score varies."""

    means: dict[int, dict[int, float]]
    spread: float
    strength: dict[int, float]

    @property
    def late(self) -> dict[int, float]:
        return self.means[max(self.means)] if self.means else self.strength


def records(season: Season, rules: Rules, upto: int) -> dict[int, Record]:
    """Each team's record through ``upto`` weeks, counting the top-half game."""
    wins = dict.fromkeys(season.teams, 0)
    losses = dict.fromkeys(season.teams, 0)
    ties = dict.fromkeys(season.teams, 0)
    points = dict.fromkeys(season.teams, 0.0)
    for index in range(upto):
        scores = season.scores[index]
        for home, away in season.schedule[index]:
            if scores[home] > scores[away]:
                wins[home] += 1
                losses[away] += 1
            elif scores[home] < scores[away]:
                wins[away] += 1
                losses[home] += 1
            else:
                ties[home] += 1
                ties[away] += 1
        if rules.top_half_game:
            cut = top_half_cut(list(scores.values()))
            for team, score in scores.items():
                if score >= cut:
                    wins[team] += 1
                else:
                    losses[team] += 1
        for team, score in scores.items():
            points[team] += score
    return {
        team: Record(wins[team], losses[team], ties[team], round(points[team], 2))
        for team in season.teams
    }


def top_half_cut(scores: list[float]) -> float:
    """The lowest score in the top half."""
    return sorted(scores, reverse=True)[len(scores) // 2 - 1]


def model(season: Season, upto: int) -> Model:
    """Strengths and the weekly spread after ``upto`` weeks, with ESPN projections blended in."""
    scores: dict[int, list[float]] = {team: [] for team in season.teams}
    for results in season.scores[:upto]:
        for team, score in results.items():
            scores[team].append(score)
    every = [score for values in scores.values() for score in values]
    average = statistics.mean(every) if every else season.league_average
    strength = {
        team: (sum(values) + SHRINK_WEEKS * average) / (len(values) + SHRINK_WEEKS)
        for team, values in scores.items()
    }
    if len(every) >= SPREAD_MIN_SCORES:
        spread = statistics.pstdev(
            [score - strength[team] for team, values in scores.items() for score in values]
        )
    else:
        spread = EARLY_SPREAD
    nxt = season.projected.get(upto + 1, {})
    means: dict[int, dict[int, float]] = {}
    for week in range(upto + 1, season.regular_weeks + 1):
        weight = ESPN_NEXT_WEEK if week == upto + 1 else ESPN_LATER_WEEKS
        espn = nxt
        if week > upto + 1 and upto == season.played and season.rest.get(week):
            espn = season.rest[week]
        means[week] = {
            team: weight * espn[team] + (1 - weight) * strength[team]
            if espn.get(team)
            else strength[team]
            for team in season.teams
        }
    return Model(means, spread * SPREAD_WIDEN, strength)


def seeds_for(rules: Rules, order: list[int], points: list[float]) -> list[int]:
    """Playoff seeds from the standings: from 2025 the last seed is the most points left."""
    if rules.points_seed and rules.playoff_teams == 6:
        top = order[:5]
        rest = order[5:]
        return top + [max(rest, key=lambda team: points[team])]
    return order[: rules.playoff_teams]


def _bracket(rules: Rules, seeds: list[int], game: Callable[[int, int], int]) -> int:
    if len(seeds) == 4:
        return game(game(seeds[0], seeds[3]), game(seeds[1], seeds[2]))
    first, second = game(seeds[2], seeds[5]), game(seeds[3], seeds[4])
    if rules.reseeds:
        low, high = sorted((first, second), key=seeds.index, reverse=True)
        return game(game(seeds[0], low), game(seeds[1], high))
    return game(game(seeds[0], second), game(seeds[1], first))


def _sacko(rest: list[int], game: Callable[[int, int], int]) -> int:
    """Loser of the six-team losers' bracket, ``rest`` best seed first (see bracket.losers_six).

    1 v 6, 2 v 5, 3 v 4. The worst-seeded loser waits; the other two losers play, and the
    loser of that plays him for the Sacko.
    """
    pairs = ((rest[0], rest[5]), (rest[1], rest[4]), (rest[2], rest[3]))
    lost = [low if game(high, low) == high else high for high, low in pairs]
    waits = max(lost, key=rest.index)
    first, second = (team for team in lost if team != waits)
    dropped = second if game(first, second) == first else first
    return waits if game(waits, dropped) == dropped else dropped


def simulate(
    season: Season,
    upto: int,
    fit: Model,
    runs: int = SIMULATIONS,
    fixed: dict[int, float] | None = None,
    known_through: int | None = None,
    chosen: dict[int, tuple[tuple[int, int], ...]] | None = None,
) -> dict[int, Odds]:
    """Play the rest of the regular season and the playoffs ``runs`` times.

    ``fixed`` sets some teams' scores for week ``upto + 1``. Pick weeks after
    ``known_through`` (default ``upto``) are simulated instead of using ESPN's matchups;
    ``chosen`` sets some of an open pick week's matchups, and the rest are still picked.
    """
    rules = rules_for(season.year)
    teams = list(season.teams)
    count = len(teams)
    index = {team: position for position, team in enumerate(teams)}
    known = upto if known_through is None else known_through
    start = records(season, rules, upto)
    base_wins = [start[team].standing_wins for team in teams]
    base_points = [start[team].points_for for team in teams]
    plan: list[_Week] = []
    for week in range(upto + 1, season.regular_weeks + 1):
        mean = [fit.means[week][team] for team in teams]
        pairs = [(index[home], index[away]) for home, away in season.schedule[week - 1]]
        preset: list[tuple[int, int]] = []
        weights: list[float] = []
        if _open_pick(season, upto, week, known):
            preset = [(index[a], index[b]) for a, b in (chosen or {}).get(week, ())]
            pairs = preset
            if len(preset) * 2 < count:
                low = min(mean)
                weights = [math.exp((low - value) / PICK_TEMPERATURE) for value in mean]
        pinned = {index[team]: score for team, score in (fixed or {}).items()}
        plan.append(_Week(week, mean, pairs, preset, weights, pinned if week == upto + 1 else {}))
    late = [fit.late[team] for team in teams]
    spread = fit.spread
    rng = random.Random(SEED)
    gauss = rng.gauss
    half = count - count // 2
    made = [0] * count
    byes = [0] * count
    titles = [0] * count
    top_five = [0] * count
    points_spot = [0] * count
    sackos = [0] * count
    spot_seed = rules.points_seed and rules.playoff_teams == 6
    sacko_six = count - rules.playoff_teams == 6
    # The losers' bracket draws from its own stream, so the playoff and title odds get
    # exactly the draws they had before the Sacko was added.
    losers_gauss = random.Random(SEED + 1).gauss

    def game(first: int, second: int) -> int:
        return first if gauss(late[first], spread) > gauss(late[second], spread) else second

    def losers_game(first: int, second: int) -> int:
        return (
            first
            if losers_gauss(late[first], spread) > losers_gauss(late[second], spread)
            else second
        )

    for run in range(runs):
        # Let a page click through while a week is being simulated.
        if run % 50 == 0:
            time.sleep(0)
        wins = base_wins[:]
        points = base_points[:]
        for step in plan:
            scores = [gauss(value, spread) for value in step.mean]
            for position, score in step.pinned.items():
                scores[position] = score
            matchups = (
                _picks(step.week, teams, wins, points, step.weights, step.preset, rng.random)
                if step.weights
                else step.pairs
            )
            for home, away in matchups:
                if scores[home] > scores[away]:
                    wins[home] += 1
                else:
                    wins[away] += 1
            if rules.top_half_game:
                cut = sorted(scores)[half]
                for position in range(count):
                    if scores[position] >= cut:
                        wins[position] += 1
            for position in range(count):
                points[position] += scores[position]
        order = sorted(range(count), key=lambda team: (-wins[team], -points[team], teams[team]))
        seeds = seeds_for(rules, order, points)
        for place, team in enumerate(seeds):
            made[team] += 1
            if place < rules.byes:
                byes[team] += 1
            if spot_seed:
                if place < 5:
                    top_five[team] += 1
                else:
                    points_spot[team] += 1
        titles[_bracket(rules, seeds, game)] += 1
        if sacko_six:
            seeded = set(seeds)
            sackos[_sacko([team for team in order if team not in seeded], losers_game)] += 1
    return {
        team: Odds(
            made[i] / runs,
            byes[i] / runs,
            titles[i] / runs,
            top_five[i] / runs,
            points_spot[i] / runs,
            sackos[i] / runs,
        )
        for i, team in enumerate(teams)
    }


@dataclass(frozen=True)
class _Week:
    week: int
    mean: list[float]
    # Every matchup when they're known; empty when the week is still to be picked.
    pairs: list[tuple[int, int]]
    # Matchups set ahead of an open pick week's picks.
    preset: list[tuple[int, int]]
    # Each team's chance weight of being picked; empty when no picks are left to make.
    weights: list[float]
    pinned: dict[int, float]


def _picks(
    week: int,
    teams: list[int],
    wins: list[float],
    points: list[float],
    weights: list[float],
    preset: list[tuple[int, int]],
    draw: Callable[[], float],
) -> list[tuple[int, int]]:
    """A pick week: each team on the clock takes a team left, weaker teams more often."""
    order = sorted(range(len(teams)), key=lambda team: (-wins[team], -points[team], teams[team]))
    position = {team: spot for spot, team in enumerate(teams)}
    pairs = list(preset)
    taken = {team for pair in preset for team in pair}
    left = [spot for spot in range(len(teams)) if spot not in taken]
    for team in pick_order(week, tuple(teams[spot] for spot in order)):
        picker = position[team]
        if picker not in left:
            continue
        left.remove(picker)
        target = draw() * sum(weights[other] for other in left)
        opponent = left[-1]
        for other in left:
            target -= weights[other]
            if target <= 0:
                opponent = other
                break
        left.remove(opponent)
        pairs.append((picker, opponent))
    return pairs


def _known_through(season: Season, upto: int) -> int:
    """Matchups known as of ``upto``: a started week counts only for the latest view."""
    return max(upto, season.set_weeks) if upto == season.played else upto


def _open_pick(season: Season, upto: int, week: int, known: int) -> bool:
    """A pick week still to be picked as of ``upto``; entered picks count only for the latest
    view."""
    if not (rules_for(season.year).pick_weeks and week in PICK_WEEKS and week > known):
        return False
    return not (upto == season.played and week in season.picked)


def open_pick_weeks(season: Season) -> list[int]:
    """Pick weeks still to be picked as of the latest week."""
    upto = season.played
    known = _known_through(season, upto)
    return [
        week
        for week in range(upto + 1, season.regular_weeks + 1)
        if _open_pick(season, upto, week, known)
    ]


def what_if(
    season: Season, week: int, pairs: tuple[tuple[int, int], ...], runs: int = SIMULATIONS
) -> dict[int, Odds]:
    """The latest week's odds with some of an open pick week's matchups set."""
    if week not in open_pick_weeks(season):
        raise ValueError(f"Week {week} isn't an open pick week")
    seen = [team for pair in pairs for team in pair]
    if len(seen) != len(set(seen)) or not set(seen) <= set(season.teams):
        raise ValueError("Each team can only be in one matchup")
    upto = season.played
    return simulate(
        season,
        upto,
        model(season, upto),
        runs,
        known_through=_known_through(season, upto),
        chosen={week: pairs},
    )


def best_opponent(
    season: Season, week: int, team: int, baseline: float, runs: int = BEST_RUNS
) -> tuple[int, float]:
    """Who ``team`` should play in ``week`` to raise its playoff chance the most.

    ``baseline`` is that team's current playoff chance, as a fraction. The return is
    the opponent and the change in percentage points. When every opponent lowers the
    chance, this is the smallest drop.
    """
    best: tuple[float, float, int] | None = None
    chosen = 0
    for other in season.teams:
        if other == team:
            continue
        odds = what_if(season, week, ((team, other),), runs=runs)
        score = (odds[team].playoffs, odds[team].title, -other)
        if best is None or score > best:
            best = score
            chosen = other
    assert best is not None
    return chosen, 100 * (best[0] - baseline)


def _race(season: Season, upto: int) -> Race:
    rules = rules_for(season.year)
    start = records(season, rules, upto)
    known = _known_through(season, upto)
    weeks: list[tuple[tuple[int, int], ...] | None] = []
    for week in range(upto + 1, season.regular_weeks + 1):
        open_picks = _open_pick(season, upto, week, known)
        weeks.append(None if open_picks else season.schedule[week - 1])
    return Race(
        teams=season.teams,
        wins={team: start[team].standing_wins for team in season.teams},
        points={team: start[team].points_for for team in season.teams},
        weeks=tuple(weeks),
        top_half=rules.top_half_game,
    )


def settle(
    season: Season, upto: int, odds: dict[int, Odds], seconds: int = SOLVE_SECONDS
) -> dict[int, tuple[str | None, str | None]]:
    """Playoff and bye spots that are mathematically decided, as "in" or "out".

    Only teams the simulations put at 0% or 100% are checked: any simulated season that
    went the other way already proves the spot is open.
    """
    rules = rules_for(season.year)
    record_spots = 5 if rules.points_seed and rules.playoff_teams == 6 else rules.playoff_teams
    points_spot = record_spots != rules.playoff_teams
    race = _race(season, upto)
    result: dict[int, tuple[str | None, str | None]] = {}
    if not race.weeks:
        for team, chance in odds.items():
            result[team] = (
                "in" if chance.playoffs else "out",
                ("in" if chance.bye else "out") if rules.byes else None,
            )
        return result
    for team in season.teams:
        chance = odds[team]
        playoffs = bye = None
        if (
            chance.playoffs == 1
            and can_miss(race, team, record_spots, points_spot, seconds) is False
        ):
            playoffs = "in"
        if (
            chance.playoffs == 0
            and can_make(race, team, record_spots, points_spot, seconds) is False
        ):
            playoffs = bye = "out"
        if rules.byes and bye is None:
            if chance.bye == 1 and can_miss(race, team, rules.byes, False, seconds) is False:
                bye = playoffs = "in"
            elif chance.bye == 0 and can_make(race, team, rules.byes, False, seconds) is False:
                bye = "out"
        result[team] = (playoffs, bye)
    return result


@dataclass
class _Point:
    fit: Model
    odds: dict[int, Odds]


def _order(odds: dict[int, Odds]) -> list[int]:
    return sorted(odds, key=lambda team: (-odds[team].title, -odds[team].playoffs, team))


def _points(value: float) -> float:
    return round(100 * value, 1)


def week_view(
    season: Season,
    upto: int,
    point: _Point,
    before: _Point | None,
    runs: int = SIMULATIONS,
    exact: bool = True,
    explain: bool = True,
) -> WeekView:
    """The rankings after ``upto`` weeks, and what moved each team since the week before.

    ``explain`` splits the week's move into the team's own game, the other games, and
    the strength update. That costs a simulation per game, so only the latest week asks
    for it. Earlier weeks are the odds, which is what the title chart draws.
    """
    rules = rules_for(season.year)
    known = _known_through(season, upto)
    order = _order(point.odds)
    previous = _order(before.odds) if before else order
    record = records(season, rules, upto)
    seconds = SOLVE_SECONDS if upto == season.played else EARLIER_SOLVE_SECONDS
    settled = settle(season, upto, point.odds, seconds) if exact else {}
    full: set[int] = set()
    if exact:
        record_spots = (
            5 if rules.points_seed and rules.playoff_teams == 6 else rules.playoff_teams
        )
        points_spot = record_spots != rules.playoff_teams
        race = _race(season, upto)
        if race.weeks:
            for team, chance in point.odds.items():
                if chance.playoffs != 1 or settled.get(team, (None, None))[0] == "in":
                    continue
                if (
                    can_miss(race, team, record_spots, points_spot, seconds, REALISTIC_SWING)
                    is False
                ):
                    full.add(team)
    games: dict[int, Game] = {}
    parts: dict[int, tuple[Part, Part, Part]] = {}
    others: dict[int, tuple[Effect, ...]] = {}
    if explain and before is not None and upto >= 1:
        scores = season.scores[upto - 1]
        cut = top_half_cut(list(scores.values())) if rules.top_half_game else None
        league = simulate(season, upto, before.fit, runs, known_through=known)
        by_game: dict[tuple[int, int], dict[int, Odds]] = {}
        for home, away in season.schedule[upto - 1]:
            own = simulate(
                season,
                upto - 1,
                before.fit,
                runs,
                fixed={home: scores[home], away: scores[away]},
            )
            by_game[(home, away)] = own
            for team, opponent in ((home, away), (away, home)):
                games[team] = Game(
                    opponent=opponent,
                    score=scores[team],
                    opponent_score=scores[opponent],
                    cut=cut,
                    expected=round(before.fit.means[upto][team], 1),
                )
                was, now = before.odds[team], point.odds[team]
                parts[team] = (
                    Part(
                        _points(own[team].playoffs - was.playoffs),
                        _points(own[team].title - was.title),
                    ),
                    Part(
                        _points(league[team].playoffs - own[team].playoffs),
                        _points(league[team].title - own[team].title),
                    ),
                    Part(
                        _points(now.playoffs - league[team].playoffs),
                        _points(now.title - league[team].title),
                    ),
                )
        # Each other game is measured on top of the team's own result, so the list builds on
        # the own-game part the way the everyone-else part does.
        effects: dict[int, list[Effect]] = {team: [] for team in games}
        for first, second in combinations(by_game, 2):
            both = simulate(
                season,
                upto - 1,
                before.fit,
                runs,
                fixed={team: scores[team] for team in (*first, *second)},
            )
            for mine, other in ((first, second), (second, first)):
                for team in mine:
                    effects[team].append(
                        Effect(
                            home=other[0],
                            away=other[1],
                            home_score=scores[other[0]],
                            away_score=scores[other[1]],
                            playoffs=_points(both[team].playoffs - by_game[mine][team].playoffs),
                            title=_points(both[team].title - by_game[mine][team].title),
                        )
                    )
        others = {team: tuple(found) for team, found in effects.items()}
    rows = []
    for place, team in enumerate(order, start=1):
        playoffs, bye = settled.get(team, (None, None))
        rows.append(
            Row(
                team=team,
                person=season.people[team],
                rank=place,
                move=previous.index(team) + 1 - place if before else 0,
                odds=point.odds[team],
                record=record[team],
                strength=round(point.fit.strength[team], 1),
                previous_strength=round(before.fit.strength[team], 1) if before else None,
                game=games.get(team),
                parts=parts.get(team),
                others=others.get(team),
                playoffs_settled=playoffs,
                bye_settled=bye,
                playoffs_full=team in full,
            )
        )
    return WeekView(week=upto, spread=round(point.fit.spread, 1), rows=tuple(rows))


def build(
    season: Season,
    runs: int = SIMULATIONS,
    publish: Callable[[dict[int, WeekView]], None] | None = None,
    exact: bool = True,
    keep: dict[int, WeekView] | None = None,
) -> dict[int, WeekView]:
    """Every week's view, the latest first so the page has it soonest, then the rest newest
    first. Views in ``keep`` are reused for weeks before the latest."""
    points: dict[int, _Point] = {}

    def point(upto: int) -> _Point:
        if upto not in points:
            fit = model(season, upto)
            known = _known_through(season, upto)
            points[upto] = _Point(fit, simulate(season, upto, fit, runs, known_through=known))
        return points[upto]

    def view(upto: int, *, explain: bool) -> WeekView:
        before = point(upto - 1) if upto >= 1 else None
        return week_view(season, upto, point(upto), before, runs, exact, explain=explain)

    latest = min(season.played, season.regular_weeks)
    views = {latest: view(latest, explain=True)}
    if publish:
        publish(dict(views))
        time.sleep(0)
    for upto in range(latest - 1, -1, -1):
        if keep and upto in keep:
            views[upto] = keep[upto]
            continue
        views[upto] = view(upto, explain=False)
        if publish:
            publish(dict(views))
            time.sleep(0)
    if publish:
        publish(dict(views))
    return views


def league_average(record: Any) -> float:
    """A season's average team score from its history record, or the default without one."""
    scores = [score for week in getattr(record, "weeks", ()) for _team, score in week.scores]
    return float(statistics.mean(scores)) if scores else DEFAULT_LEAGUE_AVERAGE


def season_from_league(
    league: Any,
    person: Callable[[Any], str],
    finished: int,
    started: bool,
    boxes: Callable[[int], list[Any]],
    league_average: float,
    placeholders: dict[int, tuple[tuple[int, int], ...]] | None = None,
) -> Season:
    """This season from ESPN, through the ``finished`` weeks.

    A finished week whose schedule total is still 0 uses that week's box score.
    A week in ``placeholders`` whose ESPN matchups differ from it has its picks entered."""
    regular = int(league.settings.reg_season_count)
    teams = list(league.teams)
    schedule = []
    for index in range(regular):
        pairs: set[tuple[int, int]] = set()
        for team in teams:
            opponent = team.schedule[index] if index < len(team.schedule) else None
            other = getattr(opponent, "team_id", None)
            if other is not None and other != team.team_id:
                low, high = sorted((int(team.team_id), int(other)))
                pairs.add((low, high))
        schedule.append(tuple(sorted(pairs)))
    played = min(finished, regular)
    projected: dict[int, dict[int, float]] = {}
    score_rows: list[dict[int, float]] = []
    for week in range(1, min(played + 1, regular) + 1):
        week_scores = (
            {int(team.team_id): float(team.scores[week - 1] or 0) for team in teams}
            if week <= played
            else None
        )
        week_projection: dict[int, float] = {}
        totals: dict[int, float] = {}
        for box in boxes(week):
            home = getattr(box, "home_team", None)
            away = getattr(box, "away_team", None)
            if not home or not away:
                continue
            home_id = int(home.team_id)
            away_id = int(away.team_id)
            week_projection[home_id] = float(box.home_projected or 0)
            week_projection[away_id] = float(box.away_projected or 0)
            totals[home_id] = float(getattr(box, "home_score", 0) or 0)
            totals[away_id] = float(getattr(box, "away_score", 0) or 0)
        if week_scores is not None:
            for team_id, score in week_scores.items():
                if score == 0 and totals.get(team_id):
                    week_scores[team_id] = totals[team_id]
            score_rows.append(week_scores)
        projected[week] = week_projection
    scores = tuple(score_rows)
    return Season(
        year=int(league.year),
        people={int(team.team_id): person(team) for team in teams},
        schedule=tuple(schedule),
        scores=scores,
        projected=projected,
        set_weeks=played + 1 if started and played < regular else played,
        league_average=league_average,
        picked=frozenset(
            week
            for week, pairs in (placeholders or {}).items()
            if 1 <= week <= regular
            and len(schedule[week - 1]) == len(pairs)
            and schedule[week - 1] != tuple(sorted(pairs))
        ),
    )


def load_placeholders(
    year: int, path: str = PLACEHOLDER_FILE
) -> dict[int, tuple[tuple[int, int], ...]]:
    """The saved placeholder matchups for ``year``'s pick weeks, or none without a file."""
    try:
        with open(path, encoding="utf-8") as handle:
            weeks = json.load(handle).get(str(year), {})
    except (OSError, ValueError):
        return {}
    return {
        int(week): tuple(sorted((min(a, b), max(a, b)) for a, b in pairs))
        for week, pairs in weeks.items()
    }


def live_view(season: Season, finished: WeekView, runs: int = SIMULATIONS) -> WeekView | None:
    """Odds if the week in progress ends at ESPN's live projections.

    The record stays the last finished week. Projected points are not added to it.
    """
    week = season.played + 1
    if week > season.regular_weeks or season.set_weeks < week:
        return None
    projections = season.projected.get(week) or {}
    if any(team not in projections for team in season.teams):
        return None
    fit = model(season, season.played)
    odds = simulate(season, season.played, fit, runs, fixed=projections)
    order = _order(odds)
    previous = [row.team for row in finished.rows]
    record = records(season, rules_for(season.year), season.played)
    rows = []
    for place, team in enumerate(order, start=1):
        rows.append(
            Row(
                team=team,
                person=season.people[team],
                rank=place,
                move=previous.index(team) + 1 - place,
                odds=odds[team],
                record=record[team],
                strength=round(fit.strength[team], 1),
                previous_strength=round(fit.strength[team], 1),
            )
        )
    return WeekView(week=week, spread=round(fit.spread, 1), rows=tuple(rows))


def to_json(views: dict[int, WeekView]) -> list[dict[str, Any]]:
    """Every week's view for the page, week 0 first."""
    out = []
    for week in sorted(views):
        view = views[week]
        rows = []
        for row in view.rows:
            item: dict[str, Any] = {
                "team": row.team,
                "person": row.person,
                "rank": row.rank,
                "move": row.move,
                "playoffs": _points(row.odds.playoffs),
                "bye": _points(row.odds.bye),
                "title": _points(row.odds.title),
                "top_five": _points(row.odds.top_five),
                "points_spot": _points(row.odds.points_spot),
                "sacko": _points(row.odds.sacko),
                "wins": row.record.wins,
                "losses": row.record.losses,
                "ties": row.record.ties,
                "points_for": row.record.points_for,
                "strength": row.strength,
                "previous_strength": row.previous_strength,
                "playoffs_settled": row.playoffs_settled,
                "bye_settled": row.bye_settled,
                "playoffs_full": row.playoffs_full,
            }
            if row.game:
                item["game"] = {
                    "opponent": row.game.opponent,
                    "score": row.game.score,
                    "opponent_score": row.game.opponent_score,
                    "cut": row.game.cut,
                    "expected": row.game.expected,
                }
            if row.parts:
                item["parts"] = [[part.playoffs, part.title] for part in row.parts]
            if row.others:
                item["others"] = [
                    {
                        "teams": [effect.home, effect.away],
                        "scores": [effect.home_score, effect.away_score],
                        "playoffs": effect.playoffs,
                        "title": effect.title,
                    }
                    for effect in row.others
                ]
            rows.append(item)
        out.append({"week": view.week, "spread": view.spread, "rows": rows})
    return out
