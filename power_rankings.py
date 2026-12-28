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
from dataclasses import dataclass, field, replace
from itertools import combinations
from typing import Any

from clinch import REALISTIC_SWING, SOLVE_SECONDS, Race, can_make, can_miss
from constants import NON_STARTER_SLOTS
from espn_history import sitting_teams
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
    # ESPN playoff matchups, first playoff week first. A bye is left out.
    playoff_games: tuple[tuple[tuple[int, int], ...], ...] = ()
    # Week in progress: points already scored, points still expected, and teams whose
    # starters are all finished.
    live_score: dict[int, float] = field(default_factory=dict)
    live_left: dict[int, float] = field(default_factory=dict)
    live_done: frozenset[int] = frozenset()

    @property
    def teams(self) -> tuple[int, ...]:
        return tuple(sorted(self.people))

    @property
    def played(self) -> int:
        return len(self.scores)

    @property
    def regular_weeks(self) -> int:
        return len(self.schedule)

    @property
    def last_week(self) -> int:
        """The last week rankings publish: the title and the Sacko are decided then."""
        rounds = 3 if rules_for(self.year).playoff_teams == 6 else 2
        return self.regular_weeks + rounds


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
    # True while this week's game is still being played.
    live: bool = False


@dataclass(frozen=True)
class Part:
    """One piece of a week's change in odds, in percentage points."""

    playoffs: float
    title: float
    bye: float = 0.0
    top_five: float = 0.0
    points_spot: float = 0.0
    sacko: float = 0.0


@dataclass(frozen=True)
class Effect:
    """How one of the other games that week moved a team, in percentage points."""

    home: int
    away: int
    home_score: float
    away_score: float
    playoffs: float
    title: float
    bye: float = 0.0
    top_five: float = 0.0
    points_spot: float = 0.0
    sacko: float = 0.0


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
    # Title or Sacko cannot happen from the games already finished.
    title_closed: bool = False
    sacko_closed: bool = False


@dataclass(frozen=True)
class WeekView:
    week: int
    spread: float
    rows: tuple[Row, ...]
    # False when a saved week only stored Title and Playoffs in Why it moved.
    wide_parts: bool = True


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
    # Playoff weeks do not change the regular-season record or the seeds.
    for index in range(min(upto, season.regular_weeks)):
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


def _week_score(
    season: Season,
    upto: int,
    week: int,
    team_id: int,
    fixed: dict[int, float] | None,
) -> float | None:
    """A finished playoff score, or a pinned score for the week being played."""
    if week <= upto and week - 1 < len(season.scores) and team_id in season.scores[week - 1]:
        return float(season.scores[week - 1][team_id])
    if fixed and week == upto + 1 and team_id in fixed:
        return float(fixed[team_id])
    return None


def _decide(
    first: int,
    second: int,
    week: int,
    season: Season,
    upto: int,
    teams: list[int],
    fixed: dict[int, float] | None,
    game: Callable[[int, int], int],
) -> int:
    """The winner of one playoff game. A finished game uses the real scores."""
    one = _week_score(season, upto, week, teams[first], fixed)
    two = _week_score(season, upto, week, teams[second], fixed)
    if one is not None and two is not None and one != two:
        return first if one > two else second
    return game(first, second)


def _title_left(
    rules: Rules,
    seeds: list[int],
    season: Season,
    upto: int,
    teams: list[int],
    fixed: dict[int, float] | None,
    game: Callable[[int, int], int],
) -> int:
    """The champion after locking every playoff game that already has a score."""
    start = season.regular_weeks

    def winner(first: int, second: int, week: int) -> int:
        return _decide(first, second, week, season, upto, teams, fixed, game)

    if len(seeds) == 4:
        high = winner(seeds[0], seeds[3], start + 1)
        low = winner(seeds[1], seeds[2], start + 1)
        return winner(high, low, start + 2)
    low = winner(seeds[2], seeds[5], start + 1)
    high = winner(seeds[3], seeds[4], start + 1)
    if rules.reseeds:
        worst, other = sorted((low, high), key=seeds.index, reverse=True)
        one = winner(seeds[0], worst, start + 2)
        two = winner(seeds[1], other, start + 2)
    else:
        one = winner(seeds[0], high, start + 2)
        two = winner(seeds[1], low, start + 2)
    return winner(one, two, start + 3)


