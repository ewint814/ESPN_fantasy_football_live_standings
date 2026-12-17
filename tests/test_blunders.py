"""Bench blunder stats on the season recap."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from league_blunders import blunder_history, blunder_stats
from league_moves import LineupWeek, SeasonMoves, TeamMoves
from league_recap import Recap, RecapBlunder, RecapCard, RecapGame, RecapMove, RecapScore

PEOPLE = ("Ann", "Ben", "Cal", "Dee")


def _move(bench: str, pos: str, bench_points: float, starter: str, starter_points: float) -> RecapMove:
    return RecapMove(bench, pos, bench_points, starter, pos, starter_points)


def _week(
    week: int,
    scores: dict[str, float],
    games: list[tuple[str, str]],
    blunders: list[RecapBlunder],
) -> Recap:
    return Recap(
        week,
        "",
        (RecapCard("Top score", "x", ""),),
        tuple(blunders),
        tuple(RecapScore(person, score) for person, score in scores.items()),
        tuple(RecapGame(win, lose, scores[win], scores[lose]) for win, lose in games),
    )


def _season() -> list[Recap]:
    one = _week(
        1,
        {"Ann": 100.0, "Ben": 90.0, "Cal": 80.0, "Dee": 70.0},
        [("Ann", "Ben"), ("Cal", "Dee")],
        [
            RecapBlunder("Ben", 15.0, (_move("Rb Two", "RB", 20.0, "Rb One", 5.0),)),
            RecapBlunder("Dee", 4.0, (_move("Wr Two", "WR", 9.0, "Wr One", 5.0),)),
        ],
    )
    two = _week(
        2,
        {"Ann": 60.0, "Ben": 110.0, "Cal": 95.0, "Dee": 100.0},
        [("Ben", "Ann"), ("Dee", "Cal")],
        [
            RecapBlunder(
                "Ann",
                30.0,
                (
                    _move("Rb Two", "RB", 25.0, "Rb Three", 5.0),
                    _move("Te Two", "TE", 12.0, "Te One", 2.0),
                ),
            ),
        ],
    )
    playoff = _week(
        3,
        {"Ann": 50.0, "Ben": 150.0, "Cal": 0.0, "Dee": 0.0},
        [("Ben", "Ann")],
        [RecapBlunder("Ann", 99.0, (_move("Qb Two", "QB", 100.0, "Qb One", 1.0),))],
    )
    saved_before_rows = Recap(4, "", ())
    return [two, playoff, one, saved_before_rows]


def test_each_manager_line_counts_what_the_bench_cost() -> None:
    stats = blunder_stats(_season(), True, 2)
    ann = stats.row("Ann")
    ben = stats.row("Ben")
    dee = stats.row("Dee")
    assert ann is not None and ben is not None and dee is not None
    assert ben.lost == 1 and ben.record == "1-1" and ben.best_record == "2-0"
    assert ann.lost == 0 and ann.record == "1-1" and ann.best_record == "1-1"
    assert dee.lost == 0 and dee.best_record == "1-1"
    assert ann.lineup_pct == round(100 * 160 / 190, 1)
    assert ann.perfect == 1 and ben.perfect == 1 and stats.row("Cal").perfect == 2
    assert ann.position == "RB" and ann.position_points == 20.0
    assert [row.person for row in stats.rows][:2] == ["Ann", "Ben"]


def test_the_top_half_line_is_the_last_winning_score_of_the_rest() -> None:
    stats = blunder_stats(_season(), True, 2)
    # Four teams, so the top two win: the line is the second-best of the other three.
    # Week 1: Dee's 70 + 4 stays under 90. Week 2: Ann's 60 + 30 stays under 100.
    assert dict(stats.top_half) == {"Ann": 0, "Ben": 0, "Cal": 0, "Dee": 0}
    closer = _week(
        1,
        {"Ann": 100.0, "Ben": 90.0, "Cal": 80.0, "Dee": 70.0},
        [("Ann", "Ben"), ("Cal", "Dee")],
        [RecapBlunder("Dee", 25.0, (_move("Wr Two", "WR", 30.0, "Wr One", 5.0),))],
    )
    assert dict(blunder_stats([closer], True, 2).top_half)["Dee"] == 1
    assert dict(blunder_stats([closer], False, 2).top_half)["Dee"] == 0


def test_the_season_cards_name_the_worst_week_swap_and_players() -> None:
    stats = blunder_stats(_season(), True, 2)
    assert stats.worst is not None and (stats.worst.person, stats.worst.week) == ("Ann", 2)
    assert stats.worst.left == 30.0 and len(stats.worst.moves) == 2
    assert stats.swap is not None and stats.swap.person == "Ann" and stats.swap.left == 20.0
    assert (stats.heroes[0].player, stats.heroes[0].person, stats.heroes[0].points) == ("Rb Two", "Ann", 20.0)
    assert (stats.heroes[1].player, stats.heroes[1].person) == ("Rb Two", "Ben")
    assert stats.sat[0].player == "Rb Three"
    assert [(item.position, item.points) for item in stats.positions] == [
        ("RB", 35.0), ("TE", 10.0), ("WR", 4.0),
    ]


def test_playoff_weeks_and_weeks_saved_without_scores_stay_out() -> None:
    stats = blunder_stats(_season(), True, 2)
    assert all(item.left < 99 for item in [stats.worst] if item is not None)
    assert sum(row.wins + row.losses for row in stats.rows) == 8
    assert blunder_stats([Recap(1, "", ())], True, 14).rows == ()


def _moves(year: int, rows: list[tuple[int, int, float, float]], regular: int = 2) -> SeasonMoves:
    teams = tuple(TeamMoves(index + 1, person, 0, 0, 0, 0, 0) for index, person in enumerate(PEOPLE))
    return SeasonMoves(
        year,
        regular,
        teams,
        lineups=tuple(LineupWeek(week, team, actual, best, ()) for week, team, actual, best in rows),
    )


def test_history_reads_every_saved_lineup_from_2018() -> None:
    moves = {
        2018: _moves(2018, [(1, 1, 100, 160), (2, 1, 100, 100), (1, 2, 90, 90), (2, 2, 80, 85), (3, 1, 0, 500)]),
        2019: _moves(2019, [(1, 1, 100, 110), (2, 1, 100, 130), (1, 2, 90, 90), (2, 2, 80, 80)]),
        2026: _moves(2026, [(1, 3, 100, 175), (2, 3, 100, 300)]),
    }
    history = blunder_history(moves, 2019, [1, 2])
    assert history is not None
    assert history.worst_week is not None
    assert (history.worst_week.person, history.worst_week.year, history.worst_week.left) == ("Ann", 2018, 60.0)
    assert [(item.person, item.year, item.points) for item in history.most] == [
        ("Ann", 2018, 60.0), ("Ann", 2019, 40.0), ("Ben", 2018, 5.0),
    ]
    assert history.this_season is not None and history.this_season.year == 2019 and history.this_place == 2
    assert history.fewest_per_week is not None and history.fewest_per_week.person == "Ben"
    assert history.fewest_per_week.year == 2019 and history.fewest_per_week.per_week == 0.0
    assert history.perfect[0] == ("Ben", 3)
    live = blunder_history(moves, 2026, [1])
    assert live is not None and live.this_season is not None and live.this_season.points == 75.0
    assert blunder_history({}, 2026, [1]) is None


def main() -> None:
    test_each_manager_line_counts_what_the_bench_cost()
    test_the_top_half_line_is_the_last_winning_score_of_the_rest()
    test_the_season_cards_name_the_worst_week_swap_and_players()
    test_playoff_weeks_and_weeks_saved_without_scores_stay_out()
    test_history_reads_every_saved_lineup_from_2018()
    print("blunders ok")


if __name__ == "__main__":
    main()
