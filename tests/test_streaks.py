"""Streaks: runs carry over seasons, ties end them, and live runs are marked."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from league_stats import GameRecord, SeasonRecord, TeamRecord, WeekScores
from league_streaks import StreakList, streaks_board


def season(
    year: int,
    results: list[tuple[float, float]],
    playoff: tuple[float, float] | None = None,
    a_seed: int | None = 1,
) -> SeasonRecord:
    """Ann (team 1) plays Bob (team 2) every week; Cy and Di (3, 4) score 50 each."""
    teams = (
        TeamRecord(1, "Ann's Team", "Ann", 0, 0, 0, 0.0, a_seed),
        TeamRecord(2, "Bob's Team", "Bob", 0, 0, 0, 0.0, None),
        TeamRecord(3, "Cy's Team", "Cy", 0, 0, 0, 0.0, 2),
        TeamRecord(4, "Di's Team", "Di", 0, 0, 0, 0.0, None),
    )
    games = [
        GameRecord("regular", f"Week {week}", 1, 2, ann, bob)
        for week, (ann, bob) in enumerate(results, start=1)
    ]
    if playoff:
        games.append(GameRecord("winners", "Final", 1, 3, *playoff))
    weeks = tuple(
        WeekScores(week, ((1, ann), (2, bob), (3, 50.0), (4, 50.0)))
        for week, (ann, bob) in enumerate(results, start=1)
    )
    return SeasonRecord(year, teams, tuple(games), weeks)


def card(lists: tuple[StreakList, ...], label: str) -> StreakList:
    return next(item for item in lists if item.label == label)


def test_wins_carry_across_seasons_and_ties_end_them() -> None:
    records = {
        2011: season(2011, [(90, 80), (90, 80)]),
        2012: season(2012, [(90, 80), (70, 70), (90, 80)]),
    }
    wins = card(streaks_board(records)["all"]["regular"], "Longest head-to-head winning streak")
    top = wins.rows[0]
    assert (top.person, top.length) == ("Ann", 3)
    assert top.span == "2011 Wk 1 – 2012 Wk 1"
    losses = card(streaks_board(records)["all"]["regular"], "Longest losing streak")
    assert (losses.rows[0].person, losses.rows[0].length) == ("Bob", 3)


def test_scopes_split_regular_and_postseason() -> None:
    records = {2011: season(2011, [(90, 80)], playoff=(100, 60))}
    board = streaks_board(records)["all"]
    regular = card(board["regular"], "Longest head-to-head winning streak")
    post = card(board["post"], "Longest head-to-head winning streak")
    every = card(board["all"], "Longest head-to-head winning streak")
    assert regular.rows[0].length == 1
    assert post.rows[0].span == "2011 Final"
    assert every.rows[0].length == 2
    assert all(item.label != "Top-half weeks in a row" for item in board["post"])


def test_postseason_keeps_play_order() -> None:
    record = season(2021, [(90, 80)])
    games = record.games + (
        GameRecord("winners", "Round 1", 1, 3, 100, 60),
        GameRecord("winners", "Semifinal", 1, 4, 100, 60),
        GameRecord("winners", "Final", 1, 3, 100, 60),
    )
    records = {2021: SeasonRecord(2021, record.teams, games, record.weeks)}
    post = card(streaks_board(records)["all"]["post"], "Longest head-to-head winning streak")
    assert post.rows[0].span == "2021 Round 1 – 2021 Final"


def test_top_half_weeks() -> None:
    records = {2011: season(2011, [(90, 40), (90, 40), (40, 90)])}
    half = card(streaks_board(records)["all"]["regular"], "Top-half weeks in a row")
    assert half.rows[0].person in {"Cy", "Di"}
    assert half.rows[0].length == 3
    ann = next(row for row in half.rows if row.person == "Ann")
    assert ann.length == 2


def test_week_and_season_streaks() -> None:
    first = season(2011, [(120, 40), (101, 40), (99, 40)])
    winning = tuple(
        TeamRecord(t.team_id, t.name, t.person, 2 if t.person == "Ann" else 0, 1, 0, 0.0, t.seed)
        for t in first.teams
    )
    records = {
        2011: SeasonRecord(2011, winning, first.games, first.weeks),
        2012: season(2012, [(130, 40)]),
    }
    board = streaks_board(records)["all"]
    assert all(item.label != "Winning seasons in a row" for item in board["post"])
    lists = board["regular"]
    hundred = card(lists, "100+ point weeks in a row").rows[0]
    assert (hundred.person, hundred.length, hundred.span) == ("Ann", 2, "2011 Wk 1 – 2011 Wk 2")
    high = card(lists, "Weekly high scores in a row").rows[0]
    assert (high.person, high.length, high.span) == ("Ann", 4, "2011 Wk 1 – 2012 Wk 1")
    no_low = {row.person: row.length for row in card(lists, "Weeks in a row without the low score").rows}
    assert no_low["Ann"] == 4 and no_low["Cy"] == 4 and "Bob" not in no_low
    seasons = card(lists, "Winning seasons in a row").rows
    assert [(row.person, row.length) for row in seasons] == [("Ann", 1)]


def test_playoff_runs_and_live_marks() -> None:
    records = {
        2011: season(2011, [(90, 80)], a_seed=None),
        2012: season(2012, [(90, 80)]),
        2013: season(2013, [(90, 80)]),
    }
    board = streaks_board(records, frozenset({"Ann", "Bob"}))["all"]["regular"]
    trips = card(board, "Most playoff trips in a row")
    ann = next(row for row in trips.rows if row.person == "Ann")
    assert (ann.length, ann.span, ann.live) == (2, "2012 – 2013", True)
    cy = next(row for row in trips.rows if row.person == "Cy")
    assert cy.length == 3 and not cy.live
    drought = card(board, "Longest playoff drought")
    assert (drought.rows[0].person, drought.rows[0].length, drought.rows[0].live) == (
        "Bob",
        3,
        True,
    )


def test_sizes_only_mark_live_with_the_newest_season() -> None:
    twelve = season(2021, [(90, 80)])
    twelve = SeasonRecord(
        2021,
        twelve.teams
        + tuple(TeamRecord(i, f"T{i}", f"P{i}", 0, 0, 0, 0.0, None) for i in range(5, 13)),
        twelve.games,
        twelve.weeks,
    )
    records = {2011: season(2011, [(90, 80)]), 2021: twelve}
    board = streaks_board(records, frozenset({"Bob"}))
    ten = card(board["10"]["regular"], "Longest playoff drought")
    assert not any(row.live for row in ten.rows)
    all_years = card(board["all"]["regular"], "Longest playoff drought")
    bob = next(row for row in all_years.rows if row.person == "Bob")
    assert bob.length == 2 and bob.live


def main() -> None:
    test_wins_carry_across_seasons_and_ties_end_them()
    test_scopes_split_regular_and_postseason()
    test_postseason_keeps_play_order()
    test_top_half_weeks()
    test_week_and_season_streaks()
    test_playoff_runs_and_live_marks()
    test_sizes_only_mark_live_with_the_newest_season()
    print("streaks ok")


if __name__ == "__main__":
    main()