def _sacko_left(
    rest: list[int],
    season: Season,
    upto: int,
    teams: list[int],
    fixed: dict[int, float] | None,
    game: Callable[[int, int], int],
) -> int:
    """The Sacko after locking every losers'-bracket game that already has a score."""
    start = season.regular_weeks

    def winner(first: int, second: int, week: int) -> int:
        return _decide(first, second, week, season, upto, teams, fixed, game)

    pairs = ((rest[0], rest[5]), (rest[1], rest[4]), (rest[2], rest[3]))
    lost = [low if winner(high, low, start + 1) == high else high for high, low in pairs]
    waits = max(lost, key=rest.index)
    first, second = (team for team in lost if team != waits)
    dropped = second if winner(first, second, start + 2) == first else first
    return waits if winner(waits, dropped, start + 3) == dropped else dropped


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
    live: bool = False,
    live_teams: frozenset[int] | None = None,
) -> dict[int, Odds]:
    """Play the rest of the regular season and the playoffs ``runs`` times.

    ``fixed`` sets some teams' scores for week ``upto + 1``. Pick weeks after
    ``known_through`` (default ``upto``) are simulated instead of using ESPN's matchups;
    ``chosen`` sets some of an open pick week's matchups, and the rest are still picked.
    ``live`` draws the week in progress around the live projection, with points already
    scored left locked, so the favorite keeps a chance to lose. ``live_teams`` limits
    that draw to those teams, so one live game can be measured on its own.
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
        drawn = _draw_live(season, fit, gauss) if live else None
        for step in plan:
            scores = [gauss(value, spread) for value in step.mean]
            for position, score in step.pinned.items():
                scores[position] = score
            if drawn is not None and step.week == upto + 1:
                for position, team in enumerate(teams):
                    if live_teams is None or team in live_teams:
                        scores[position] = drawn[team]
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
        # Regular-season weeks keep the old playoff draws. After that, a finished
        # playoff game stays as it was played, and only the games still left are drawn.
        locked_scores: dict[int, float] | None = drawn if drawn is not None else fixed
        if drawn is not None and live_teams is not None:
            locked_scores = {
                team: score for team, score in drawn.items() if team in live_teams
            }
        lock = upto > season.regular_weeks or (upto == season.regular_weeks and bool(locked_scores))
        if lock:
            titles[_title_left(rules, seeds, season, upto, teams, locked_scores, game)] += 1
        else:
            titles[_bracket(rules, seeds, game)] += 1
        if sacko_six:
            seeded = set(seeds)
            rest = [team for team in order if team not in seeded]
            if lock:
                sackos[_sacko_left(rest, season, upto, teams, locked_scores, losers_game)] += 1
            else:
                sackos[_sacko(rest, losers_game)] += 1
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


def week_pairs(season: Season, week: int) -> tuple[tuple[int, int], ...]:
    """That week's matchups. A playoff bye is not a matchup."""
    if week <= season.regular_weeks:
        return season.schedule[week - 1]
    index = week - season.regular_weeks - 1
    if 0 <= index < len(season.playoff_games):
        return season.playoff_games[index]
    return ()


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


def _part(before: Odds, after: Odds) -> Part:
    """The change from ``before`` to ``after``, in tenths of a percent."""
    return Part(
        playoffs=_points(after.playoffs - before.playoffs),
        title=_points(after.title - before.title),
        bye=_points(after.bye - before.bye),
        top_five=_points(after.top_five - before.top_five),
        points_spot=_points(after.points_spot - before.points_spot),
        sacko=_points(after.sacko - before.sacko),
    )


def _zero_part() -> Part:
    return Part(0.0, 0.0)


def _part_json(part: Part) -> list[float]:
    return [part.playoffs, part.title, part.bye, part.top_five, part.points_spot, part.sacko]


