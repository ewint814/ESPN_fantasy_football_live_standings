"""Rivals box scores and the weekly recap, with stand-ins for espn_api objects."""

import json
import os
import sys
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from espn_history import load_snapshot
from league_players import load_players_snapshot
from league_recap import (
    Recap,
    RecapBlunder,
    RecapCard,
    RecapMove,
    build_ranks,
    dump_recaps,
    load_recaps,
    rank_list,
    recap_table,
    recaps_from_record,
    season_counts,
    week_complete,
    week_recap,
    week_table_from_record,
)
from league_rivals import matchup_weeks, rivals_json
from league_stats import GameRecord, SeasonRecord, TeamRecord, WeekScores


def player(
    name: str,
    slot: str,
    points: float,
    position: str = "WR",
    eligible: list[str] | None = None,
    projected: float = 10.0,
    played: int = 100,
) -> Any:
    return SimpleNamespace(
        name=name,
        position=position,
        proTeam="GB",
        slot_position=slot,
        points=points,
        projected_points=projected,
        eligibleSlots=eligible or [position, "BE"],
        pro_opponent="CHI",
        game_date=None,
        on_bye_week=False,
        game_played=played,
    )


def box(home: int, away: int, home_lineup: list[Any], away_lineup: list[Any]) -> Any:
    def total(lineup: list[Any]) -> float:
        return sum(p.points for p in lineup if p.slot_position not in ("BE", "IR"))

    return SimpleNamespace(
        home_team=SimpleNamespace(team_id=home, team_name=f"T{home}"),
        away_team=SimpleNamespace(team_id=away, team_name=f"T{away}"),
        home_score=total(home_lineup),
        away_score=total(away_lineup),
        home_lineup=home_lineup,
        away_lineup=away_lineup,
    )


def test_rivals_json_lists_games_and_teams() -> None:
    record = SeasonRecord(
        2020,
        (
            TeamRecord(1, "Ones", "Ann", 1, 0, 0, 100.0),
            TeamRecord(2, "Twos", "Bob", 0, 1, 0, 90.0),
        ),
        (GameRecord("regular", "Week 1", 1, 2, 100.0, 90.0),),
        (),
    )
    data = json.loads(rivals_json({2020: record}))
    assert data["games"] == [[2020, "regular", "Week 1", 1, 2, 100.0, 90.0]]
    assert data["teams"]["2020"]["2"] == ["Twos", "Bob", "0-1"]


def test_two_week_game_reads_both_weeks_with_team_a_on_the_left() -> None:
    settings = SimpleNamespace(
        reg_season_count=13, matchup_periods={"13": [13], "14": [14], "15": [15, 16]}
    )
    weeks = {
        14: [box(1, 2, [player("A", "WR", 1)], [player("B", "WR", 2)])],
        15: [
            box(
                3,
                4,
                [player("C", "QB", 30, "QB"), player("D", "BE", 5)],
                [player("E", "QB", 20, "QB")],
            )
        ],
        16: [box(3, 4, [player("C", "QB", 10, "QB")], [player("E", "QB", 25, "QB")])],
    }
    asked: list[int] = []

    def boxes(week: int) -> list[Any]:
        asked.append(week)
        return weeks.get(week, [])

    out = matchup_weeks(settings, boxes, "winners", "Final (2 weeks)", 4, 3)
    assert [week.week for week in out] == [15, 16]
    assert (out[0].a_points, out[0].b_points) == (20, 30)
    assert out[0].starters[0].slot == "QB"
    assert out[0].starters[0].a.name == "E"
    assert out[0].bench[0].b.name == "D"
    assert 13 not in asked
    assert matchup_weeks(settings, boxes, "losers", "Sacko", 7, 8) == []
    split = SimpleNamespace(
        reg_season_count=14,
        matchup_periods={"15": [15], "16": [16], "17": [17]},
    )
    split_weeks = {
        16: [box(5, 6, [player("C", "QB", 30, "QB")], [player("E", "QB", 20, "QB")])],
        17: [box(5, 6, [player("C", "QB", 10, "QB")], [player("E", "QB", 25, "QB")])],
    }
    both = matchup_weeks(
        split, lambda week: split_weeks.get(week, []), "winners", "5th place (2 weeks)", 5, 6
    )
    assert [week.week for week in both] == [16, 17]
    assert (both[0].a_points, both[1].a_points) == (30, 10)


def test_second_meeting_in_one_postseason() -> None:
    settings = SimpleNamespace(reg_season_count=1, matchup_periods={"2": [2], "3": [3]})
    weeks = {
        2: [box(1, 2, [player("A", "WR", 1)], [player("B", "WR", 2)])],
        3: [box(2, 1, [player("C", "WR", 3)], [player("D", "WR", 4)])],
    }
    second = matchup_weeks(settings, lambda week: weeks[week], "losers", "9th place", 1, 2, 1)
    assert [week.week for week in second] == [3]
    assert second[0].starters[0].a.name == "D"


