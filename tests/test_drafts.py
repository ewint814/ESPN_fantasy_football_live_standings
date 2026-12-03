"""Drafts page: letter grades, sheet parsing, grades from the snapshots, hit lists, routes."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tempfile
import threading
from datetime import datetime

import pytz
from flask import Flask

from espn_history import load_snapshot
from league_drafts import (
    FIRST_DRAFT_YEAR,
    HIT_LIST,
    SHEET_PEOPLE,
    _owner_tag,
    draft_view,
    letter,
    load_draft_snapshot,
    nfl_weeks,
)
from league_players import load_players_snapshot

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EASTERN = pytz.timezone("America/New_York")


def _read(name: str) -> str:
    with open(os.path.join(ROOT, name), encoding="utf-8") as handle:
        return handle.read()


TITLES, RECORDS = load_snapshot(_read("history_snapshot.json"))
SEASONS = load_players_snapshot(_read("players_snapshot.json"))
BOARDS = load_draft_snapshot(_read("draft_snapshot.json"))
VIEW = draft_view(BOARDS, SEASONS, RECORDS, 2026)


def test_letters_and_weeks() -> None:
    assert letter(2.0) == "A+" and letter(1.5) == "A+" and letter(1.2) == "A"
    assert letter(0.0) == "B" and letter(-0.1) == "B-" and letter(-1.2) == "D"
    assert letter(-1.6) == "F"
    assert nfl_weeks(2020) == 17 and nfl_weeks(2021) == 18


def test_owner_tag() -> None:
    nick, person = next(iter(SHEET_PEOPLE.items()))
    assert _owner_tag("Justin Jefferson") == ("Justin Jefferson", None)
    assert _owner_tag(f"Justin Jefferson ({nick})") == ("Justin Jefferson", person)
    assert _owner_tag(f"{nick}'s pick Justin Jefferson") == ("Justin Jefferson", person)


def test_snapshot() -> None:
    years = {int(year) for year in BOARDS["years"]}
    assert set(range(FIRST_DRAFT_YEAR, 2027)) <= years
    for year in years:
        picks = BOARDS["years"][str(year)]["picks"]
        assert picks and all(pick[5] for pick in picks), year


def test_grades() -> None:
    assert VIEW["current"] == 2026
    assert VIEW["r_pf"] == 0.56 and VIEW["r_win"] == 0.4 and len(VIEW["scatter"]) == 80
    eli = [team for team in VIEW["years"]["2025"]["teams"] if team["person"] == "Eli"]
    assert eli == [
        {
            "person": "Eli",
            "grade": "A-",
            "value": 11.9,
            "wins": 13,
            "losses": 15,
            "day_grade": "B+",
            "day": 1.1,
        }
    ]
    assert VIEW["career"][0][:3] == ["Eli", "A+", "A"]
    for year in VIEW["years"].values():
        for pick in year["picks"]:
            value, day, market = pick[6], pick[9], pick[10]
            if day is not None and market is not None:
                assert abs(day + market - value) <= 0.15, pick


def test_hit_lists() -> None:
    lists = VIEW["lists"]
    for key in ("steals", "busts", "values", "reaches"):
        assert 0 < len(lists[key]) <= HIT_LIST
        assert lists[f"{key}_no_qb"] and all(row[4] != "QB" for row in lists[f"{key}_no_qb"])
    assert all(row[2] <= 3 for row in lists["busts"])
    assert [row[5] for row in lists["steals"]] == sorted(
        (row[5] for row in lists["steals"]), reverse=True
    )


def test_routes() -> None:
    from fantasy_tracker_realtime import FantasyTracker
    from visit_log import VisitLog

    tracker = FantasyTracker.__new__(FantasyTracker)
    tracker.app = Flask(__name__, template_folder=os.path.join(ROOT, "templates"))
    tracker.eastern = EASTERN
    tracker.version = "local"
    tracker.started_at = EASTERN.localize(datetime(2026, 12, 3, 1, 0))
    tracker.visit_log = VisitLog(os.path.join(tempfile.mkdtemp(), "visits.log"), EASTERN)
    tracker.nfl_year = 2026
    tracker.espn_records = dict(RECORDS)
    tracker.espn_players = dict(SEASONS)
    tracker.draft_boards = BOARDS
    tracker.players_loading = False
    tracker.players_version = 0
    tracker.players_lock = threading.Lock()
    tracker.players_cache = None
    tracker.drafts_cache = None
    tracker._setup_routes()
    page = tracker.app.test_client().get("/drafts").get_data(as_text=True)
    assert "Schmacked Drafts" in page and "How each pick is graded" in page
    assert "Hide QBs" in page and '"r_pf": 0.56' in page

    tracker.draft_boards = {}
    tracker.drafts_cache = None
    tracker.players_loading = True
    page = tracker.app.test_client().get("/drafts").get_data(as_text=True)
    assert "Loading the draft boards" in page


def main() -> None:
    test_letters_and_weeks()
    test_owner_tag()
    test_snapshot()
    test_grades()
    test_hit_lists()
    test_routes()
    print("drafts ok")


if __name__ == "__main__":
    main()
