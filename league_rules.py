"""League rules by season, confirmed by the commissioner. Change rules here, not in callers.

- 2011: 8 teams. 2012-2020: 10 teams. From 2021: 12 teams.
- 2011-2020: 4 playoff teams, no byes. From 2021: 6 playoff teams, seeds 1-2 get byes.
  The losers' bracket also sits two teams in the second playoff week.
- 2011's playoff rounds are two weeks added together.
- From 2023, every regular-season week has a second game, the top-half game: the top
  half of that week's scores get a win, the rest a loss. Points are not added again.
- From 2023, the winners' bracket reseeds after the first playoff week.
- From 2021, the two teams that lose in the first playoff round play a two-week
  matchup over the last two weeks. The higher total is 5th, the lower is 6th.
- From 2025, the points spot: seeds 1-5 go by record (points for breaks ties) and the
  6 seed is the most points among everyone else.
- From 2025, weeks 12-14 are pick-your-opponent weeks (pick orders in pick_odds.py).
- The league's last week is NFL week 16 through 2020 and week 17 from 2021, when the
  NFL went to 18 weeks.
"""

from __future__ import annotations

from dataclasses import dataclass

FIRST_SEASON = 2011
TEN_TEAMS_FIRST_YEAR = 2012
TWELVE_TEAMS_FIRST_YEAR = 2021
SIX_TEAM_PLAYOFF_FIRST_YEAR = 2021
TOP_HALF_FIRST_YEAR = 2023
RESEED_FIRST_YEAR = 2023
POINTS_SEED_FIRST_YEAR = 2025
PICK_WEEKS_FIRST_YEAR = 2025
NFL_18_WEEKS_FIRST_YEAR = 2021
TWO_WEEK_PLAYOFF_YEARS = (2011,)
FIFTH_PLACE_TWO_WEEK_FIRST_YEAR = 2021
FIFTH_PLACE_WEEK_PREFIX = "5th place week "


@dataclass(frozen=True)
class Rules:
    """One season's rules."""

    year: int
    teams: int
    playoff_teams: int
    byes: int
    two_week_rounds: bool
    top_half_game: bool
    reseeds: bool
    points_seed: bool
    pick_weeks: bool
    last_nfl_week: int
    fifth_place_two_week: bool


def rules_for(year: int) -> Rules:
    """The rules a season was played under."""
    if year >= TWELVE_TEAMS_FIRST_YEAR:
        teams = 12
    elif year >= TEN_TEAMS_FIRST_YEAR:
        teams = 10
    else:
        teams = 8
    six = year >= SIX_TEAM_PLAYOFF_FIRST_YEAR
    return Rules(
        year=year,
        teams=teams,
        playoff_teams=6 if six else 4,
        byes=2 if six else 0,
        two_week_rounds=year in TWO_WEEK_PLAYOFF_YEARS,
        top_half_game=year >= TOP_HALF_FIRST_YEAR,
        reseeds=year >= RESEED_FIRST_YEAR,
        points_seed=year >= POINTS_SEED_FIRST_YEAR,
        pick_weeks=year >= PICK_WEEKS_FIRST_YEAR,
        last_nfl_week=17 if year >= NFL_18_WEEKS_FIRST_YEAR else 16,
        fifth_place_two_week=year >= FIFTH_PLACE_TWO_WEEK_FIRST_YEAR,
    )


def fifth_place_week(label: str) -> bool:
    """One week of the two-week 5th-place game. The total is the game that counts."""
    return label.startswith(FIFTH_PLACE_WEEK_PREFIX)


def regular_weeks_for(year: int) -> int:
    """Regular-season weeks. The playoffs run from the next week through the last NFL week."""
    rules = rules_for(year)
    span = 3 if rules.teams >= 12 else 4
    return rules.last_nfl_week - span


def playoff_game_week(year: int, label: str) -> int:
    """NFL week for a one-week playoff game, when the label or the round says it."""
    if fifth_place_week(label):
        tail = label.split()[-1]
        return int(tail) if tail.isdigit() else 0
    regular = regular_weeks_for(year)
    if year >= TWELVE_TEAMS_FIRST_YEAR:
        if label == "Round 1":
            return regular + 1
        if label in ("Semifinal", "Round 2"):
            return regular + 2
        if label in ("Final", "3rd place", "Losers' final", "9th place", "Sacko"):
            return regular + 3
    elif year >= TEN_TEAMS_FIRST_YEAR:
        if label == "Round 1":
            return regular + 1
        if label == "Round 2":
            return regular + 2
    parts = label.split()
    if len(parts) >= 2 and parts[0] == "Week" and parts[-1].isdigit():
        return int(parts[-1])
    return 0


def playoff_round_name(year: int, week: int) -> str:
    """What to call a playoff week. Empty during the regular season."""
    regular = regular_weeks_for(year)
    rules = rules_for(year)
    if week <= regular or week > rules.last_nfl_week:
        return ""
    step = week - regular
    if year >= TWELVE_TEAMS_FIRST_YEAR:
        names = {
            1: "first round of the playoffs",
            2: "semifinals of the playoffs",
            3: "final week of the playoffs",
        }
    elif year >= TEN_TEAMS_FIRST_YEAR:
        names = {
            1: "first round of the playoffs",
            2: "second round of the playoffs",
            3: "first week of the two-week finals",
            4: "last week of the playoffs",
        }
    else:
        names = {
            1: "first week of the playoffs",
            2: "second week of the playoffs",
            3: "third week of the playoffs",
            4: "last week of the playoffs",
        }
    return names.get(step, "playoffs")