def test_recap_cards_and_legal_bench_blunder() -> None:
    kicker_on_bench = player("Kicker", "BE", 25, "K", ["K", "BE"])
    wr_on_bench = player("Bench WR", "BE", 20, "WR", ["WR", "RB/WR/TE", "BE"])
    boxes = [
        box(
            1,
            2,
            [player("Star", "RB", 40, "RB"), player("Dud", "WR", 2), kicker_on_bench, wr_on_bench],
            [player("Solid", "WR", 30)],
        ),
        box(3, 4, [player("Mid", "WR", 31)], [player("Low", "WR", 5)]),
    ]
    people = {1: "Ann", 2: "Bob", 3: "Cy", 4: "Di"}
    recap = week_recap(boxes, 5, 2025, 14, True, lambda team: people[team.team_id])
    assert recap is not None
    cards = {card.label: card for card in recap.cards}
    assert cards["Top score"].big == "Ann 42.0"
    assert cards["Low score"].big == "Di 5.0"
    assert cards["Blowout"].big == "Cy by 26.0"
    assert cards["Nail-biter"].big == "Ann by 12.0"
    assert cards["Player of the week"].big == "Star 40.0"
    blunder = cards["Bench blunder"]
    assert blunder.big == "Ann left 18.0 on the bench"
    assert "Bench WR (WR) scored 20.0" in blunder.small
    assert "Kicker" not in blunder.small
    assert "You needed 31.0 for the top-half win." in recap.summary
    assert len(recap.blunders) == 1
    assert recap.blunders[0].left == 18.0


def test_bench_blunder_lists_every_move_in_the_best_lineup() -> None:
    boxes = [
        box(
            1,
            2,
            [
                player("Dud", "WR", 2, "WR", ["WR", "RB/WR/TE", "BE"]),
                player("Slow", "RB", 3, "RB", ["RB", "RB/WR/TE", "BE"]),
                player("Fast WR", "BE", 20, "WR", ["WR", "RB/WR/TE", "BE"]),
                player("Fast RB", "BE", 15, "RB", ["RB", "RB/WR/TE", "BE"]),
            ],
            [player("Other", "WR", 10)],
        )
    ]
    recap = week_recap(boxes, 5, 2025, 14, True, lambda team: f"P{team.team_id}")
    assert recap is not None
    blunder = next(card for card in recap.cards if card.label == "Bench blunder")
    assert blunder.big == "P1 left 30.0 on the bench"
    lines = blunder.small.split("\n")
    assert lines[0].startswith("Fast WR (WR) scored 20.0")
    assert "Dud (WR)" in lines[0]
    assert lines[1].startswith("Fast RB (RB) scored 15.0")
    assert "Slow (RB)" in lines[1]
    gains = sum(move.bench_points - move.starter_points for move in recap.blunders[0].moves)
    assert round(gains, 2) == recap.blunders[0].left
    table = recap_table(recap)
    assert table["ready"] is True
    assert {row["who"]: row["score"] for row in table["scores"]} == {"P1": 5.0, "P2": 10.0}


def test_flex_slide_counts_the_player_who_sits() -> None:
    boxes = [
        box(
            1,
            2,
            [
                player("Slider", "RB", 10, "RB", ["RB", "RB/WR/TE", "BE"]),
                player("Sat", "RB/WR/TE", 1, "WR", ["WR", "RB/WR/TE", "BE"]),
                player("Bench RB", "BE", 20, "RB", ["RB", "BE"]),
            ],
            [player("Other", "WR", 4)],
        )
    ]
    recap = week_recap(boxes, 5, 2025, 14, True, lambda team: f"P{team.team_id}")
    assert recap is not None
    blunder = next(card for card in recap.cards if card.label == "Bench blunder")
    assert blunder.big == "P1 left 19.0 on the bench"
    assert "Bench RB (RB) scored 20.0" in blunder.small
    assert "Sat (WR)" in blunder.small
    gains = sum(move.bench_points - move.starter_points for move in recap.blunders[0].moves)
    assert round(gains, 2) == 19.0


