"""League rules by season."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from league_rules import playoff_game_week, playoff_round_name, regular_weeks_for, rules_for  # noqa: E402


def test_rule_timeline() -> None:
    first = rules_for(2011)
    assert (first.teams, first.playoff_teams, first.byes, first.two_week_rounds) == (8, 4, 0, True)
    ten = rules_for(2020)
    assert (ten.teams, ten.playoff_teams, ten.last_nfl_week, ten.two_week_rounds) == (
        10,
        4,
        16,
        False,
    )
    twelve = rules_for(2021)
    assert (twelve.teams, twelve.playoff_teams, twelve.byes, twelve.last_nfl_week) == (12, 6, 2, 17)
    assert not rules_for(2020).fifth_place_two_week and twelve.fifth_place_two_week
    assert not rules_for(2022).top_half_game and not rules_for(2022).reseeds
    assert rules_for(2023).top_half_game and rules_for(2023).reseeds
    assert not rules_for(2024).points_seed and rules_for(2025).points_seed
    assert not rules_for(2024).pick_weeks and rules_for(2025).pick_weeks
    assert regular_weeks_for(2020) == 12 and regular_weeks_for(2026) == 14
    assert playoff_round_name(2026, 15) == "first round of the playoffs"
    assert playoff_round_name(2026, 14) == ""
    assert playoff_game_week(2026, "Round 2") == 16
    assert playoff_game_week(2026, "Week 16") == 16
    assert playoff_game_week(2026, "5th place week 16") == 16


if __name__ == "__main__":
    test_rule_timeline()
    print("rules ok")