def _part_from_json(raw: list[Any]) -> tuple[Part, bool]:
    """A saved part. Two numbers are Title and Playoffs only."""
    wide = len(raw) >= 6
    return (
        Part(
            playoffs=float(raw[0]),
            title=float(raw[1]),
            bye=float(raw[2]) if wide else 0.0,
            top_five=float(raw[3]) if wide else 0.0,
            points_spot=float(raw[4]) if wide else 0.0,
            sacko=float(raw[5]) if wide else 0.0,
        ),
        wide,
    )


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
        record_spots = 5 if rules.points_seed and rules.playoff_teams == 6 else rules.playoff_teams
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
        regular = upto <= season.regular_weeks
        cut = top_half_cut(list(scores.values())) if rules.top_half_game and regular else None
        expected = before.fit.means.get(upto) or before.fit.strength
        league = simulate(season, upto, before.fit, runs, known_through=known)
        by_game: dict[tuple[int, int], dict[int, Odds]] = {}
        for home, away in week_pairs(season, upto):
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
                    expected=round(expected[team], 1),
                )
                was, now = before.odds[team], point.odds[team]
                parts[team] = (
                    _part(was, own[team]),
                    _part(own[team], league[team]),
                    _part(league[team], now),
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
                    moved = _part(by_game[mine][team], both[team])
                    effects[team].append(
                        Effect(
                            home=other[0],
                            away=other[1],
                            home_score=scores[other[0]],
                            away_score=scores[other[1]],
                            playoffs=moved.playoffs,
                            title=moved.title,
                            bye=moved.bye,
                            top_five=moved.top_five,
                            points_spot=moved.points_spot,
                            sacko=moved.sacko,
                        )
                    )
        # A bye has no game of its own. Its move is everyone else's games, then strength.
        for team in season.teams:
            if team in games or team not in scores:
                continue
            was, now = before.odds[team], point.odds[team]
            parts[team] = (
                _zero_part(),
                _part(was, league[team]),
                _part(league[team], now),
            )
            effects[team] = [
                Effect(
                    home=home,
                    away=away,
                    home_score=scores[home],
                    away_score=scores[away],
                    playoffs=_part(was, by_game[(home, away)][team]).playoffs,
                    title=_part(was, by_game[(home, away)][team]).title,
                    bye=_part(was, by_game[(home, away)][team]).bye,
                    top_five=_part(was, by_game[(home, away)][team]).top_five,
                    points_spot=_part(was, by_game[(home, away)][team]).points_spot,
                    sacko=_part(was, by_game[(home, away)][team]).sacko,
                )
                for home, away in by_game
            ]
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

    latest = min(season.played, season.last_week)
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
    return {week: mark_closed(season, view) for week, view in views.items()}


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
    rounds = 3 if rules_for(int(league.year)).playoff_teams == 6 else 2
    last = regular + rounds
    schedule = []
    playoff_games = []
    for index in range(last):
        pairs: set[tuple[int, int]] = set()
        for team in teams:
            opponent = team.schedule[index] if index < len(team.schedule) else None
            other = getattr(opponent, "team_id", None)
            if other is not None and other != team.team_id:
                low, high = sorted((int(team.team_id), int(other)))
                pairs.add((low, high))
        if index < regular:
            schedule.append(tuple(sorted(pairs)))
        else:
            sitting = sitting_teams(teams, int(league.year), index + 1, regular)
            kept = (pair for pair in pairs if pair[0] not in sitting and pair[1] not in sitting)
            playoff_games.append(tuple(sorted(kept)))
    played = min(finished, last)
    projected: dict[int, dict[int, float]] = {}
    score_rows: list[dict[int, float]] = []
    live_score: dict[int, float] = {}
    live_left: dict[int, float] = {}
    live_done: frozenset[int] = frozenset()
    for week in range(1, min(played + 1, last) + 1):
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
        if started and week == played + 1:
            live_score, live_left, live_done = _live_week(boxes(week))
    scores = tuple(score_rows)
    return Season(
        year=int(league.year),
        people={int(team.team_id): person(team) for team in teams},
        schedule=tuple(schedule),
        scores=scores,
        projected=projected,
        set_weeks=played + 1 if started and played < last else played,
        league_average=league_average,
        picked=frozenset(
            week
            for week, pairs in (placeholders or {}).items()
            if 1 <= week <= regular
            and len(schedule[week - 1]) == len(pairs)
            and schedule[week - 1] != tuple(sorted(pairs))
        ),
        playoff_games=tuple(playoff_games),
        live_score=live_score,
        live_left=live_left,
        live_done=live_done,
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


def _side_live(box: Any, side: str) -> tuple[int, float, float, bool] | None:
    """One team's id, points scored, points still expected, and whether that side is done."""
    team = getattr(box, f"{side}_team", None)
    if not team:
        return None
    team_id = int(team.team_id)
    score = float(getattr(box, f"{side}_score", 0) or 0)
    projected = float(getattr(box, f"{side}_projected", 0) or 0)
    lineup = list(getattr(box, f"{side}_lineup", None) or [])
    starters = [
        player for player in lineup if getattr(player, "slot_position", "") not in NON_STARTER_SLOTS
    ]
    done = bool(starters) and all(
        getattr(player, "on_bye_week", False)
        or int(getattr(player, "game_played", 100) or 0) >= 100
        for player in starters
    )
    left = 0.0 if done else max(0.0, projected - score)
    return team_id, score, left, done


def _live_week(boxes: list[Any]) -> tuple[dict[int, float], dict[int, float], frozenset[int]]:
    """Current points, remaining projection, and finished teams for the week in progress."""
    scores: dict[int, float] = {}
    left: dict[int, float] = {}
    done: set[int] = set()
    for box in boxes:
        for side in ("home", "away"):
            found = _side_live(box, side)
            if found is None:
                continue
            team_id, score, remaining, finished = found
            scores[team_id] = score
            left[team_id] = remaining
            if finished:
                done.add(team_id)
    return scores, left, frozenset(done)


def _draw_live(
    season: Season, fit: Model, gauss: Callable[[float, float], float]
) -> dict[int, float]:
    """One draw of the week in progress. Scored points stay. The rest varies."""
    week = season.played + 1
    projections = dict(season.projected.get(week) or {})
    scale = float(season.league_average) or DEFAULT_LEAGUE_AVERAGE
    drawn: dict[int, float] = {}
    for team in season.teams:
        locked = float(season.live_score.get(team, 0.0))
        if team in season.live_done:
            drawn[team] = locked
            continue
        if team in season.live_left:
            left = float(season.live_left[team])
        else:
            projected = float(projections.get(team, fit.strength[team]))
            left = max(0.0, projected - locked)
        if left <= 0:
            drawn[team] = (
                locked
                if team in season.live_score
                else float(projections.get(team, fit.strength[team]))
            )
            continue
        share = min(1.0, left / scale)
        extra = max(0.0, gauss(left, fit.spread * math.sqrt(share)))
        drawn[team] = locked + extra
    return drawn


def _known_score(season: Season, week: int, team: int, live: bool) -> float | None:
    """A finished score, or a live score whose starters are all done."""
    if week <= season.played and week - 1 < len(season.scores) and team in season.scores[week - 1]:
        return float(season.scores[week - 1][team])
    if live and week == season.played + 1 and team in season.live_done:
        return float(season.live_score.get(team, 0.0))
    return None


def _seed_groups(season: Season) -> tuple[list[int], list[int]]:
    """Playoff seeds and the rest, best first, from the regular-season table."""
    rules = rules_for(season.year)
    table = records(season, rules, min(season.played, season.regular_weeks))
    order = sorted(
        season.teams,
        key=lambda team: (-table[team].standing_wins, -table[team].points_for, team),
    )
    if rules.points_seed and rules.playoff_teams == 6:
        seeds = order[:5] + [max(order[5:], key=lambda team: table[team].points_for)]
    else:
        seeds = order[: rules.playoff_teams]
    rest = [team for team in order if team not in set(seeds)]
    return seeds, rest


def _winners_of(season: Season, week: int, first: int, second: int, live: bool) -> tuple[int, ...]:
    """Who can still win this game. A finished game has one winner."""
    one = _known_score(season, week, first, live)
    two = _known_score(season, week, second, live)
    if one is not None and two is not None and one != two:
        return (first if one > two else second,)
    return (first, second)


def _title_open(season: Season, live: bool) -> set[int]:
    """Teams that can still win the title from the games already finished."""
    rules = rules_for(season.year)
    seeds, _rest = _seed_groups(season)
    start = season.regular_weeks

    def possible(first: tuple[int, ...], second: tuple[int, ...], week: int) -> set[int]:
        found: set[int] = set()
        for left in first:
            for right in second:
                found.update(_winners_of(season, week, left, right, live))
        return found

    if len(seeds) == 4:
        high = possible((seeds[0],), (seeds[3],), start + 1)
        low = possible((seeds[1],), (seeds[2],), start + 1)
        return possible(tuple(high), tuple(low), start + 2)
    low = possible((seeds[2],), (seeds[5],), start + 1)
    high = possible((seeds[3],), (seeds[4],), start + 1)
    champs: set[int] = set()
    for low_winner in low:
        for high_winner in high:
            if rules.reseeds:
                worst, other = sorted((low_winner, high_winner), key=seeds.index, reverse=True)
            else:
                worst, other = high_winner, low_winner
            one = possible((seeds[0],), (worst,), start + 2)
            two = possible((seeds[1],), (other,), start + 2)
            champs |= possible(tuple(one), tuple(two), start + 3)
    return champs


def _sacko_open(season: Season, live: bool) -> set[int]:
    """Teams that can still finish as the Sacko from the games already finished."""
    _seeds, rest = _seed_groups(season)
    if len(rest) != 6:
        return set()
    start = season.regular_weeks
    opening = ((rest[0], rest[5]), (rest[1], rest[4]), (rest[2], rest[3]))
    lost_sets = [_winners_of(season, start + 1, high, low, live) for high, low in opening]
    # _winners_of returns who can win. The loser is the other side.
    loser_options: list[set[int]] = []
    for (high, low), winners in zip(opening, lost_sets, strict=True):
        losers = set()
        if high in winners:
            losers.add(low)
        if low in winners:
            losers.add(high)
        loser_options.append(losers)
    open_teams: set[int] = set()
    for first in loser_options[0]:
        for second in loser_options[1]:
            for third in loser_options[2]:
                lost = [first, second, third]
                if len(set(lost)) != 3:
                    continue
                waits = max(lost, key=rest.index)
                others = [team for team in lost if team != waits]
                for winner in _winners_of(season, start + 2, others[0], others[1], live):
                    dropped = others[1] if winner == others[0] else others[0]
                    for finalist in _winners_of(season, start + 3, waits, dropped, live):
                        open_teams.add(dropped if finalist == waits else waits)
    return open_teams


def mark_closed(season: Season, view: WeekView, *, live: bool = False) -> WeekView:
    """Mark a title or Sacko that the finished games have already ruled out."""
    if view.week < season.regular_weeks or season.played < season.regular_weeks:
        rows = []
        for row in view.rows:
            title_closed = row.playoffs_settled == "out"
            sacko_closed = row.playoffs_settled == "in" or row.bye_settled == "in"
            rows.append(replace(row, title_closed=title_closed, sacko_closed=sacko_closed))
        marked = tuple(rows)
        if marked == view.rows:
            return view
        return replace(view, rows=marked)
    known = (
        season
        if live
        else replace(
            season,
            scores=season.scores[: view.week],
            live_score={},
            live_left={},
            live_done=frozenset(),
        )
    )
    title_open = _title_open(known, live)
    sacko_open = _sacko_open(known, live)
    marked = tuple(
        replace(
            row,
            title_closed=row.team not in title_open,
            sacko_closed=bool(sacko_open) and row.team not in sacko_open,
        )
        for row in view.rows
    )
    if marked == view.rows:
        return view
    return replace(view, rows=marked)


def with_standings_live(season: Season, rows: list[dict[str, Any]]) -> Season:
    """This week's live scores and ESPN projections from the standings fetch.

    Rows without a team id are left out, so a standings payload that has not
    stored ids yet leaves the season as the box scores built it.
    """
    week = season.played + 1
    if week > season.last_week or not rows:
        return season
    found: dict[int, dict[str, Any]] = {}
    for row in rows:
        team = row.get("team_id")
        if team is None:
            continue
        found[int(team)] = row
    if not found:
        return season
    projected = {item: dict(values) for item, values in season.projected.items()}
    week_projection = dict(projected.get(week) or {})
    live_score = dict(season.live_score)
    live_left = dict(season.live_left)
    done = set(season.live_done)
    started = season.set_weeks >= week
    for team_id, row in found.items():
        score = float(row.get("live_score") or 0)
        projected_score = float(row.get("projected_score") or 0)
        finished = bool(row.get("live_done"))
        week_projection[team_id] = projected_score
        live_score[team_id] = score
        live_left[team_id] = 0.0 if finished else max(0.0, projected_score - score)
        if finished:
            done.add(team_id)
        else:
            done.discard(team_id)
        if score:
            started = True
    projected[week] = week_projection
    set_weeks = season.set_weeks
    if started and season.played < season.last_week:
        set_weeks = max(set_weeks, season.played + 1)
    return replace(
        season,
        projected=projected,
        live_score=live_score,
        live_left=live_left,
        live_done=frozenset(done),
        set_weeks=set_weeks,
    )


def live_inputs(season: Season) -> tuple[Any, ...]:
    """The live inputs that change the Live table, rounded the way the page shows them."""
    week = season.played + 1
    projected = season.projected.get(week) or {}
    return (
        week,
        season.set_weeks,
        tuple(sorted((team, round(float(score), 2)) for team, score in projected.items())),
        tuple(sorted((team, round(float(score), 2)) for team, score in season.live_score.items())),
        tuple(sorted((team, round(float(left), 2)) for team, left in season.live_left.items())),
        tuple(sorted(season.live_done)),
    )


def live_view(season: Season, finished: WeekView, runs: int = SIMULATIONS) -> WeekView | None:
    """Odds for the week in progress, using each unfinished game's chance to win.

    The record stays the last finished week. Projected points are not added to it.
    """
    week = season.played + 1
    if week > season.last_week or season.set_weeks < week:
        return None
    projections = dict(season.projected.get(week) or {})
    playing = {team for pair in week_pairs(season, week) for team in pair}
    if not playing or any(team not in projections for team in playing):
        return None
    fit = model(season, season.played)
    odds = simulate(season, season.played, fit, runs, live=True)
    order = _order(odds)
    previous = [row.team for row in finished.rows]
    record = records(season, rules_for(season.year), season.played)
    games = _live_games(season, projections)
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
                game=games.get(team),
            )
        )
    view = WeekView(week=week, spread=round(fit.spread, 1), rows=tuple(rows))
    marked = mark_closed(season, view, live=True)
    if week <= season.regular_weeks:
        closed = {row.team: row for row in finished.rows}
        marked = replace(
            marked,
            rows=tuple(
                replace(
                    row,
                    title_closed=closed[row.team].playoffs_settled == "out",
                    sacko_closed=closed[row.team].playoffs_settled == "in"
                    or closed[row.team].bye_settled == "in",
                    playoffs_settled=(
                        "out" if closed[row.team].playoffs_settled == "out" else None
                    ),
                )
                for row in marked.rows
            ),
        )
    return marked