def test_blunder_pairs_each_bench_player_with_his_own_position() -> None:
    boxes = [
        box(
            1,
            2,
            [
                player("Henry", "RB", 8.6, "RB", ["RB", "RB/WR/TE", "BE"]),
                player("Higgins", "WR", 7.6, "WR", ["WR", "RB/WR/TE", "BE"]),
                player("Bears", "D/ST", 2.0, "D/ST", ["D/ST", "BE"]),
                player("Stay", "QB", 10, "QB", ["QB", "BE"]),
                player("Pollard", "BE", 24.8, "RB", ["RB", "RB/WR/TE", "BE"]),
                player("Bryant", "BE", 17.9, "WR", ["WR", "RB/WR/TE", "BE"]),
                player("Bengals", "BE", 17.0, "D/ST", ["D/ST", "BE"]),
            ],
            [player("Other", "WR", 4)],
        )
    ]
    recap = week_recap(boxes, 14, 2026, 14, True, lambda team: f"P{team.team_id}")
    assert recap is not None
    blunder = next(card for card in recap.cards if card.label == "Bench blunder")
    assert blunder.big == "P1 left 41.5 on the bench"
    lines = blunder.small.split("\n")
    assert lines == [
        "Pollard (RB) scored 24.8 on the bench while Henry (RB) started and scored 8.6",
        "Bengals (D/ST) scored 17.0 on the bench while Bears (D/ST) started and scored 2.0",
        "Bryant (WR) scored 17.9 on the bench while Higgins (WR) started and scored 7.6",
    ]
    gains = sum(move.bench_points - move.starter_points for move in recap.blunders[0].moves)
    assert round(gains, 2) == 41.5


def test_saved_card_still_counts_when_the_full_list_is_missing() -> None:
    old = Recap(
        1,
        "",
        (RecapCard("Bench blunder", "Ann left 18.0 on the bench", "one swap", wide=True),),
    )
    counted = season_counts([old])
    assert counted.managers[0].person == "Ann"
    assert counted.managers[0].blunders == 1
    assert counted.managers[0].blunder_points == 18.0
    assert recap_table(old)["ready"] is False


def test_two_week_recap_scores_the_week_alone_and_old_years_skip_top_half() -> None:
    game = box(1, 2, [player("A", "WR", 10)], [player("B", "WR", 8)])
    game.home_score = 300.0
    recap = week_recap([game], 15, 2020, 13, False, lambda team: f"P{team.team_id}")
    assert recap is not None
    assert recap.cards[0].big == "P1 10.0"
    assert "top-half" not in recap.summary


def test_season_counts_add_up_the_weekly_cards() -> None:
    people = {1: "Ann", 2: "Bob", 3: "Cy", 4: "Di"}

    def names(team: Any) -> str:
        return str(people[team.team_id])

    first = week_recap(
        [
            box(
                1,
                2,
                [
                    player("Star", "RB", 40, "RB"),
                    player("Dud", "WR", 2),
                    player("Kicker", "BE", 25, "K", ["K", "BE"]),
                    player("Bench WR", "BE", 20, "WR", ["WR", "RB/WR/TE", "BE"]),
                ],
                [
                    player("Solid", "WR", 30),
                    player("Bench Bob", "BE", 31, "WR", ["WR", "BE"]),
                ],
            ),
            box(3, 4, [player("Mid", "WR", 31)], [player("Low", "WR", 5)]),
        ],
        5,
        2025,
        14,
        True,
        names,
    )
    second = week_recap(
        [
            box(1, 2, [player("Ace", "QB", 50, "QB")], [player("Bit", "WR", 20)]),
            box(3, 4, [player("Cat", "WR", 22)], [player("Dot", "WR", 21)]),
        ],
        6,
        2025,
        14,
        True,
        names,
    )
    assert first is not None and second is not None
    counted = season_counts([second, first])
    rows = {row.person: row for row in counted.managers}
    assert counted.managers[0].person == "Ann"
    assert rows["Ann"].top == 2
    assert rows["Ann"].blowout == 1
    assert rows["Cy"].blowout == 1
    assert rows["Ann"].closest == 1
    assert rows["Cy"].closest == 1
    assert rows["Ann"].potw == 2
    assert rows["Ann"].blunders == 1
    assert rows["Ann"].blunder_points == 18.0
    assert rows["Bob"].blunders == 1
    assert rows["Bob"].blunder_points == 1.0
    assert rows["Di"].low == 1
    assert rows["Bob"].low == 1
    players = {row.player: row for row in counted.players}
    assert players["Star"].times == 1
    assert players["Star"].scores[0].week == 5
    assert players["Star"].scores[0].points == 40.0
    assert players["Ace"].scores[0].week == 6
    assert players["Ace"].scores[0].points == 50.0
    assert [(row.week, row.person, row.points) for row in counted.highs] == [
        (6, "Ann", 50.0),
        (5, "Ann", 42.0),
    ]
    assert [(row.week, row.person, row.points) for row in counted.lows] == [
        (5, "Di", 5.0),
        (6, "Bob", 20.0),
    ]


