"""Achievement badges: the signed-off shelf, computed from finished seasons."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from espn_history import load_snapshot
from league_badges import BADGES, badge_board, badges_export
from league_history import Season, finishes
from league_stats import GameRecord, SeasonRecord, TeamRecord, WeekScores

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _snapshot():
    with open(os.path.join(ROOT, "history_snapshot.json"), encoding="utf-8") as handle:
        return load_snapshot(handle.read())


def _status(person: str, badge_id: str):
    titles, records = _snapshot()
    board = badge_board(records, finishes(titles))
    shelf = board.shelf_for(person)
    assert shelf is not None
    return board, next(status for status in shelf.badges if status.badge.id == badge_id)


def test_eli_matches_the_signed_off_shelf() -> None:
    _board, rings = _status("Eli", "rings")
    assert rings.value == 5 and rings.tier_name == "Silver"
    assert rings.detail == "2011, 2012, 2015, 2020, 2023"
    _board, wins = _status("Eli", "wins")
    assert wins.value == 109 and wins.tier_name == "Silver"
    _board, clutch = _status("Eli", "clutch")
    assert clutch.value == 16 and clutch.tier_name == "Silver"
    _board, points = _status("Eli", "points")
    assert points.value == 24139
    _board, back = _status("Eli", "b2b")
    assert back.detail == "2011–2012"
    _board, triple = _status("Eli", "triple")
    assert triple.detail == "2020"


def test_nobody_has_gold_and_the_open_badges_stay_open() -> None:
    titles, records = _snapshot()
    board = badge_board(records, finishes(titles))
    for shelf in board.shelves:
        for status in shelf.badges:
            if status.badge.steps:
                assert status.tier <= 2, (shelf.person, status.badge.id, status.tier)
    assert board.holders["triple"] == ("Eli", "Joe", "Wechs")
    for badge_id in ("threepeat", "perfect", "c250", "spotless"):
        assert board.holders[badge_id] == ()
    assert len(BADGES) == 27


def test_a_title_as_the_low_seed_is_cinderella() -> None:
    seasons = (Season(2020, ("Joe", "Eli")),)
    records = {
        2020: SeasonRecord(
            2020,
            (
                TeamRecord(1, "A", "Joe", 8, 2, 0, 1500.0, 4),
                TeamRecord(2, "B", "Eli", 6, 4, 0, 1400.0, 1),
            ),
            (
                GameRecord("regular", "Week 1", 1, 2, 100.0, 90.0),
                GameRecord("winners", "Final", 1, 2, 140.0, 110.0),
            ),
            (WeekScores(1, ((1, 100.0), (2, 90.0))),),
        )
    }
    board = badge_board(records, seasons)
    joe = board.shelf_for("Joe")
    assert joe is not None
    cinderella = next(status for status in joe.badges if status.badge.id == "cinderella")
    assert cinderella.earned and cinderella.detail == "2020 (4 seed)"
    # Beating the 1 seed in the final is Giant Killer. Joe's opponent was the 1 seed.
    giant = next(status for status in joe.badges if status.badge.id == "giant")
    assert giant.detail == "2020 Final over Eli"


def test_export_keeps_one_manager() -> None:
    titles, records = _snapshot()
    data = badges_export(records, finishes(titles))
    assert len(data["people"]) == 17
    assert data["badges"][0]["name"] == "Champion"
    eli = next(row for row in data["people"] if row["person"] == "Eli")
    assert eli["earned"] > 0
    assert any(badge["id"] == "rings" and badge["tier"] == "Silver" for badge in eli["badges"])


def main() -> None:
    test_eli_matches_the_signed_off_shelf()
    test_nobody_has_gold_and_the_open_badges_stay_open()
    test_a_title_as_the_low_seed_is_cinderella()
    test_export_keeps_one_manager()
    print("badges ok")


if __name__ == "__main__":
    main()
