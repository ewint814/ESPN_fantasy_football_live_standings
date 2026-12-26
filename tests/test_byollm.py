"""BYOLLM export: every page is covered, team files are filtered, and the routes download."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
import tempfile
import threading
from datetime import datetime
from typing import Any

import pytz
from flask import Flask

from byollm import SECTIONS, Sources, export, people, raw_season, write_raw_season
from espn_history import load_snapshot
from jobs import release_memory
from league_drafts import draft_view, load_draft_snapshot
from league_history import active_people, finishes
from league_moves import load_moves_snapshot
from league_players import load_players_snapshot, players_view
from league_stats import head_to_head

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EASTERN = pytz.timezone("America/New_York")
NOT_PAGES = {"_version", "_nav", "_theme_boot", "_what_if", "byollm"}


def sources() -> Sources:
    with open(os.path.join(ROOT, "history_snapshot.json"), encoding="utf-8") as handle:
        titles, records = load_snapshot(handle.read())
    with open(os.path.join(ROOT, "moves_snapshot.json"), encoding="utf-8") as handle:
        moves = load_moves_snapshot(handle.read())
    with open(os.path.join(ROOT, "players_snapshot.json"), encoding="utf-8") as handle:
        seasons = load_players_snapshot(handle.read())
    with open(os.path.join(ROOT, "draft_snapshot.json"), encoding="utf-8") as handle:
        boards = load_draft_snapshot(handle.read())
    active = active_people(finishes(titles))
    return Sources(
        titles=titles,
        records=records,
        current=None,
        moves=moves,
        active=active,
        power=[{"week": 1, "rows": [{"person": "Eli", "rank": 2}, {"person": "Noam", "rank": 1}]}],
        power_year=2026,
        recaps={},
        picks=None,
        live=[],
        nfl_year=2026,
        week=13,
        drafts=draft_view(boards, seasons, records, 2026),
        players=players_view(seasons, titles, records, moves, active),
        lineups=seasons,
    )


def test_every_page_has_a_section() -> None:
    pages = {
        name[: -len(".html")]
        for name in os.listdir(os.path.join(ROOT, "templates"))
        if name.endswith(".html")
    } - NOT_PAGES
    covered = {section.page for section in SECTIONS}
    assert pages <= covered, f"Pages missing from byollm.SECTIONS: {sorted(pages - covered)}"
    keys = [section.key for section in SECTIONS]
    assert len(keys) == len(set(keys))


def test_league_export() -> None:
    src = sources()
    data = export(src, None, EASTERN.localize(datetime(2026, 12, 3, 1, 0)), "abc1234")
    for section in SECTIONS:
        assert section.key in data, section.key
        assert not (isinstance(data[section.key], dict) and "error" in data[section.key]), (
            section.key,
            data[section.key],
        )
        assert section.key in data["readme"]["sections"]
    assert data["readme"]["scope"] == "whole league"
    assert data["readme"]["exported"] == "2026-12-03T01:00:00-05:00"
    text = json.dumps(data)
    assert len(text) < 20_000_000
    assert {season["year"] for season in data["seasons"]} >= set(range(2011, 2026))
    assert data["lineups"] and data["lineups"][0]["year"] == 2018
    assert all(row["left_on_bench"] >= 0 for row in data["lineups"])
    game = data["matchups"][0]
    assert {"home", "away", "home_score", "away_score", "winner", "kind"} <= set(game)


def test_team_export_is_filtered() -> None:
    src = sources()
    person = "Eli"
    assert person in people(src)
    data = export(src, person, EASTERN.localize(datetime(2026, 12, 3, 1, 0)), "abc1234")
    assert data["readme"]["scope"] == "team: Eli" and "team_note" in data["readme"]
    league = export(src, None, EASTERN.localize(datetime(2026, 12, 3, 1, 0)), "abc1234")
    mine = [g for g in league["matchups"] if person in (g["home"], g["away"])]
    assert len(data["matchups"]) == len(mine) > 0
    assert all(game["opponent"] != person for game in data["matchups"])
    assert all(game["result"] in ("W", "L", "T") for game in data["matchups"])
    assert len(data["lineups"]) == sum(1 for row in league["lineups"] if row["person"] == person)
    assert all("place" in row for row in data["seasons"])
    for season in data["moves"]["seasons"]:
        assert all(row["person"] == person for row in season["pickups"])
        assert all(
            any(person in (piece["from"], piece["to"]) for piece in trade["pieces"])
            for trade in season["trades"]
        )
    assert data["head_to_head"] == json.loads(json.dumps(head_to_head(dict(src.records))[person]))
    assert data["power"]["weeks"] == [{"week": 1, "person": "Eli", "rank": 2}]
    assert all(row["of"] >= row["rank"] for row in data["weekly_scores"])
    assert all(
        row["person"] == person for teams in data["drafts"]["years"].values() for row in teams
    )
    assert all(row["person"] == person for row in data["drafts"]["steals"])
    assert data["players"]["players"] and all(
        line["person"] == person for row in data["players"]["players"] for line in row["seasons"]
    )
    assert data["players"]["profile"]["top"][0]["points"] > 0


def test_raw_season() -> None:
    calls: list[dict[str, Any]] = []

    def get(params: dict[str, Any], headers: dict[str, str] | None = None) -> Any:
        calls.append({"params": params, "headers": headers})
        if "scoringPeriodId" not in params:
            return [
                {
                    "seasonId": 2025,
                    "status": {"latestScoringPeriod": 3, "finalScoringPeriod": 17},
                    "settings": {
                        "scheduleSettings": {"matchupPeriods": {"1": [1], "2": [2], "3": [3, 4]}}
                    },
                }
            ]
        return {"scoringPeriodId": params["scoringPeriodId"]}

    data = raw_season(get, 2025)
    assert data["season"]["seasonId"] == 2025
    assert [week["scoring_period"] for week in data["weeks"]] == [1, 2, 3]
    assert [week["matchup_period"] for week in data["weeks"]] == [1, 2, 3]
    assert json.loads(calls[-1]["headers"]["x-fantasy-filter"]) == {
        "schedule": {"filterMatchupPeriodIds": {"value": [3]}}
    }
    calls.clear()
    old = raw_season(get, 2015)
    assert old["weeks"] == [] and len(calls) == 1
    calls.clear()
    written = os.path.join(tempfile.mkdtemp(), "raw.json")
    with open(written, "w", encoding="utf-8") as handle:
        write_raw_season(get, 2025, handle)
    with open(written, encoding="utf-8") as handle:
        text = handle.read()
    assert text == json.dumps(
        raw_season(get, 2025), ensure_ascii=False, separators=(",", ":")
    )
    release_memory()


def test_routes() -> None:
    from fantasy_tracker_realtime import FantasyTracker
    from visit_log import VisitLog

    src = sources()
    tracker = FantasyTracker.__new__(FantasyTracker)
    tracker.app = Flask(__name__, template_folder=os.path.join(ROOT, "templates"))
    tracker.eastern = EASTERN
    tracker.version = "local"
    tracker.started_at = EASTERN.localize(datetime(2026, 12, 3, 1, 0))
    tracker.visit_log = VisitLog(os.path.join(tempfile.mkdtemp(), "visits.log"), EASTERN)
    tracker.nfl_year = 2026
    tracker.current_week = 13
    tracker.league = None
    tracker.espn_titles = dict(src.titles)
    tracker.espn_records = dict(src.records)
    tracker.espn_moves = dict(src.moves)
    tracker.power_views = {}
    tracker.power_key = None
    tracker.live_scores = []
    tracker.espn_players = {}
    tracker.draft_boards = {}
    tracker.players_loading = False
    tracker.players_version = 0
    tracker.players_lock = threading.Lock()
    tracker.players_cache = None
    tracker.drafts_cache = None
    tracker._recap_league = lambda: None  # type: ignore[method-assign]
    tracker._pick_state = lambda: None  # type: ignore[method-assign]
    tracker._setup_routes()
    client = tracker.app.test_client()

    page = client.get("/byollm").get_data(as_text=True)
    assert "Schmacked BYOLLM" in page and 'action="/byollm/team.json"' in page
    assert '<option value="Eli">Eli</option>' in page and '<option value="2011">' in page

    league = client.get("/byollm/league.json")
    assert league.status_code == 200
    assert "attachment" in league.headers["Content-Disposition"]
    assert "byollm_league_" in league.headers["Content-Disposition"]
    assert "seasons" in league.get_json()

    team = client.get("/byollm/team.json?person=Eli")
    assert team.status_code == 200 and team.get_json()["readme"]["scope"] == "team: Eli"
    assert client.get("/byollm/team.json?person=Nobody").status_code == 404

    assert client.get("/byollm/raw?year=2020").headers["Location"].endswith("/byollm/raw/2020.json")
    assert client.get("/byollm/raw/1999.json").status_code == 404

    for name in ("dashboard", "history", "moves", "picks", "power", "recap", "rivals"):
        with open(os.path.join(ROOT, "templates", f"{name}.html"), encoding="utf-8") as handle:
            html = handle.read()
        linked = 'href="/byollm"' in html or '{% include "_nav.html" %}' in html
        assert linked, name


def main() -> None:
    test_every_page_has_a_section()
    test_league_export()
    test_team_export_is_filtered()
    test_raw_season()
    test_routes()
    print("byollm ok")


if __name__ == "__main__":
    main()