def test_season_picker_sits_above_the_latest_week() -> None:
    from flask import Flask, render_template

    people = {1: "Ann", 2: "Bob", 3: "Cy", 4: "Di"}
    recap = week_recap(
        [box(1, 2, [player("Star", "RB", 40, "RB")], [player("Bit", "WR", 10)])],
        12,
        2026,
        14,
        True,
        lambda team: people[team.team_id],
    )
    assert recap is not None
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    app = Flask(__name__, template_folder=os.path.join(root, "templates"))
    with app.app_context():
        page = render_template(
            "recap.html",
            recaps=[recap],
            weeks=[12],
            week=12,
            season_on=False,
            season=season_counts([recap]),
            message="",
        )
        opened = render_template(
            "recap.html",
            recaps=[recap],
            weeks=[12],
            week=12,
            season_on=True,
            season=season_counts([recap]),
            message="",
        )
    select = page.split('id="recap-week"', 1)[1].split("</select>", 1)[0]
    assert select.find("Season recap") < select.find(">Week 12<")
    assert "Top scorer" in page and "Low scorer" in page
    records, blunders = page.split('class="season-place" data-place="blunders"', 1)
    assert "Top scorer" in records and "Blunder points" not in records
    assert "Blunder points" in blunders and "Top scorer" not in blunders
    assert 'data-place="blunders" hidden' in page
    assert '<select id="season-place"' in page
    assert ">Records</option>" in page and ">Blunders</option>" in page
    assert ">Records</button>" not in page
    assert "largest margin" not in page
    assert 'data-type="num"' in page
    assert "Week's biggest blowout" in page
    assert "Week's closest win" in page
    assert "Week 12 · 40.0 · Ann" in page
    assert 'data-list="high"' in page and ">High score</button>" in page
    assert 'data-list="low" hidden' in page and ">Low score</button>" in page
    assert 'data-list="player" hidden' in page
    assert "Highest score each week" not in page
    assert "Lowest score each week" not in page
    assert 'id="season-recap" hidden' in page
    assert 'id="season-recap" hidden' not in opened
    assert ">Season recap</h2>" in opened
    assert 'class="big week-raw"' in page
    assert 'data-kind="Low score"' in page


def test_playoff_weeks_are_recaps_and_stay_out_of_season_counts() -> None:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "history_snapshot.json"), encoding="utf-8") as handle:
        _titles, records = load_snapshot(handle.read())
    with open(os.path.join(root, "players_snapshot.json"), encoding="utf-8") as handle:
        players = load_players_snapshot(handle.read())
    early = recaps_from_record(records[2017], players.get(2017))
    assert [recap.week for recap in early] == list(range(1, 13))
    recaps = recaps_from_record(records[2025], players.get(2025))
    assert [recap.week for recap in recaps] == list(range(1, 18))
    first = next(recap for recap in recaps if recap.week == 15)
    assert first.summary.startswith("This was the first round of the playoffs.")
    assert any(card.label == "Player of the week" for card in first.cards)
    counted = season_counts(recaps, 14)
    assert counted.highs and all(row.week <= 14 for row in counted.highs)
    assert counted.lows and all(row.week <= 14 for row in counted.lows)
    assert all(score.week <= 14 for player in counted.players for score in player.scores)
    ranks = build_ranks(records, players, {(2025, 15): first})
    assert ranks is not None
    spot = ranks.spot(2025, 15, "Top score")
    assert spot is not None and spot.post_text and not spot.all_text
    regular = ranks.boards["high"]["regular"]["week"]["all"]
    assert all(row["key"] != "2025-15" for row in regular)
    listed = rank_list(ranks, "high", "postseason", "week", False)
    assert listed is not None and any(row["key"] == "2025-15" for row in listed["rows"])


def test_old_seasons_rebuild_from_scores_and_2018_lineups() -> None:
    teams = (
        TeamRecord(1, "A", "Ann", 1, 0, 0, 100.0),
        TeamRecord(2, "B", "Bob", 0, 1, 0, 80.0),
    )
    games = (GameRecord("regular", "Week 1", 1, 2, 100.0, 80.0),)
    weeks = (WeekScores(1, ((1, 100.0), (2, 80.0))),)
    early = recaps_from_record(SeasonRecord(2011, teams, games, weeks))
    assert early[0].cards[0].big.startswith("Ann 100.0")
    assert all(card.label != "Player of the week" for card in early[0].cards)
    assert "beating ESPN" not in early[0].summary
    players = SimpleNamespace(
        players=((9, "Star", "RB"), (8, "Backup", "RB"), (7, "Kicker", "K")),
        weeks=(
            (1, 1, 9, "RB", 40.0),
            (1, 1, 8, "BE", 55.0),
            (1, 1, 7, "BE", 90.0),
        ),
        slots=(("RB", 1), ("K", 1), ("BE", 2)),
    )
    later = recaps_from_record(SeasonRecord(2018, teams, games, weeks), players)
    potw = [card for card in later[0].cards if card.label == "Player of the week"]
    assert len(potw) == 1 and potw[0].big.startswith("Star 40.0")
    blunder = [card for card in later[0].cards if card.label == "Bench blunder"]
    assert len(blunder) == 1 and blunder[0].big == "Ann left 15.0 on the bench"
    assert "Backup (RB) scored 55.0" in blunder[0].small
    assert "Kicker" not in blunder[0].small