def _live_games(season: Season, projections: dict[int, float]) -> dict[int, Game]:
    """This week's live score, opponent, and projection. A playoff bye has no game."""
    games: dict[int, Game] = {}
    week = season.played + 1
    for home, away in week_pairs(season, week):
        for team, opponent in ((home, away), (away, home)):
            games[team] = Game(
                opponent=opponent,
                score=float(season.live_score.get(team, 0.0)),
                opponent_score=float(season.live_score.get(opponent, 0.0)),
                cut=None,
                expected=round(float(projections.get(team, 0.0)), 1),
                live=True,
            )
    return games


def _effect(
    home: int,
    away: int,
    home_score: float,
    away_score: float,
    moved: Part,
) -> Effect:
    return Effect(
        home=home,
        away=away,
        home_score=home_score,
        away_score=away_score,
        playoffs=moved.playoffs,
        title=moved.title,
        bye=moved.bye,
        top_five=moved.top_five,
        points_spot=moved.points_spot,
        sacko=moved.sacko,
    )


def explain_live(
    season: Season,
    finished: WeekView,
    live: WeekView,
    runs: int = SIMULATIONS,
) -> WeekView:
    """Split the move from the last finished week to Live.

    His game applies only that live matchup. Everyone else's games is the rest of
    the live week. Strength stays the last finished week, so that step is 0.
    """
    week = live.week
    fit = model(season, season.played)
    before = {row.team: row.odds for row in finished.rows}
    now = {row.team: row.odds for row in live.rows}
    scores = {
        team: float(season.live_score.get(team, 0.0))
        for pair in week_pairs(season, week)
        for team in pair
    }
    by_game: dict[tuple[int, int], dict[int, Odds]] = {}
    parts: dict[int, tuple[Part, Part, Part]] = {}
    games = {row.team: row.game for row in live.rows if row.game is not None}
    for home, away in week_pairs(season, week):
        own = simulate(
            season,
            season.played,
            fit,
            runs,
            live=True,
            live_teams=frozenset({home, away}),
        )
        by_game[(home, away)] = own
        for team in (home, away):
            parts[team] = (
                _part(before[team], own[team]),
                _part(own[team], now[team]),
                _zero_part(),
            )
    effects: dict[int, list[Effect]] = {team: [] for team in games}
    for first, second in combinations(by_game, 2):
        both = simulate(
            season,
            season.played,
            fit,
            runs,
            live=True,
            live_teams=frozenset({*first, *second}),
        )
        for mine, other in ((first, second), (second, first)):
            for team in mine:
                effects[team].append(
                    _effect(
                        other[0],
                        other[1],
                        scores[other[0]],
                        scores[other[1]],
                        _part(by_game[mine][team], both[team]),
                    )
                )
    for team in season.teams:
        if team in games:
            continue
        parts[team] = (
            _zero_part(),
            _part(before[team], now[team]),
            _zero_part(),
        )
        effects[team] = [
            _effect(
                home,
                away,
                scores[home],
                scores[away],
                _part(before[team], by_game[(home, away)][team]),
            )
            for home, away in by_game
        ]
    others = {team: tuple(found) for team, found in effects.items()}
    return replace(
        live,
        rows=tuple(
            replace(row, parts=parts.get(row.team), others=others.get(row.team))
            for row in live.rows
        ),
    )


