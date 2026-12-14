"""Exact clinch and elimination checks over every possible finish to the regular season.

Each check is a small integer program (PuLP with its bundled CBC solver): every remaining
head-to-head result, every top-half result, any matchups in pick weeks that haven't
started, and any team score from SCORE_MIN to SCORE_MAX each week. A team has clinched
when no finish leaves it out, and is eliminated when no finish gets it in.

A check that runs out of time answers None, and the team is not called settled.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

import pulp

SCORE_MIN = 0.0
SCORE_MAX = 1000.0
# Biggest high-minus-low score in one week since 2011 is 161.4 (2019 week 9).
# A miss that needs a bigger swing than this is shown as 100% on the page.
# IN and OUT still use SCORE_MIN to SCORE_MAX.
REALISTIC_SWING = 165.0
# Scores and point totals have two decimals, so 0.01 is the smallest real gap.
GAP = 0.01
SOLVE_SECONDS = 60


@dataclass(frozen=True)
class Race:
    """Where the regular season stands, and what's left of it."""

    teams: tuple[int, ...]
    wins: dict[int, float]
    points: dict[int, float]
    # Each remaining week's matchups, or None when any matchups are possible.
    weeks: tuple[tuple[tuple[int, int], ...] | None, ...]
    top_half: bool


class _Finish:
    """One open finish: wins and points for every team, as solver expressions."""

    def __init__(self, race: Race, name: str, seconds: int, swing: float | None = None) -> None:
        self.race = race
        self.seconds = seconds
        self.problem = pulp.LpProblem(name, pulp.LpMinimize)
        self.problem += 0
        self.count = 0
        teams = race.teams
        left = len(race.weeks)
        spread = max(race.points.values()) - min(race.points.values())
        self.big_points = spread + left * (SCORE_MAX - SCORE_MIN) + 10
        self.big_wins = max(race.wins.values()) - min(race.wins.values()) + 2 * left + 2
        big_score = SCORE_MAX - SCORE_MIN + 10
        wins: dict[int, pulp.LpAffineExpression] = {
            team: pulp.LpAffineExpression(constant=race.wins[team]) for team in teams
        }
        points: dict[int, pulp.LpAffineExpression] = {
            team: pulp.LpAffineExpression(constant=race.points[team]) for team in teams
        }
        for week, pairs in enumerate(race.weeks):
            score = {
                team: pulp.LpVariable(f"s_{week}_{team}", SCORE_MIN, SCORE_MAX) for team in teams
            }
            if swing is not None:
                for first, second in itertools.permutations(teams, 2):
                    self.problem += score[first] - score[second] <= swing
            for team in teams:
                points[team] += score[team]
            if race.top_half:
                top = {team: self._binary() for team in teams}
                self.problem += pulp.lpSum(top.values()) == len(teams) // 2
                for first, second in itertools.permutations(teams, 2):
                    self.problem += score[first] - score[second] >= GAP - big_score * (
                        1 - top[first] + top[second]
                    )
                for team in teams:
                    wins[team] += top[team]
            if pairs is None:
                beat = {
                    (first, second): self._binary()
                    for first, second in itertools.permutations(teams, 2)
                }
                for team in teams:
                    self.problem += (
                        pulp.lpSum(
                            beat[team, other] + beat[other, team]
                            for other in teams
                            if other != team
                        )
                        == 1
                    )
                    wins[team] += pulp.lpSum(beat[team, other] for other in teams if other != team)
            else:
                beat = {}
                for home, away in pairs:
                    home_wins = self._binary()
                    beat[home, away] = home_wins
                    beat[away, home] = 1 - home_wins
                    wins[home] += home_wins
                    wins[away] += 1 - home_wins
            for (first, second), won in beat.items():
                self.problem += score[first] - score[second] >= GAP - big_score * (1 - won)
        self.wins = wins
        self.points = points

    def _binary(self) -> pulp.LpVariable:
        self.count += 1
        return pulp.LpVariable(f"b_{self.count}", cat="Binary")

    def above(self, first: int, second: int, when: pulp.LpAffineExpression | int) -> None:
        """If ``when`` is 1, ``first`` finishes above ``second``: more wins, or as many and
        more points."""
        more, level = self._binary(), self._binary()
        self.problem += more + level == when
        gap = self.wins[first] - self.wins[second]
        self.problem += gap >= 0.5 - self.big_wins * (1 - more)
        self.problem += gap >= -self.big_wins * (1 - level)
        self.problem += gap <= self.big_wins * (1 - level)
        self.problem += self.points[first] - self.points[second] >= GAP - self.big_points * (
            1 - level
        )

    def more_points(self, first: int, second: int, when: pulp.LpAffineExpression | int) -> None:
        """If ``when`` is 1, ``first`` has more points than ``second``."""
        self.problem += self.points[first] - self.points[second] >= GAP - self.big_points * (
            1 - when
        )

    def possible(self) -> bool | None:
        self.problem.solve(pulp.PULP_CBC_CMD(msg=False, timeLimit=self.seconds))
        status = pulp.LpStatus[self.problem.status]
        if status == "Optimal":
            return True
        if status == "Infeasible":
            return False
        return None