def _two_team_year(year: int, high: float, low: float) -> SeasonRecord:
    teams = (
        TeamRecord(1, "A", "Ann", 1, 0, 0, high),
        TeamRecord(2, "B", "Bob", 0, 1, 0, low),
    )
    games = (GameRecord("regular", "Week 1", 1, 2, high, low),)
    weeks = (WeekScores(1, ((1, high), (2, low))),)
    return SeasonRecord(year, teams, games, weeks)


def test_past_week_table_comes_from_the_saved_scores() -> None:
    record = _two_team_year(2018, 100, 40)
    table = week_table_from_record(record, 1)
    assert table["ready"] is True
    assert table["scores"] == [{"who": "Ann", "score": 100.0}, {"who": "Bob", "score": 40.0}]
    assert table["games"][0]["win"] == "Ann"
    assert table["games"][0]["margin"] == 60.0
    assert week_table_from_record(record, 2)["ready"] is False


def _with_playoff(year: int, high: float, low: float, extra: tuple[GameRecord, ...]) -> SeasonRecord:
    base = _two_team_year(year, high, low)
    return SeasonRecord(year, base.teams, base.games + extra, base.weeks)


def test_corner_rank_uses_every_regular_week_and_since_2018() -> None:
    ranks = build_ranks({2011: _two_team_year(2011, 100, 40), 2018: _two_team_year(2018, 150, 90)}, {}, {})
    assert ranks is not None
    later = ranks.spot(2018, 1, "Top score")
    early = ranks.spot(2011, 1, "Top score")
    assert later is not None and later.all_text == "1/2" and later.since_text == "1/1"
    assert early is not None and early.all_text == "2/2" and early.since_text == ""
    assert ranks.spot(2011, 1, "Bench blunder") is None
    low = ranks.spot(2011, 1, "Low score")
    assert low is not None and low.all_text == "1/2"


def test_saved_week_12_matches_the_corner() -> None:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "history_snapshot.json"), encoding="utf-8") as handle:
        _titles, records = load_snapshot(handle.read())
    with open(os.path.join(root, "players_snapshot.json"), encoding="utf-8") as handle:
        players = load_players_snapshot(handle.read())
    with open(os.path.join(root, "recap_snapshot.json"), encoding="utf-8") as handle:
        saved = load_recaps(handle.read())
    ranks = build_ranks(records, players, saved)
    assert ranks is not None
    high = ranks.spot(2026, 12, "Top score")
    blowout = ranks.spot(2026, 12, "Blowout")
    player_rank = ranks.spot(2026, 12, "Player of the week")
    assert high is not None and high.all_text == "68/204" and high.since_text == "49/120"
    assert blowout is not None and blowout.all_text == "73/204"
    assert player_rank is not None and player_rank.all_text == "14/120"


def test_fifth_place_weeks_stay_out_of_playoff_ranks() -> None:
    teams = (
        TeamRecord(1, "A", "Ann", 1, 0, 0, 100.0),
        TeamRecord(2, "B", "Bob", 0, 1, 0, 40.0),
        TeamRecord(3, "C", "Cy", 1, 0, 0, 90.0),
        TeamRecord(4, "D", "Di", 0, 1, 0, 50.0),
    )
    games = (
        GameRecord("regular", "Week 1", 1, 2, 100.0, 40.0),
        GameRecord("regular", "Week 1", 3, 4, 90.0, 50.0),
        GameRecord("winners", "Round 1", 1, 2, 110.0, 95.0),
        GameRecord("winners", "5th place week 16", 3, 4, 80.0, 60.0),
        GameRecord("winners", "5th place (2 weeks)", 3, 4, 150.0, 140.0),
    )
    weeks = (WeekScores(1, ((1, 100.0), (2, 40.0), (3, 90.0), (4, 50.0))),)
    players = SimpleNamespace(
        players=((11, "Ace", "WR"),),
        weeks=(
            (1, 1, 11, "WR", 55.0),
            (15, 1, 11, "WR", 110.0),
            (15, 2, 11, "WR", 95.0),
            (16, 3, 11, "WR", 80.0),
            (16, 4, 11, "WR", 60.0),
        ),
        slots=(("WR", 1),),
    )
    ranks = build_ranks({2024: SeasonRecord(2024, teams, games, weeks)}, {2024: players}, {})
    assert ranks is not None
    lows = ranks.boards["low"]["playoffs"]["week"]["all"]
    assert all(row["key"] != "2024-16" for row in lows)
    listed = ranks.boards["high"]["playoffs"]["every"]["all"]
    assert all(row["value"] not in (80.0, 60.0, 150.0, 140.0) for row in listed)
    assert any(row["key"] == "2024-15" for row in listed)
    recaps = recaps_from_record(SeasonRecord(2024, teams, games, weeks), players)
    week = next(recap for recap in recaps if recap.week == 16)
    assert any(game.win_score == 80.0 or game.lose_score == 80.0 for game in week.games)