def rest_key(season: Season) -> tuple[tuple[int, int, int], ...]:
    """Rest-of-season projections, rounded the same way the rebuild check rounds them."""
    return tuple(
        (week, team, round(value))
        for week, teams in sorted(season.rest.items())
        for team, value in sorted(teams.items())
    )


def _rest_map(season: Season) -> dict[int, dict[int, int]]:
    return {
        week: {team: round(value) for team, value in teams.items()}
        for week, teams in season.rest.items()
    }


def _round_scores(scores: tuple[dict[int, float], ...]) -> tuple[dict[int, float], ...]:
    return tuple({team: round(float(score), 2) for team, score in row.items()} for row in scores)


@dataclass(frozen=True)
class PowerSnapshot:
    """Published views for one season, plus the inputs that decide whether a week is reused.

    A week view uses the scores through that week. The latest week also uses the picks,
    the rest-of-season projections, and whether the next week has started (``set_weeks``).
    """

    year: int
    played: int
    set_weeks: int
    picked: frozenset[int]
    league_average: float
    rest: dict[int, dict[int, int]]
    scores: tuple[dict[int, float], ...]
    views: dict[int, WeekView]


def capture_snapshot(season: Season, views: dict[int, WeekView]) -> PowerSnapshot:
    """The published weeks through the latest finished week."""
    latest = min(season.played, season.last_week)
    return PowerSnapshot(
        year=season.year,
        played=season.played,
        set_weeks=season.set_weeks,
        picked=frozenset(season.picked),
        league_average=round(float(season.league_average), 4),
        rest=_rest_map(season),
        scores=_round_scores(season.scores),
        views={week: views[week] for week in range(latest + 1) if week in views},
    )