def _any(answers: list[bool | None]) -> bool | None:
    if True in answers:
        return True
    if None in answers:
        return None
    return False


def can_miss(
    race: Race,
    team: int,
    record_spots: int,
    points_spot: bool,
    seconds: int = SOLVE_SECONDS,
    spread: float | None = None,
) -> bool | None:
    """Some finish leaves ``team`` out of the top ``record_spots`` by record, and out of the
    points spot when there is one."""
    others = [other for other in race.teams if other != team]
    if not points_spot:
        finish = _Finish(race, "miss", seconds, spread)
        ahead = {other: finish._binary() for other in others}
        finish.problem += pulp.lpSum(ahead.values()) == record_spots
        for other, flag in ahead.items():
            finish.above(other, team, flag)
        return finish.possible()
    answers: list[bool | None] = []
    for rival in sorted(others, key=lambda other: -race.points[other]):
        # The rival is outside the top spots too and has more points than ``team``.
        finish = _Finish(race, "miss", seconds, spread)
        ahead = {other: finish._binary() for other in others if other != rival}
        finish.problem += pulp.lpSum(ahead.values()) == record_spots
        for other, flag in ahead.items():
            finish.above(other, team, flag)
            finish.above(other, rival, flag)
        finish.more_points(rival, team, 1)
        answer = finish.possible()
        answers.append(answer)
        if answer:
            return True
    return _any(answers)


def can_make(
    race: Race, team: int, record_spots: int, points_spot: bool, seconds: int = SOLVE_SECONDS
) -> bool | None:
    """Some finish puts ``team`` in the top ``record_spots`` by record, or in the points spot
    when there is one."""
    others = [other for other in race.teams if other != team]
    left = len(race.weeks)
    best_other = max(race.points[other] + left * SCORE_MIN for other in others)
    if points_spot and race.points[team] + left * SCORE_MAX > best_other + left * GAP:
        # Top scores every week while everyone else bottoms out: the most points in the league
        # is either a top spot by record or the points spot.
        return True
    finish = _Finish(race, "make", seconds)
    behind = {other: finish._binary() for other in others}
    finish.problem += pulp.lpSum(behind.values()) >= len(others) - (record_spots - 1)
    for other, flag in behind.items():
        finish.above(team, other, flag)
    by_record = finish.possible()
    if by_record or not points_spot:
        return by_record
    # The points spot: some top group ranks above everyone else, and every team outside
    # it has fewer points than ``team``.
    finish = _Finish(race, "make_points", seconds)
    top = {other: finish._binary() for other in others}
    finish.problem += pulp.lpSum(top.values()) == record_spots
    for other, flag in top.items():
        finish.more_points(team, other, 1 - flag)
        for below in race.teams:
            if below == other:
                continue
            outranks = finish._binary()
            finish.problem += outranks >= flag - (top[below] if below in top else 0)
            finish.above(other, below, outranks)
    return _any([by_record, finish.possible()])