def test_two_week_playoff_never_counts_as_one_score() -> None:
    """A combined playoff round stays out. A one-week playoff game counts."""
    combined = GameRecord("winners", "Final (2 weeks)", 1, 2, 300.0, 200.0)
    one_week = GameRecord("losers", "Round 1", 1, 2, 80.0, 70.0)
    early_round = GameRecord("winners", "Week 13", 1, 2, 318.0, 262.0)
    ranks = build_ranks(
        {
            2011: _with_playoff(2011, 100, 40, (early_round,)),
            2018: _with_playoff(2018, 150, 90, (combined, one_week)),
        },
        {},
        {},
    )
    assert ranks is not None
    later = ranks.spot(2018, 1, "Top score")
    assert later is not None
    assert later.all_text == "1/2" and later.since_text == "1/1"
    assert later.every_text == "1/4" and later.every_since_text == "1/2"
    assert later.playoff_text == "1/3" and later.playoff_since_text == "1/2"
    assert later.playoff_every_text == "1/6" and later.playoff_every_since_text == "1/4"
    assert later.who == "Ann" and later.value == 150.0
    blowout = ranks.spot(2018, 1, "Blowout")
    assert blowout is not None and blowout.all_text == "1/2"
    assert blowout.playoff_text == "1/3"
    assert blowout.every_text == "1/2" and blowout.playoff_every_text == "1/3"
    early = ranks.spot(2011, 1, "Top score")
    assert early is not None and early.all_text == "2/2" and early.playoff_text == "2/3"
    assert early.every_text == "2/4" and early.playoff_every_text == "2/6"
    listed = ranks.boards["high"]["playoffs"]["every"]["all"]
    assert all(row["value"] not in (300.0, 200.0, 318.0, 262.0) for row in listed)
    assert {row["value"] for row in listed} >= {150.0, 90.0, 80.0, 70.0, 100.0, 40.0}


def test_one_week_playoff_uses_the_week_the_lineups_add_up_to() -> None:
    """Semifinal and losers Round 2 are one week when the starter sums match."""
    teams = (
        TeamRecord(1, "A", "Ann", 1, 0, 0, 100.0),
        TeamRecord(2, "B", "Bob", 0, 1, 0, 40.0),
        TeamRecord(3, "C", "Cy", 1, 0, 0, 90.0),
        TeamRecord(4, "D", "Di", 0, 1, 0, 50.0),
    )
    games = (
        GameRecord("regular", "Week 1", 1, 2, 100.0, 40.0),
        GameRecord("regular", "Week 1", 3, 4, 90.0, 50.0),
        GameRecord("winners", "Semifinal", 1, 2, 90.0, 80.0),
        GameRecord("losers", "Round 2", 3, 4, 70.0, 60.0),
        GameRecord("winners", "Final (2 weeks)", 1, 3, 300.0, 250.0),
    )
    weeks = (WeekScores(1, ((1, 100.0), (2, 40.0), (3, 90.0), (4, 50.0))),)
    players = SimpleNamespace(
        players=((11, "Ace", "WR"), (12, "Bench", "WR")),
        weeks=(
            (1, 1, 11, "WR", 55.0),
            (1, 1, 12, "BE", 99.0),
            (15, 1, 11, "WR", 90.0),
            (15, 2, 11, "WR", 80.0),
            (15, 3, 11, "WR", 70.0),
            (15, 4, 11, "WR", 60.0),
            (16, 1, 11, "WR", 180.0),
            (16, 3, 11, "WR", 170.0),
        ),
        slots=(("WR", 1), ("BE", 1)),
    )
    ranks = build_ranks({2021: SeasonRecord(2021, teams, games, weeks)}, {2021: players}, {})
    assert ranks is not None
    top = ranks.spot(2021, 1, "Top score")
    assert top is not None and top.all_text == "1/1" and top.every_text == "1/4"
    assert top.playoff_text == "1/2" and top.playoff_every_text == "1/8"
    player_rank = ranks.spot(2021, 1, "Player of the week")
    assert player_rank is not None and player_rank.all_text == "1/1"
    assert player_rank.every_text == "1/1"
    assert player_rank.playoff_text == "2/2" and player_rank.playoff_every_text == "5/5"
    starters = ranks.boards["player"]["playoffs"]["every"]["all"]
    assert all(row["value"] != 180.0 for row in starters)
    assert {row["value"] for row in starters} == {55.0, 90.0, 80.0, 70.0, 60.0}
    highs = ranks.boards["high"]["playoffs"]["week"]["all"]
    assert len(highs) == 2
    assert {row["key"] for row in highs} == {"2021-1", "2021-15"}