def _scores_agree(saved: dict[int, float], live: dict[int, float]) -> bool:
    if set(saved) != set(live):
        return False
    return all(saved[team] == round(float(live[team]), 2) for team in saved)


def _named(view: WeekView, people: dict[int, str]) -> WeekView:
    """The same odds with this season's names. A rename is not a new simulation."""
    if all(people.get(row.team, row.person) == row.person for row in view.rows):
        return view
    rows = tuple(replace(row, person=people.get(row.team, row.person)) for row in view.rows)
    return replace(view, rows=rows)


def reusable_weeks(snap: PowerSnapshot | None, season: Season) -> dict[int, WeekView]:
    """Saved weeks that still match this season.

    A corrected score drops that week and every week after it. The latest week is
    kept only when the week, the picks, the rest-of-season projections, and
    ``set_weeks`` are the ones it was built with.
    """
    if snap is None or snap.year != season.year:
        return {}
    if snap.league_average != round(float(season.league_average), 4):
        return {}
    matched = 0
    for index, saved_week in enumerate(snap.scores):
        if index >= len(season.scores) or not _scores_agree(saved_week, season.scores[index]):
            break
        matched += 1
    latest = min(season.played, season.last_week)
    latest_same = (
        snap.played == season.played
        and snap.set_weeks == season.set_weeks
        and snap.picked == season.picked
        and snap.rest == _rest_map(season)
    )
    teams = set(season.teams)
    kept: dict[int, WeekView] = {}
    for week, view in snap.views.items():
        if week > matched or week > latest:
            continue
        if {row.team for row in view.rows} != teams:
            continue
        if week > season.regular_weeks:
            playing = {team for pair in week_pairs(season, week) for team in pair}
            if any((row.game is not None) != (row.team in playing) for row in view.rows):
                continue
        # The latest week is simulated with picks, rest-of-season projections, and set weeks.
        # Once a newer week exists, that copy is not the published view for the old week.
        saved_latest = week == snap.played or week == latest
        still_latest = week == latest and week == snap.played and latest_same
        if saved_latest and not still_latest:
            continue
        # Why it moved now splits every column on the table. An older save only has Title and Playoffs.
        if week == latest and any(row.parts for row in view.rows) and not view.wide_parts:
            continue
        kept[week] = mark_closed(season, _named(view, season.people))
    return kept


