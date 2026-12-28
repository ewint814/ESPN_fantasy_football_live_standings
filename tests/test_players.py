"""Players page: snapshot round trip, season outcomes, profiles, players who got away, routes."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tempfile
import threading
from datetime import datetime
from typing import Any

import pytz
from flask import Flask

from espn_history import load_snapshot
from league_history import active_people, finishes
from league_moves import load_moves_snapshot
from league_players import (
    KICKERS_AND_DEFENSES,
    MIN_STARTS_PER_WEEK,
    PHASES,
    SIZES,
    _player_rows,
    dump_players,
    load_players_snapshot,
    players_view,
    year_span,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EASTERN = pytz.timezone("America/New_York")


def _read(name: str) -> str:
    with open(os.path.join(ROOT, name), encoding="utf-8") as handle:
        return handle.read()


TITLES, RECORDS = load_snapshot(_read("history_snapshot.json"))
MOVES = load_moves_snapshot(_read("moves_snapshot.json"))
SEASONS = load_players_snapshot(_read("players_snapshot.json"))
PEOPLE = active_people(finishes(TITLES))
VIEW = players_view(SEASONS, TITLES, RECORDS, MOVES, PEOPLE)


def test_year_span() -> None:
    assert year_span([2015]) == "2015"
    assert year_span([2015, 2017, 2018, 2019]) == "2015, 2017–19"
    assert year_span([2019, 2020, 2021, 2023]) == "2019–21, 2023"


def test_snapshot_round_trip() -> None:
    assert set(range(2011, 2026)) <= set(SEASONS)
    assert load_players_snapshot(dump_players(SEASONS)) == SEASONS
    for year, season in SEASONS.items():
        if year >= 2018:
            assert season.weeks, year
        assert season.final, year


def test_losers_bye_weeks_stay_out() -> None:
    rows = _player_rows(SEASONS, RECORDS, MOVES)
    sitting = {(row.year, row.week, row.team_id) for row in rows}
    assert (2025, 16, 2) not in sitting and (2025, 16, 3) not in sitting
    assert (2024, 16, 2) not in sitting and (2024, 16, 10) not in sitting
    assert (2025, 16, 1) in sitting
    assert (2022, 17, 9) in sitting and (2018, 13, 3) in sitting


def test_players_list() -> None:
    players = VIEW["players"]
    assert [row["n"] for row in players] == sorted(row["n"] for row in players)
    codes = {code for row in players for line in row["s"] for code in line[2]}
    assert codes <= set("CLFM") and "C" in codes and "L" in codes
    late = [line for row in players for line in row["s"] if line[3]]
    assert late and all(line[0] >= 2018 for line in late)
    titles_by_year = {
        line[0] for row in players for line in row["s"] if "C" in line[2] and line[0] >= 2012
    }
    assert titles_by_year == set(range(2012, 2026))


def test_profiles() -> None:
    eli = VIEW["profiles"]["Eli"]
    for phase in PHASES:
        for size in SIZES:
            view = eli["views"][f"{phase}-{size}"]
            assert set(view) == {"top", "per_week", "week", "bench", "away"}
            assert all(row[3] >= MIN_STARTS_PER_WEEK for row in view["per_week"])
            assert [row[2] for row in view["top"]] == sorted(
                (row[2] for row in view["top"]), reverse=True
            )
    for size in SIZES:
        skill = eli["views"][f"seasons_skill-{size}"]
        assert all(row[1] not in KICKERS_AND_DEFENSES for row in skill)
        assert all(row[2] >= 1 and row[3] for row in eli["views"][f"seasons-{size}"])
    assert eli["titles"] and all(isinstance(year, int) for year in eli["titles"])


def test_got_away() -> None:
    away = VIEW["profiles"]["Eli"]["views"]["all-all"]["away"]
    cohen = [row for row in away if row[1] == "Tarik Cohen" and row[0] == 2018]
    assert cohen == [[2018, "Tarik Cohen", "RB", "dropped", 4, "Yoni", 136.8, 9, 2, 3066158]]
    for person in VIEW["profiles"].values():
        for row in person["views"]["all-all"]["away"]:
            assert row[3] in ("dropped", "traded")
            assert row[6] > 0 and row[7] >= row[8] >= 0


def _tracker() -> Any:
    from fantasy_tracker_realtime import FantasyTracker
    from visit_log import VisitLog

    tracker = FantasyTracker.__new__(FantasyTracker)
    tracker.app = Flask(__name__, template_folder=os.path.join(ROOT, "templates"))
    tracker.eastern = EASTERN
    tracker.version = "local"
    tracker.started_at = EASTERN.localize(datetime(2026, 12, 3, 1, 0))
    tracker.visit_log = VisitLog(os.path.join(tempfile.mkdtemp(), "visits.log"), EASTERN)
    tracker.nfl_year = 2026
    tracker.current_week = 13
    tracker.league = None
    tracker.espn_titles = dict(TITLES)
    tracker.espn_records = dict(RECORDS)
    tracker.espn_moves = dict(MOVES)
    tracker.espn_players = dict(SEASONS)
    tracker.draft_boards = {}
    tracker.players_loading = False
    tracker.players_version = 0
    tracker.players_lock = threading.Lock()
    tracker.players_cache = None
    tracker.drafts_cache = None
    tracker._setup_routes()
    return tracker


def test_routes() -> None:
    client = _tracker().app.test_client()
    page = client.get("/players").get_data(as_text=True)
    assert "Schmacked Players" in page and "Load 25 more" in page
    assert 'data-key="C"' in page and '<option value="Eli">Eli</option>' in page
    profiles = client.get("/players/profiles.json").get_json()
    assert set(profiles) == set(PEOPLE)
    data = client.get("/players/data.json").get_data(as_text=True)
    assert load_players_snapshot(data) == {y: s for y, s in SEASONS.items() if y < 2026}

    empty = _tracker()
    empty.espn_players = {}
    empty.players_loading = True
    page = empty.app.test_client().get("/players").get_data(as_text=True)
    assert "Loading rosters" in page


def main() -> None:
    test_year_span()
    test_snapshot_round_trip()
    test_losers_bye_weeks_stay_out()
    test_players_list()
    test_profiles()
    test_got_away()
    test_routes()
    print("players ok")


if __name__ == "__main__":
    main()
