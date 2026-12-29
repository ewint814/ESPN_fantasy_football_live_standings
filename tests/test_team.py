"""Team page: one manager, from the same boards as the rest of the site."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import Flask, render_template

from espn_history import load_snapshot
from league_history import active_people, finishes
from league_moves import load_moves_snapshot
from league_players import load_players_snapshot, players_view
from league_recap import Recap, RecapCard, load_recaps
from league_stats import CareerRow, GameRecord, SeasonRecord, TeamRecord, WeekScores, careers
from league_team import LiveTeam, team_export, team_page

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(name: str) -> str:
    with open(os.path.join(ROOT, name), encoding="utf-8") as handle:
        return handle.read()


def _tiny() -> dict[int, SeasonRecord]:
    return {
        2019: SeasonRecord(
            2019,
            (
                TeamRecord(1, "Club A", "Eli", 2, 0, 0, 230.0, 1),
                TeamRecord(2, "Club B", "Joe", 1, 1, 0, 200.0, 2),
                TeamRecord(3, "Club C", "Noam", 0, 2, 0, 150.0),
            ),
            (
                GameRecord("regular", "Week 1", 1, 2, 120.0, 100.0),
                GameRecord("regular", "Week 2", 1, 3, 110.0, 70.0),
                GameRecord("winners", "Final", 2, 1, 95.0, 90.0),
            ),
            (WeekScores(1, ((1, 120.0), (2, 100.0))),),
        )
    }


def test_page_uses_the_live_line_and_keeps_last_season() -> None:
    records = _tiny()
    page = team_page(
        records,
        person="Joe",
        active=frozenset({"Eli", "Joe", "Noam"}),
        live=(LiveTeam("Joe", "Coach JoFro", 16, 10, 0, 1610.5),),
        year=2026,
        titles={},
    )
    assert page.person == "Joe"
    assert page.team == "Coach JoFro"
    assert page.record == "16-10"
    assert page.points == "1,610.5"
    assert page.note == "This season"
    assert page.finished.startswith("2019 · 1-1")
    assert page.people[0] == "Joe"
    regular = team_page(
        records,
        person="Joe",
        active=frozenset({"Eli", "Joe", "Noam"}),
        year=2026,
        titles={},
        kind="regular",
    )
    assert [row.record for row in regular.rivals if row.person == "Eli"] == ["0-1"]
    overall = team_page(
        records,
        person="Joe",
        active=frozenset({"Eli", "Joe", "Noam"}),
        year=2026,
        titles={},
    )
    assert [row.record for row in overall.rivals if row.person == "Eli"] == ["1-1"]


def test_unknown_person_opens_on_the_leader() -> None:
    page = team_page(
        _tiny(),
        person="Nobody",
        active=frozenset({"Eli", "Joe"}),
        live=(
            LiveTeam("Eli", "A", 9, 4, 0, 1400.0),
            LiveTeam("Joe", "B", 8, 5, 0, 1500.0),
        ),
        year=2026,
        titles={},
    )
    assert page.person == "Eli"


def test_recap_counts_and_a_dash_for_a_player_off_the_short_list() -> None:
    recap = Recap(
        1,
        "",
        (
            RecapCard("Top score", "Joe 152.7", "Highest of the week"),
            RecapCard("Low score", "Eli 79.0", "Lowest of the week"),
            RecapCard("Blowout", "Joe by 40.0", "120–80 over Eli"),
            RecapCard("Player of the week", "Lamar Jackson 30.0", "QB · Joe"),
        ),
    )
    profile = {
        "views": {
            "all-all": {
                "top": [
                    ["Lamar Jackson", "QB", 629.5, 27, 23.3, 1],
                    ["A Guy", "RB", 10.0, 1, 10.0, 2],
                ]
            },
            "seasons-all": [["Lamar Jackson", "QB", 3, "2022–24", 1]],
        }
    }
    page = team_page(
        _tiny(),
        person="Joe",
        active=frozenset({"Joe", "Eli"}),
        year=2026,
        recaps=(recap,),
        profiles={"Joe": profile},
        titles={},
        more=True,
    )
    assert page.recap_note == "2026, week 1."
    assert [(mark.label, mark.count) for mark in page.marks] == [
        ("Blowout", 1),
        ("Player of the week", 1),
        ("Top score", 1),
    ]
    years = {row.name: row.years for row in page.players}
    assert years["Lamar Jackson"] == "3"
    assert years["A Guy"] == "—"
    assert page.hidden == 0


def test_saved_seasons_match_the_career_board() -> None:
    titles, records = load_snapshot(_read("history_snapshot.json"))
    moves = load_moves_snapshot(_read("moves_snapshot.json"))
    seasons = load_players_snapshot(_read("players_snapshot.json"))
    active = active_people(finishes(titles))
    profiles = players_view(seasons, titles, records, moves, active)["profiles"]
    recaps = [
        recap
        for (year, _week), recap in load_recaps(_read("recap_snapshot.json")).items()
        if year == 2026 and recap is not None
    ]
    rows = {row.person: row for row in careers(records, finishes(titles), active)}
    page = team_page(
        records,
        person="Joe",
        active=active,
        year=2026,
        recaps=recaps,
        profiles=profiles,
        titles=titles,
    )
    career: CareerRow = rows["Joe"]
    assert page.career == career.record
    assert page.titles == f"{career.titles} titles"
    assert page.playoffs == f"{career.playoffs} playoffs"
    assert page.note == "2025"
    assert page.finished == ""
    assert page.players and page.hidden > 0
    assert any(
        row.years == "—"
        for row in team_page(
            records,
            person="Joe",
            active=active,
            year=2026,
            profiles=profiles,
            titles=titles,
            more=True,
        ).players
    )
    exported = team_export(
        records, active=active, year=2026, profiles=profiles, titles=titles, person="Joe"
    )
    assert exported["person"] == "Joe"
    assert exported["career"] == career.record
    assert "overall" in exported["rivals"]

    app = Flask(__name__, template_folder=os.path.join(ROOT, "templates"))
    with app.app_context():
        html = render_template("team.html", page=page)
    assert "Kryptonite" in html
    assert "Show all" in html
    assert "Against you" not in html
    assert 'id="personA"' in html
    assert 'id="personB"' in html
    assert ">Overall</option>" in html
    assert ">All games</option>" in html
    assert ">Eli</option>" in html
    assert html.count(">Joe</option>") == 1
    assert 'id="kindPick"' in html
    assert 'href="/badges?p=Joe"' in html
    assert "History is still loading" not in html
    assert 'id="overall"' in html
    assert 'id="pair"' in html
    assert 'id="teamLead"' in html
    assert "All rivals" not in html
    assert html.index('id="teamLead"') < html.index('id="overall"')
    assert html.index('id="overall"') < html.index('id="teamExtra"')
    assert html.index('id="personB"') < html.index("Head to head")
    if page.record:
        assert html.index(page.record) < html.index("Head to head")
    assert html.index("Head to head") < html.index("This season") or page.marks == ()
    assert "This season" in html or page.marks == ()
    assert html.index('href="/badges?p=Joe"') > html.index("Head to head")
    assert "Players" in html
    opened = team_page(
        records,
        person="Joe",
        active=active,
        year=2026,
        profiles=profiles,
        titles=titles,
        kind="losers",
        sort="position",
        more=True,
    )
    with app.app_context():
        full = render_template("team.html", page=opened)
    assert "Fewer" in full
    assert 'value="losers" selected' in full


def main() -> None:
    test_page_uses_the_live_line_and_keeps_last_season()
    test_unknown_person_opens_on_the_leader()
    test_recap_counts_and_a_dash_for_a_player_off_the_short_list()
    test_saved_seasons_match_the_career_board()
    print("team ok")


if __name__ == "__main__":
    main()