def snapshot_current(snap: PowerSnapshot | None, season: Season) -> bool:
    """True when every published week, including the latest, can be reused."""
    if snap is None:
        return False
    latest = min(season.played, season.last_week)
    kept = reusable_weeks(snap, season)
    return all(week in kept for week in range(latest + 1))


def _row_from_json(item: dict[str, Any]) -> Row:
    game_raw = item.get("game")
    game = None
    if isinstance(game_raw, dict):
        cut = game_raw.get("cut")
        game = Game(
            opponent=int(game_raw["opponent"]),
            score=float(game_raw["score"]),
            opponent_score=float(game_raw["opponent_score"]),
            cut=None if cut is None else float(cut),
            expected=float(game_raw["expected"]),
            live=bool(game_raw.get("live", False)),
        )
    parts_raw = item.get("parts")
    parts: tuple[Part, Part, Part] | None = None
    if isinstance(parts_raw, list):
        if len(parts_raw) != 3:
            raise ValueError("parts")
        loaded = [_part_from_json(list(part)) for part in parts_raw]
        parts = (loaded[0][0], loaded[1][0], loaded[2][0])
    others_raw = item.get("others")
    others = None
    if isinstance(others_raw, list):
        others = tuple(
            Effect(
                home=int(effect["teams"][0]),
                away=int(effect["teams"][1]),
                home_score=float(effect["scores"][0]),
                away_score=float(effect["scores"][1]),
                playoffs=float(effect["playoffs"]),
                title=float(effect["title"]),
                bye=float(effect.get("bye", 0)),
                top_five=float(effect.get("top_five", 0)),
                points_spot=float(effect.get("points_spot", 0)),
                sacko=float(effect.get("sacko", 0)),
            )
            for effect in others_raw
        )
    playoffs_settled = item.get("playoffs_settled")
    bye_settled = item.get("bye_settled")
    previous = item.get("previous_strength")
    return Row(
        team=int(item["team"]),
        person=str(item["person"]),
        rank=int(item["rank"]),
        move=int(item["move"]),
        odds=Odds(
            playoffs=float(item["playoffs"]) / 100,
            bye=float(item["bye"]) / 100,
            title=float(item["title"]) / 100,
            top_five=float(item.get("top_five", 0)) / 100,
            points_spot=float(item.get("points_spot", 0)) / 100,
            sacko=float(item.get("sacko", 0)) / 100,
        ),
        record=Record(
            wins=int(item["wins"]),
            losses=int(item["losses"]),
            ties=int(item["ties"]),
            points_for=float(item["points_for"]),
        ),
        strength=float(item["strength"]),
        previous_strength=None if previous is None else float(previous),
        game=game,
        parts=parts,
        others=others,
        playoffs_settled=playoffs_settled if isinstance(playoffs_settled, str) else None,
        bye_settled=bye_settled if isinstance(bye_settled, str) else None,
        playoffs_full=bool(item.get("playoffs_full", False)),
        title_closed=bool(item.get("title_closed", False)),
        sacko_closed=bool(item.get("sacko_closed", False)),
    )