def test_cards_only_week_keeps_the_other_scores() -> None:
    recap = Recap(1, "", (RecapCard("Top score", "Ann 149.5", "over Bob"),))
    ranks = build_ranks({2018: _two_team_year(2018, 150, 90)}, {}, {(2018, 1): recap})
    assert ranks is not None
    top = ranks.spot(2018, 1, "Top score")
    assert top is not None and top.all_text == "1/1" and top.every_text == "1/2"
    assert top.value == 149.5
    scores = {row["value"] for row in ranks.boards["high"]["regular"]["every"]["all"]}
    assert scores == {149.5, 90.0}


def test_rank_switches_render_next_to_since() -> None:
    from flask import Flask, render_template

    ranks = build_ranks({2018: _two_team_year(2018, 150, 90)}, {}, {})
    assert ranks is not None
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    app = Flask(__name__, template_folder=os.path.join(root, "templates"))
    recap = Recap(1, "", (RecapCard("Top score", "Ann 150.0", "over Bob"),))
    with app.app_context():
        page = render_template(
            "recap.html",
            recaps=[recap],
            weeks=[1],
            week=1,
            year=2018,
            season_on=False,
            ranks=ranks,
            message="",
        )
    assert 'class="rank-sentence"' in page
    assert "Ranks count" in page and "since 2011" in page
    assert "(the start of the league)" in page
    assert "the regular season" in page and "each week's winner" in page
    assert "Show since 2018" not in page and ">All time<" not in page
    assert 'data-every-all="1/2"' in page
    assert 'data-playoff-all="1/1"' in page
    assert 'id="rank-boards"' not in page
    assert "/recap/ranks.json" in page
    listed = rank_list(ranks, "high", "regular", "every", False)
    assert listed is not None and listed["title"] == "Every team score"
    assert [row["value"] for row in listed["rows"]] == [150.0, 90.0]


def test_bench_blunder_card_is_two_rows() -> None:
    from flask import Flask, render_template

    move = RecapMove("Tony Pollard", "RB", 24.8, "Derrick Henry", "RB", 8.6)
    other = RecapMove("Pat Bryant", "WR", 17.9, "Tee Higgins", "WR", 7.6)
    card = RecapCard("Bench blunder", "Yoni left 26.5 on the bench", "old sentence", wide=True)
    recap = Recap(
        1,
        "",
        (card,),
        (
            RecapBlunder("Someone", 1.0, (other,)),
            RecapBlunder("Yoni", 26.5, (move, other)),
        ),
    )
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    app = Flask(__name__, template_folder=os.path.join(root, "templates"))
    with app.app_context():
        page = render_template(
            "recap.html",
            recaps=[recap],
            weeks=[1],
            week=1,
            year=2026,
            season_on=False,
            message="",
        )
    assert '<details class="blunder-fold">' in page and "<details class=\"blunder-fold\" open" not in page
    assert "Tony Pollard" in page and "Derrick Henry" in page
    assert "left 16.2" in page and "left 10.3" in page
    assert "old sentence" not in page
    assert "scored 24.8 on the bench" not in page
    saved = RecapCard(
        "Bench blunder",
        "Yossi left 38.4 on the bench",
        "Dallas Goedert (TE) scored 23.7 on the bench while Colston Loveland (TE) started and scored 0.0\n"
        "Bengals D/ST (D/ST) scored 17.0 on the bench while Bears D/ST (D/ST) started and scored 2.0",
        wide=True,
    )
    moves = saved.parsed_moves()
    assert moves[0].bench == "Dallas Goedert" and moves[0].starter_points == 0.0
    assert moves[1].bench == "Bengals D/ST" and moves[1].starter == "Bears D/ST"
    assert moves[0].line() in saved.small
    with app.app_context():
        saved_page = render_template(
            "recap.html",
            recaps=[Recap(1, "", (saved,))],
            weeks=[1],
            week=1,
            year=2026,
            season_on=False,
            message="",
        )
    assert "left 23.7" in saved_page and "left 15.0" in saved_page
    assert "scored 23.7 on the bench" not in saved_page


