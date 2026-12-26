"""Season recap records: broken, tied, close, and still open."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from espn_history import load_snapshot
from league_marks import Mark, Marks, people_groups, season_marks, week_groups
from league_players import load_players_snapshot
from league_stats import GameRecord, SeasonRecord, TeamRecord, WeekScores


def _team(
    team_id: int, person: str, wins: int, losses: int, points: float, seed: int | None = None
) -> TeamRecord:
    return TeamRecord(team_id, person, person, wins, losses, 0, points, seed)


def _season(
    year: int,
    teams: tuple[TeamRecord, ...],
    games: tuple[GameRecord, ...] = (),
    weeks: tuple[WeekScores, ...] = (),
) -> SeasonRecord:
    return SeasonRecord(year, teams, games, weeks)


def _by_name(marks: Marks) -> dict[str, Mark]:
    return {mark.name: mark for mark in marks.marks}


def test_a_bigger_win_breaks_the_twelve_team_mark_and_keeps_2011() -> None:
    old = _season(
        2015,
        (_team(1, "Eli", 1, 0, 200), _team(2, "Noam", 0, 1, 80)),
        (GameRecord("regular", "Week 1", 1, 2, 210, 80),),
        (WeekScores(1, ((1, 210.0), (2, 80.0))),),
    )
    twelve = _season(
        2023,
        (_team(1, "Elisha", 1, 0, 150), _team(2, "Henry", 0, 1, 90)),
        (GameRecord("regular", "Week 2", 1, 2, 150, 40),),
        (WeekScores(2, ((1, 150.0), (2, 40.0))),),
    )
    now = _season(
        2026,
        (_team(1, "Noach", 1, 0, 197), _team(2, "Bergel", 0, 1, 77)),
        (GameRecord("regular", "Week 5", 1, 2, 197.3, 77.1),),
        (WeekScores(5, ((1, 197.3), (2, 77.1))),),
    )
    board = season_marks({2015: old, 2023: twelve, 2026: now}, 2026, 14)
    mark = _by_name(board)["Biggest win"]
    assert mark.group == "broken" and mark.status == "Record broken"
    assert "120.2" in mark.line and "Noach over Bergel" in mark.line
    assert mark.person == "Noach" and mark.week == 5
    assert "Biggest win" in {item.name for item in board.by_person[0].marks}
    assert any(group.label == "Week 5" and "Biggest win" in {item.name for item in group.marks} for group in board.by_week)
    assert "12 teams" in mark.since and "2023" in mark.since
    assert "2011" in mark.back and "passed that too" not in mark.back
    assert mark.detail == (
        ("12 teams", "110.0 · Elisha over Henry · 2023 Wk 2 · Passed"),
        ("Since 2011", "130.0 · Eli over Noam · 2015 Wk 1"),
    )
    week = [note for note in board.weeks if note.week == 5 and "120.2" in note.line]
    assert week and week[0].status == "Record broken"


def test_a_week_a_few_points_short_is_close_and_not_a_standing_offer() -> None:
    prior = _season(
        2023,
        (_team(1, "Bergel", 1, 0, 200), _team(2, "Joe", 0, 1, 100)),
        (GameRecord("regular", "Week 5", 1, 2, 200.2, 100),),
        (WeekScores(5, ((1, 200.2), (2, 100.0))),),
    )
    now = _season(
        2026,
        (_team(1, "Noach", 1, 0, 197), _team(2, "Joe", 0, 1, 90)),
        (GameRecord("regular", "Week 5", 1, 2, 197.3, 90),),
        (WeekScores(5, ((1, 197.3), (2, 90.0))),),
    )
    board = season_marks({2023: prior, 2026: now}, 2026, 14)
    mark = _by_name(board)["Highest week"]
    assert mark.group == "close"
    assert "2.9 short" in mark.line
    assert all("or more would" not in note.line for note in board.weeks)


def test_high_score_weeks_and_a_points_chase() -> None:
    seasons = {}
    for year, highs in ((2024, 1), (2025, 2)):
        weeks = tuple(
            WeekScores(week, ((1, 150.0 if week <= highs else 90.0), (2, 80.0)))
            for week in range(1, 3)
        )
        games = tuple(
            GameRecord("regular", f"Week {week}", 1, 2, 150 if week <= highs else 90, 80)
            for week in range(1, 3)
        )
        seasons[year] = _season(
            year,
            (_team(1, "Noach", 10, 0, 300, 1), _team(2, "Joe", 0, 10, 160)),
            games,
            weeks,
        )
    weeks = tuple(WeekScores(week, ((1, 160.0), (2, 70.0))) for week in range(1, 4))
    games = tuple(GameRecord("regular", f"Week {week}", 1, 2, 160, 70) for week in range(1, 4))
    seasons[2026] = _season(
        2026,
        (_team(1, "Yoni", 6, 0, 250, 1), _team(2, "Joe", 0, 6, 210)),
        games,
        weeks,
    )
    board = season_marks(seasons, 2026, 5)
    counted = _by_name(board)["Weeks with the high score"]
    assert counted.group == "broken" and "3, Yoni" in counted.line
    points = _by_name(board)["Most points"]
    assert points.group == "open" and "Yoni" in points.line and "Needs" in points.line
    record = _by_name(board)["Best record"]
    assert record.group == "open" and "win-out would" in record.line


def test_a_locked_winning_run_that_ties_2011_is_tied() -> None:
    def year_row(year: int, person: str, wins: int, losses: int, seed: int | None) -> SeasonRecord:
        return _season(
            year,
            (
                _team(1, person, wins, losses, 100, seed),
                _team(2, "Other", losses, wins, 80, None if seed else 1),
            ),
            (GameRecord("regular", "Week 1", 1, 2, 100, 80),),
            (WeekScores(1, ((1, 100.0), (2, 80.0))),),
        )

    records = {
        2016: year_row(2016, "Joe", 1, 0, 1),
        2017: year_row(2017, "Joe", 1, 0, 1),
        2018: year_row(2018, "Joe", 1, 0, 1),
        2019: year_row(2019, "Joe", 1, 0, 1),
        2023: year_row(2023, "Yoni", 2, 0, 1),
        2024: year_row(2024, "Yoni", 2, 0, 1),
        2025: year_row(2025, "Yoni", 2, 0, 1),
        2026: _season(
            2026,
            (_team(1, "Yoni", 20, 4, 1700, 1), _team(2, "Joe", 4, 20, 900)),
            (GameRecord("regular", "Week 1", 1, 2, 100, 80),),
            (WeekScores(1, ((1, 100.0), (2, 80.0))),),
        ),
    }
    # 20 wins already locks a winning season with 4 games left in a 14-week, two-game season.
    board = season_marks(records, 2026, 3)
    mark = _by_name(board)["Winning seasons in a row"]
    assert mark.group == "tied" and "Already locked" in mark.line
    assert "12 teams" in mark.since and "2011" in mark.back


def _top_half_weeks(person_high: dict[int, str], year: int) -> SeasonRecord:
    """Two-team weeks. The named person has the high score and the top half."""
    teams = (_team(1, "Yoni", 1, 0, 100), _team(2, "Joe", 0, 1, 80), _team(3, "Noach", 0, 1, 80))
    # Keep the people who appear. Two scores decide the top half: high score wins it.
    ids = {"Yoni": 1, "Joe": 2, "Noach": 3}
    weeks = []
    games = []
    for week, high in person_high.items():
        scores = []
        for name, team_id in ids.items():
            scores.append((team_id, 120.0 if name == high else 80.0))
        weeks.append(WeekScores(week, tuple(scores)))
        other = 2 if high != "Joe" else 1
        games.append(GameRecord("regular", f"Week {week}", ids[high], other, 120.0, 80.0))
    return _season(year, teams, tuple(games), tuple(weeks))


def test_a_chase_of_a_mark_this_season_already_broke_is_quiet() -> None:
    noach = {week: "Noach" for week in range(1, 9)}
    yoni = {week: "Joe" if week < 10 else "Yoni" for week in range(1, 17)}
    board = season_marks(
        {2024: _top_half_weeks(noach, 2024), 2026: _top_half_weeks(yoni, 2026)},
        2026,
        17,
    )
    watches = [note for note in board.weeks if note.status == "Record watch"]
    assert watches == []
    ended = [note for note in board.weeks if note.status == "Streak ended"]
    assert any("Joe's 9 top-half weeks ended" in note.line for note in ended)


def test_a_top_half_run_through_the_last_week_stays_open() -> None:
    noach = {week: "Noach" for week in range(1, 10)}
    yoni = {week: "Joe" if week < 7 else "Yoni" for week in range(1, 15)}
    board = season_marks(
        {2024: _top_half_weeks(noach, 2024), 2026: _top_half_weeks(yoni, 2026)},
        2026,
        14,
    )
    watches = [note for note in board.weeks if note.status == "Record watch"]
    assert len(watches) == 1 and watches[0].week == 14
    assert watches[0].line == (
        "Yoni has 8 top-half weeks in a row. "
        "One more would tie 9, Noach, 2024 Wk 1 – 2024 Wk 9, for top-half weeks in a row."
    )
    assert all(note.status != "Close" or "Yoni" not in note.line for note in board.weeks)
    mark = _by_name(board)["Top-half weeks in a row"]
    assert mark.group == "open" and mark.status == "Record watch"
    assert mark.line == "8, Yoni, 2026 Wk 7 – 2026 Wk 14 One more would pass it."
    assert "It ended" not in mark.line


def test_a_top_half_run_that_misses_the_last_week_still_ends() -> None:
    noach = {week: "Noach" for week in range(1, 10)}
    yoni = {week: "Joe" if week < 9 else "Yoni" for week in range(1, 15)}
    board = season_marks(
        {2024: _top_half_weeks(noach, 2024), 2026: _top_half_weeks(yoni, 2026)},
        2026,
        14,
    )
    ended = [note for note in board.weeks if "Joe's 8 top-half weeks ended" in note.line]
    assert len(ended) == 1 and ended[0].week == 8 and ended[0].status == "Close"
    assert [note for note in board.weeks if note.status == "Record watch" and "Yoni" in note.line] == []


def test_a_high_score_run_through_the_last_week_stays_open() -> None:
    def weeks_for(year: int, highs: int, last: int) -> SeasonRecord:
        rows = tuple(
            WeekScores(week, ((1, 150.0 if week <= highs else 90.0), (2, 80.0)))
            for week in range(1, last + 1)
        )
        games = tuple(
            GameRecord("regular", f"Week {week}", 1, 2, 150 if week <= highs else 90, 80)
            for week in range(1, last + 1)
        )
        person = "Noach" if year < 2026 else "Yoni"
        return _season(
            year,
            (_team(1, person, last, 0, 100), _team(2, "Joe", 0, last, 80)),
            games,
            rows,
        )

    board = season_marks({2024: weeks_for(2024, 3, 3), 2026: weeks_for(2026, 2, 2)}, 2026, 2)
    mark = _by_name(board)["High score weeks in a row"]
    assert mark.group == "open" and mark.status == "Record watch"
    assert mark.line == "2, Yoni, 2026 Wk 1 – 2026 Wk 2 One more would pass it."
    assert "It ended" not in mark.line


def test_one_more_top_half_week_would_tie_the_standing_mark() -> None:
    noach = {week: "Noach" for week in range(1, 9)}
    yoni = {week: "Yoni" for week in range(1, 8)}
    board = season_marks(
        {2024: _top_half_weeks(noach, 2024), 2026: _top_half_weeks(yoni, 2026)},
        2026,
        14,
    )
    watches = [note for note in board.weeks if note.status == "Record watch"]
    assert len(watches) == 1 and watches[0].week == 7
    assert "Yoni has 7 top-half weeks in a row" in watches[0].line
    assert "One more would tie 8, Noach" in watches[0].line
    assert "for top-half weeks in a row" in watches[0].line
    assert "pass" not in watches[0].line


def test_the_number_sits_beside_the_name_and_the_heading_comes_off_the_line() -> None:
    win = Mark(
        "broken", "Biggest win", "Record broken",
        "120.2, Noach over Bergel, week 5.", "", "", "Noach", 5,
    )
    high = Mark(
        "close", "Highest week", "Close",
        "197.3, Noach, week 5. 3.0 short.", "", "", "Noach", 5,
    )
    points = Mark("broken", "Most points", "Record broken", "2,034.3, Yoni.", "", "", "Yoni")
    record = Mark("tied", "Best record", "Tied the record", "24-4, Yoni.", "", "", "Yoni")
    streak = Mark(
        "open", "Top-half weeks in a row", "Record watch",
        "8, Yoni, 2026 Wk 7 – 2026 Wk 14 One more would pass it.", "", "", "Yoni", 14,
    )
    shared = Mark(
        "broken", "Weeks with the high score", "Record broken", "6, Yoni and Joe.", "", "", "Yoni and Joe",
    )
    ended = Mark(
        "close", "Losses in a row", "Close", "11, Josh. One short. It ended.", "", "", "Josh", 14,
    )
    low = Mark(
        "close", "Lowest week", "Close",
        "54.8, Harry, week 8. 3rd since the league went to 12 teams.", "", "", "Harry", 8,
    )
    assert win.face("person", "Noach") == ("120.2", "over Bergel, week 5")
    assert win.face("week") == ("120.2", "Noach over Bergel")
    assert win.face("") == ("120.2", "Noach over Bergel, week 5")
    assert high.face("person", "Noach") == ("197.3", "week 5. 3.0 short")
    assert high.face("week") == ("197.3", "Noach. 3.0 short")
    assert points.face("person", "Yoni") == ("2,034.3", "")
    assert points.face("") == ("2,034.3", "Yoni")
    assert record.face("person", "Yoni") == ("24-4", "")
    assert streak.face("person", "Yoni") == (
        "8", "2026 Wk 7 – 2026 Wk 14 One more would pass it",
    )
    assert "Wk 14" in streak.face("week")[1]
    assert shared.face("person", "Yoni") == ("6", "Joe")
    assert shared.face("person", "Joe") == ("6", "Yoni")
    assert ended.face("person", "Josh") == ("11", "One short. It ended")
    assert low.face("person", "Harry") == (
        "54.8", "week 8. 3rd since the league went to 12 teams",
    )
    assert low.face("week") == ("54.8", "Harry. 3rd since the league went to 12 teams")


def test_records_group_under_the_person_and_the_week() -> None:
    win = Mark(
        "broken", "Biggest win", "Record broken", "120.2, Noach over Bergel, week 5.", "", "", "Noach", 5,
    )
    shared = Mark(
        "broken", "Weeks with the high score", "Record broken", "6, Yoni and Joe.", "", "", "Yoni and Joe", 0,
    )
    record = Mark("open", "Best record", "Record watch", "22-4, Yoni.", "since", "", "Yoni", 0)
    people = {
        group.label: [item.name for item in group.marks]
        for group in people_groups((win, shared, record))
    }
    assert people["Noach"] == ["Biggest win"]
    assert people["Yoni"] == ["Weeks with the high score", "Best record"]
    assert people["Joe"] == ["Weeks with the high score"]
    assert [group.label for group in week_groups((record, win))] == ["Week 5", "Season"]
    close = Mark(
        "close", "Highest week", "Close", "197.3, Noach, week 5. 3.0 short.", "", "", "Noach", 5,
    )
    tied = Mark("tied", "Best record", "Tied the record", "24-4, Yoni.", "", "", "Yoni", 0)
    board = Marks((close, win, record, tied), ())
    person = board.person_bands()
    assert [title for title, _groups in person] == ["Records", "Close"]
    assert [group.label for group in person[0][1]] == ["Noach", "Yoni"]
    assert [item.name for item in person[0][1][1].marks] == ["Best record"]
    assert [group.label for group in person[1][1]] == ["Noach", "Yoni"]
    week = board.week_bands()
    assert [title for title, _groups in week] == ["Records", "Close"]
    assert [group.label for group in week[0][1]] == ["Week 5", "Season"]
    assert [group.label for group in week[1][1]] == ["Week 5", "Season"]
    assert not hasattr(board, "list_bands")


def test_a_playoff_close_names_the_record_window() -> None:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "history_snapshot.json"), encoding="utf-8") as handle:
        _titles, records = load_snapshot(handle.read())
    with open(os.path.join(root, "players_snapshot.json"), encoding="utf-8") as handle:
        players = load_players_snapshot(handle.read())
    marks = season_marks(records, 2024, 14, players)
    close = [note.line for note in marks.weeks if note.week == 17 and note.status == "Close"]
    assert close == [
        "69.3, Bergel over Josh, 0.8 short of 70.1, Harry over Josh, 2024 week 15, "
        "the best playoff win since the playoffs became six teams."
    ]


def test_a_record_opens_to_short_lines() -> None:
    def detail(group: str, line: str, since: str, back: str) -> tuple[tuple[str, str], ...]:
        return Mark(group, "Record", "", line, since, back).detail

    assert detail(
        "broken", "120.2, Noach over Bergel, week 5.",
        "Since the league went to 12 teams, the best was 106.6, Elisha over Henry, 2023 week 13.",
        "Back to 2011, the best back to 2011 was 119.0, Eli over Noam, 2015 week 7. This passed that too.",
    ) == (
        ("12 teams", "106.6 · Elisha over Henry · 2023 Wk 13 · Passed"),
        ("Since 2011", "119.0 · Eli over Noam · 2015 Wk 7 · Passed"),
    )
    assert detail(
        "close", "54.8, Harry, week 8. 3rd since the league went to 12 teams.",
        "Since the league went to 12 teams, the lowest was 43.7, Henry, 2023 week 13.",
        "Back to 2011, the lowest back to 2011 was 43.7, Henry, 2023 week 13.",
    ) == (("12 teams", "43.7 · Henry · 2023 Wk 13"), ("Since 2011", "same"))
    assert detail(
        "close", "197.3, Noach, week 5. 3.0 short.",
        "Since the league went to 12 teams, the best was 200.2, Bergel, 2023 week 5.",
        "Back to 2011, the best back to 2011 was 223.2, Eli, 2019 week 9.",
    ) == (
        ("12 teams", "200.2 · Bergel · 2023 Wk 5 · 3.0 short"),
        ("Since 2011", "223.2 · Eli · 2019 Wk 9"),
    )
    assert detail(
        "broken", "2,034.3, Yoni.",
        "Since the league went to 12 teams, the most was 1903.6, Eli, 2024.",
        "Back to 2011, the most was 1960.6, Wechs, 2018. This passed that too.",
    ) == (
        ("12 teams", "1,903.6 · Eli · 2024 · Passed"),
        ("Since 2011", "1,960.6 · Wechs · 2018 · Passed"),
    )
    assert detail(
        "tied", "24-4, Yoni.",
        "Since the top-half game, the best was 24-4, Eli, 2024.",
        "Before that extra game, a season was one win a week, so this record has no older twin.",
    ) == (
        ("Top-half game", "24-4 · Eli · 2024 · Tied"),
        ("Before 2023", "one game a week, no match"),
    )
    assert detail(
        "broken", "3, Yoni, 2026 Wk 1 – 2026 Wk 3.",
        "Since the league went to 12 teams, the longest was 2, Eli, 2022 Wk 2 – 2022 Wk 3.",
        "Back to 2011, the longest was 4, Eli, 2019 Wk 12 – 2020 Wk 3.",
    ) == (
        ("12 teams", "2 · Eli · 2022 Wk 2–3 · Passed"),
        ("Since 2011", "4 · Eli · 2019 Wk 12 – 2020 Wk 3"),
    )
    assert detail(
        "tied", "4, Yoni.",
        "Since the playoffs became six teams, the longest was 4, Eli, 2021 – 2024.",
        "Back to 2011, this ties 4, Eli, 2021 – 2024.",
    ) == (("6-team playoffs", "4 · Eli · 2021–2024 · Tied"), ("Since 2011", "same"))
    assert detail(
        "tied", "6, Yoni.",
        "Since the league went to 12 teams, the most was 5, Noach, 2025.",
        "Back to 2011, this ties 6, Wechs, 2018.",
    ) == (("12 teams", "5 · Noach · 2025 · Passed"), ("Since 2011", "6 · Wechs · 2018 · Tied"))
    assert detail("open", "8, Yoni.", "", "") == ()


def main() -> None:
    test_a_bigger_win_breaks_the_twelve_team_mark_and_keeps_2011()
    test_a_week_a_few_points_short_is_close_and_not_a_standing_offer()
    test_high_score_weeks_and_a_points_chase()
    test_a_locked_winning_run_that_ties_2011_is_tied()
    test_a_chase_of_a_mark_this_season_already_broke_is_quiet()
    test_a_top_half_run_through_the_last_week_stays_open()
    test_a_top_half_run_that_misses_the_last_week_still_ends()
    test_a_high_score_run_through_the_last_week_stays_open()
    test_one_more_top_half_week_would_tie_the_standing_mark()
    test_the_number_sits_beside_the_name_and_the_heading_comes_off_the_line()
    test_records_group_under_the_person_and_the_week()
    test_a_playoff_close_names_the_record_window()
    test_a_record_opens_to_short_lines()
    print("marks ok")


if __name__ == "__main__":
    main()