def views_from_json(rows: list[dict[str, Any]]) -> dict[int, WeekView]:
    """The inverse of ``to_json`` for a published week. Odds come back at the published tenth."""
    views: dict[int, WeekView] = {}
    for item in rows:
        if not isinstance(item, dict):
            raise ValueError("week")
        week = int(item["week"])
        raw_rows = item.get("rows")
        if not isinstance(raw_rows, list):
            raise ValueError("rows")
        loaded_rows = []
        wide_parts = True
        for row in raw_rows:
            if not isinstance(row, dict):
                continue
            loaded_rows.append(_row_from_json(row))
            parts_raw = row.get("parts")
            if isinstance(parts_raw, list) and parts_raw and len(parts_raw[0]) < 6:
                wide_parts = False
        views[week] = WeekView(
            week=week,
            spread=float(item["spread"]),
            rows=tuple(loaded_rows),
            wide_parts=wide_parts,
        )
    return views


def dump_power(snap: PowerSnapshot) -> str:
    """One season of published weeks. A finished week is safe to keep."""
    payload = {
        "year": snap.year,
        "played": snap.played,
        "set_weeks": snap.set_weeks,
        "picked": sorted(snap.picked),
        "league_average": snap.league_average,
        "rest": {
            str(week): {str(team): value for team, value in sorted(teams.items())}
            for week, teams in sorted(snap.rest.items())
        },
        "scores": [
            {str(team): score for team, score in sorted(week.items())} for week in snap.scores
        ],
        "views": to_json(snap.views),
    }
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def _int_map(raw: Any) -> dict[int, dict[int, int]]:
    if not isinstance(raw, dict):
        raise ValueError("rest")
    parsed: dict[int, dict[int, int]] = {}
    for week, teams in raw.items():
        if not isinstance(teams, dict):
            raise ValueError("rest")
        parsed[int(week)] = {int(team): int(value) for team, value in teams.items()}
    return parsed


def load_power(text: str) -> PowerSnapshot:
    """The file written by ``dump_power``. Raises ``ValueError`` when it is not that file."""
    raw = json.loads(text)
    if not isinstance(raw, dict):
        raise ValueError("power snapshot")
    scores_raw = raw.get("scores")
    views_raw = raw.get("views")
    picked_raw = raw.get("picked")
    if not isinstance(scores_raw, list) or not isinstance(views_raw, list):
        raise ValueError("power snapshot")
    if not isinstance(picked_raw, list):
        raise ValueError("picked")
    scores = tuple(
        {int(team): round(float(score), 2) for team, score in week.items()}
        for week in scores_raw
        if isinstance(week, dict)
    )
    if len(scores) != len(scores_raw):
        raise ValueError("scores")
    return PowerSnapshot(
        year=int(raw["year"]),
        played=int(raw["played"]),
        set_weeks=int(raw["set_weeks"]),
        picked=frozenset(int(week) for week in picked_raw),
        league_average=round(float(raw["league_average"]), 4),
        rest=_int_map(raw.get("rest", {})),
        scores=scores,
        views=views_from_json([item for item in views_raw if isinstance(item, dict)]),
    )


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
                "title_closed": row.title_closed,
                "sacko_closed": row.sacko_closed,
            }
            if row.game:
                item["game"] = {
                    "opponent": row.game.opponent,
                    "score": row.game.score,
                    "opponent_score": row.game.opponent_score,
                    "cut": row.game.cut,
                    "expected": row.game.expected,
                    "live": row.game.live,
                }
            if row.parts:
                item["parts"] = [_part_json(part) for part in row.parts]
            if row.others:
                item["others"] = [
                    {
                        "teams": [effect.home, effect.away],
                        "scores": [effect.home_score, effect.away_score],
                        "playoffs": effect.playoffs,
                        "title": effect.title,
                        "bye": effect.bye,
                        "top_five": effect.top_five,
                        "points_spot": effect.points_spot,
                        "sacko": effect.sacko,
                    }
                    for effect in row.others
                ]
            rows.append(item)
        out.append({"week": view.week, "spread": view.spread, "rows": rows})
    return out