def test_rank_list_route_reuses_the_built_lists() -> None:
    from flask import Flask

    import routes_season

    record = _two_team_year(2018, 150, 90)
    tracker = SimpleNamespace(
        espn_records={2018: record},
        espn_players={},
        recaps={},
        nfl_year=2018,
        players_version=0,
        recap_ranks=None,
    )
    app = Flask(__name__)
    routes_season.register_season(app, tracker)
    client = app.test_client()
    calls = {"n": 0}
    original = routes_season.build_ranks

    def wrapped(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        return original(*args, **kwargs)

    routes_season.build_ranks = wrapped
    try:
        first = client.get("/recap/ranks.json?kind=high&scope=regular&grain=week&since=0")
        second = client.get("/recap/ranks.json?kind=high&scope=regular&grain=every&since=1")
        missing = client.get("/recap/ranks.json?kind=nope&scope=regular&grain=week&since=0")
        bad_since = client.get("/recap/ranks.json?kind=high&scope=regular&grain=week&since=2")
    finally:
        routes_season.build_ranks = original
    assert first.status_code == 200 and calls["n"] == 1
    body = first.get_json()
    assert body["title"] == "Highest score each week"
    assert [row["who"] for row in body["rows"]] == ["Ann"]
    assert second.status_code == 200 and calls["n"] == 1
    assert second.get_json()["title"] == "Every team score"
    assert missing.status_code == 400
    assert bad_since.status_code == 400


def test_recap_snapshot_round_trip() -> None:
    lineup = [player("A", "WR", 10), player("Bench", "BE", 30)]
    other = [player("B", "WR", 4)]
    recap = week_recap([box(1, 2, lineup, other)], 3, 2026, 14, True, lambda team: f"P{team.team_id}")
    assert recap is not None
    text = dump_recaps({(2026, 3): recap})
    assert load_recaps(text) == {(2026, 3): recap}


def test_week_complete_waits_for_live_starters() -> None:
    done = box(1, 2, [player("A", "WR", 1)], [player("B", "WR", 1, played=0)])
    assert not week_complete([done])
    done.away_lineup[0].on_bye_week = True
    assert week_complete([done])


def test_playoff_bye_is_left_out_of_the_week() -> None:
    boxes = [
        box(1, 2, [player("Star", "WR", 40)], [player("Other", "WR", 10)]),
        box(7, 12, [player("Bye high", "WR", 99)], [player("Bye low", "WR", 1, played=0)]),
    ]
    recap = week_recap(boxes, 16, 2026, 14, True, lambda team: f"P{team.team_id}", {7, 12})
    assert recap is not None
    assert {item.person for item in recap.scores} == {"P1", "P2"}
    assert all({game.win, game.lose} != {"P7", "P12"} for game in recap.games)
    assert recap.cards[0].big == "P1 40.0"
    assert not week_complete(boxes)
    assert week_complete(boxes, {7, 12})


def main() -> None:
    test_rivals_json_lists_games_and_teams()
    test_two_week_game_reads_both_weeks_with_team_a_on_the_left()
    test_second_meeting_in_one_postseason()
    test_recap_cards_and_legal_bench_blunder()
    test_bench_blunder_lists_every_move_in_the_best_lineup()
    test_blunder_pairs_each_bench_player_with_his_own_position()
    test_flex_slide_counts_the_player_who_sits()
    test_saved_card_still_counts_when_the_full_list_is_missing()
    test_past_week_table_comes_from_the_saved_scores()
    test_season_counts_add_up_the_weekly_cards()
    test_season_picker_sits_above_the_latest_week()
    test_corner_rank_uses_every_regular_week_and_since_2018()
    test_fifth_place_weeks_stay_out_of_playoff_ranks()
    test_two_week_playoff_never_counts_as_one_score()
    test_one_week_playoff_uses_the_week_the_lineups_add_up_to()
    test_cards_only_week_keeps_the_other_scores()
    test_rank_switches_render_next_to_since()
    test_bench_blunder_card_is_two_rows()
    test_rank_list_route_reuses_the_built_lists()
    test_saved_week_12_matches_the_corner()
    test_playoff_weeks_are_recaps_and_stay_out_of_season_counts()
    test_old_seasons_rebuild_from_scores_and_2018_lineups()
    test_two_week_recap_scores_the_week_alone_and_old_years_skip_top_half()
    test_recap_snapshot_round_trip()
    test_week_complete_waits_for_live_starters()
    test_playoff_bye_is_left_out_of_the_week()
    print("rivals and recap ok")


if __name__ == "__main__":
    main()
