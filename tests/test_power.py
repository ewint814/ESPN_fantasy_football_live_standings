"""Power rankings: records, the model, simulated odds, exact clinch checks, and the page."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hashlib
import json
import random
import tempfile
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytz
from flask import Flask
from test_bracket import set_game, twelve_team_season

from clinch import Race, can_make, can_miss
from league_rules import rules_for
from power_rankings import (
    DEFAULT_LEAGUE_AVERAGE,
    ESPN_LATER_WEEKS,
    ESPN_NEXT_WEEK,
    PICK_TEMPERATURE,
    SHRINK_WEEKS,
    SPREAD_WIDEN,
    Odds,
    Season,
    _picks,
    _sacko,
    best_opponent,
    build,
    capture_snapshot,
    dump_power,
    explain_live,
    league_average,
    live_view,
    load_placeholders,
    load_power,
    model,
    open_pick_weeks,
    records,
    reusable_weeks,
    season_from_league,
    settle,
    simulate,
    snapshot_current,
    to_json,
    what_if,
    with_standings_live,
)

TEAMS = tuple(range(1, 13))


def schedule(weeks: int = 14) -> tuple[tuple[tuple[int, int], ...], ...]:
    """A round robin: every team plays once a week."""
    rotation = list(TEAMS)
    out = []
    for _ in range(weeks):
        out.append(tuple((rotation[i], rotation[-1 - i]) for i in range(6)))
        rotation = [rotation[0]] + [rotation[-1]] + rotation[1:-1]
    return tuple(out)


def season(played: int, year: int = 2026, projected: dict | None = None) -> Season:
    """Team 1 scores 180 a week, team 12 scores 70, the rest in between."""
    scores = tuple({team: 180.0 - 10 * (team - 1) for team in TEAMS} for _ in range(played))
    return Season(
        year=year,
        people={team: f"P{team}" for team in TEAMS},
        schedule=schedule(),
        scores=scores,
        projected=projected or {},
        set_weeks=played,
        league_average=125.0,
    )


def test_records_count_the_top_half_game() -> None:
    state = season(2)
    rules = rules_for(2026)
    record = records(state, rules, 2)
    # Team 1 has the top score twice: two head-to-head wins and two top-half wins.
    assert (record[1].wins, record[1].losses) == (4, 0)
    assert (record[12].wins, record[12].losses) == (0, 4)
    assert sum(r.wins for r in record.values()) == sum(r.losses for r in record.values()) == 24
    assert record[1].points_for == 360.0
    old = records(state, rules_for(2022), 2)
    assert (old[1].wins, old[1].losses) == (2, 0)
    tied = Season(2026, {1: "A", 2: "B"}, (((1, 2),),), ({1: 100.0, 2: 100.0},), set_weeks=1)
    both = records(tied, rules, 1)
    assert both[1].ties == both[2].ties == 1 and both[1].wins == both[2].wins == 1


def test_model_shrinks_and_blends_espn() -> None:
    fresh = model(season(0), 0)
    assert all(value == 125.0 for value in fresh.strength.values())
    played = model(season(4), 4)
    league = sum(180.0 - 10 * (team - 1) for team in TEAMS) / 12
    expected = (4 * 180.0 + SHRINK_WEEKS * league) / (4 + SHRINK_WEEKS)
    assert abs(played.strength[1] - expected) < 1e-9
    projected = {5: dict.fromkeys(TEAMS, 100.0)}
    blended = model(season(4, projected=projected), 4)
    strength = blended.strength[1]
    assert (
        abs(blended.means[5][1] - (ESPN_NEXT_WEEK * 100 + (1 - ESPN_NEXT_WEEK) * strength)) < 1e-9
    )
    assert (
        abs(blended.means[9][1] - (ESPN_LATER_WEEKS * 100 + (1 - ESPN_LATER_WEEKS) * strength))
        < 1e-9
    )
    assert blended.means[14] == blended.late
    uneven = Season(
        2026, {1: "A", 2: "B"}, (((1, 2),),) * 20, tuple({1: 90.0, 2: 110.0} for _ in range(15))
    )
    # Each score is off its shrunk strength by the same amount, widened.
    shrunk = (15 * 90.0 + SHRINK_WEEKS * 100.0) / (15 + SHRINK_WEEKS)
    assert abs(model(uneven, 15).spread - (shrunk - 90.0) * SPREAD_WIDEN) < 1e-9
    assert league_average(None) == DEFAULT_LEAGUE_AVERAGE
    record = SimpleNamespace(weeks=[SimpleNamespace(scores=((1, 100.0), (2, 140.0)))])
    assert league_average(record) == 120.0


def test_simulated_odds_add_up() -> None:
    state = season(8)
    fit = model(state, 8)
    odds = simulate(state, 8, fit, runs=400)
    assert abs(sum(o.playoffs for o in odds.values()) - 6) < 1e-9
    assert abs(sum(o.bye for o in odds.values()) - 2) < 1e-9
    assert abs(sum(o.title for o in odds.values()) - 1) < 1e-9
    assert odds[1].playoffs == 1 and odds[1].title > odds[6].title
    assert odds[12].playoffs < 0.05
    # The same draws every time.
    assert simulate(state, 8, fit, runs=400) == odds
    # Pinning a team's next score changes only what it should.
    low = simulate(state, 8, fit, runs=400, fixed={1: 0.0, 12: 300.0})
    assert low[1].title <= odds[1].title
    old = season(8, year=2020)
    old_odds = simulate(old, 8, model(old, 8), runs=200)
    assert abs(sum(o.playoffs for o in old_odds.values()) - 4) < 1e-9
    assert all(o.bye == 0 for o in old_odds.values())


def test_pick_weeks_are_simulated_until_set() -> None:
    state = season(11)
    fit = model(state, 11)
    open_weeks = simulate(state, 11, fit, runs=200)
    set_weeks = simulate(state, 11, fit, runs=200, known_through=14)
    assert abs(sum(o.playoffs for o in open_weeks.values()) - 6) < 1e-9
    assert abs(sum(o.playoffs for o in set_weeks.values()) - 6) < 1e-9
    # Picks entered on ESPN set those weeks, but only for the latest view.
    picked = replace(state, picked=frozenset({12, 13, 14}))
    assert simulate(picked, 11, fit, runs=200) == set_weeks
    earlier = model(state, 10)
    assert simulate(picked, 10, earlier, runs=200) == simulate(state, 10, earlier, runs=200)
    one = replace(state, picked=frozenset({13}))
    week_13 = {13: state.schedule[12]}
    assert simulate(one, 11, fit, runs=200) == simulate(state, 11, fit, runs=200, chosen=week_13)
    assert simulate(one, 11, fit, runs=200) != open_weeks


def test_picks_vary_toward_weaker_teams() -> None:
    teams = [1, 2, 3, 4]
    wins = [3.0, 2.0, 1.0, 0.0]
    points = [400.0, 300.0, 200.0, 100.0]
    # Team 4 is one temperature weaker than team 3, which is far weaker than team 2.
    weights = [0.0, 1e-9, 1.0, 2.718281828]
    draw = random.Random(1).random
    first = [_picks(12, teams, wins, points, weights, [], draw)[0] for _ in range(4000)]
    took_weakest = sum(1 for pair in first if pair == (0, 3)) / len(first)
    assert 0.68 < took_weakest < 0.78
    assert all(pair[0] == 0 and pair[1] in (2, 3) for pair in first)
    # Set matchups stay; the rest are picked from who's left.
    for _ in range(50):
        pairs = _picks(12, teams, wins, points, weights, [(0, 1)], draw)
        assert pairs[0] == (0, 1) and sorted(pairs[1]) == [2, 3]
    assert PICK_TEMPERATURE == 7.0


def test_what_if() -> None:
    state = season(11)
    assert open_pick_weeks(state) == [12, 13, 14]
    assert open_pick_weeks(replace(state, set_weeks=12, picked=frozenset({13}))) == [14]
    fit = model(state, 11)
    usual = simulate(state, 11, fit, runs=300)
    one = what_if(state, 12, ((1, 2),), runs=300)
    assert one != usual and abs(sum(o.playoffs for o in one.values()) - 6) < 1e-9
    whole = what_if(state, 12, state.schedule[11], runs=300)
    assert whole == simulate(state, 11, fit, runs=300, chosen={12: state.schedule[11]})
    for week, pairs in ((11, ((1, 2),)), (12, ((1, 2), (2, 3))), (12, ((1, 99),))):
        try:
            what_if(state, week, pairs, runs=10)
        except ValueError:
            continue
        raise AssertionError((week, pairs))


def playoff_season(played: int) -> Season:
    """Regular season as ``season``, then playoff weeks with the seeds locked."""
    base = season(14)
    # Seeds 1-6 are teams 1-6. Week 15: 3 plays 6, 4 plays 5. Seeds 1 and 2 sit.
    opening = ((3, 6), (4, 5), (7, 12), (8, 11), (9, 10))
    semis = ((1, 6), (2, 5), (7, 8), (9, 11))
    final = ((1, 2), (7, 9), (11, 12))
    games = (opening, semis, final)[: max(0, played - 14)]
    scores = list(base.scores)
    for week in range(14, played):
        row = {team: 100.0 for team in TEAMS}
        if week == 14:
            row[6] = 140.0
            row[3] = 80.0
            row[5] = 130.0
            row[4] = 90.0
        scores.append(row)
    return replace(base, scores=tuple(scores), playoff_games=games, set_weeks=played)


def test_playoff_weeks_lock_finished_games() -> None:
    after = playoff_season(15)
    assert records(after, rules_for(2026), 15) == records(after, rules_for(2026), 14)
    odds = simulate(after, 15, model(after, 15), runs=200)
    # Team 3 lost the first playoff game, so the title is gone. Team 6 is still alive.
    assert odds[3].title == 0
    assert odds[6].title > 0
    assert odds[1].playoffs == 1 and odds[12].playoffs == 0
    views = build(after, runs=40, exact=False)
    assert sorted(views) == list(range(16))
    bye = next(row for row in views[15].rows if row.team == 1)
    assert bye.game is None and bye.parts is not None
    lost = next(row for row in views[15].rows if row.team == 3)
    assert lost.game is not None and lost.game.opponent == 6
    assert views[15].rows[0].record == views[14].rows[0].record


def test_live_playoff_week_keeps_a_chance() -> None:
    state = playoff_season(14)
    projected = {15: {team: 120.0 if team == 6 else 100.0 for team in TEAMS}}
    projected[15][3] = 118.0
    opening = ((3, 6), (4, 5), (7, 12), (8, 11), (9, 10))
    state = replace(state, projected=projected, set_weeks=15, playoff_games=(opening,))
    finished = build(season(14), runs=20, exact=False)[14]
    live = live_view(state, finished, runs=800)
    assert live is not None and live.week == 15
    assert {row.team: row.record for row in live.rows} == {
        row.team: row.record for row in finished.rows
    }
    by_team = {row.team: row for row in live.rows}
    # Team 6 is projected to win, and team 3 can still win the game.
    assert by_team[3].odds.title > 0
    assert by_team[6].odds.title > 0
    assert not by_team[3].title_closed
    assert not by_team[6].title_closed
    fit = model(state, 14)
    full = simulate(state, 14, fit, runs=400, live=True)
    one = simulate(state, 14, fit, runs=400, live=True, live_teams=frozenset({3, 6}))
    # Locking only one live game is not the same as locking the whole playoff week.
    assert full[1].title != one[1].title
    explained = explain_live(state, finished, live, runs=200)
    bye = next(row for row in explained.rows if row.team == 1)
    assert bye.game is None and bye.parts is not None and bye.others is not None
    assert bye.parts[2].title == 0
    assert any(abs(effect.title) >= 0.1 for effect in bye.others)


def test_a_finished_playoff_game_closes_the_title() -> None:
    views = build(playoff_season(15), runs=40, exact=False)
    lost = next(row for row in views[15].rows if row.team == 3)
    alive = next(row for row in views[15].rows if row.team == 6)
    assert lost.title_closed and lost.odds.title == 0
    assert not alive.title_closed
    assert all(row.sacko_closed for row in views[15].rows if row.team <= 6)


def test_live_locks_a_game_whose_starters_are_done() -> None:
    state = playoff_season(14)
    projected = {15: {team: 150.0 if team == 6 else 90.0 for team in TEAMS}}
    opening = ((3, 6), (4, 5), (7, 12), (8, 11), (9, 10))
    scores = {team: 90.0 for team in TEAMS}
    scores[6] = 140.0
    scores[3] = 80.0
    state = replace(
        state,
        projected=projected,
        set_weeks=15,
        playoff_games=(opening,),
        live_score=scores,
        live_left=dict.fromkeys(TEAMS, 0.0),
        live_done=frozenset({3, 6}),
    )
    finished = build(season(14), runs=20, exact=False)[14]
    live = live_view(state, finished, runs=80)
    assert live is not None
    by_team = {row.team: row for row in live.rows}
    assert by_team[3].title_closed and by_team[3].odds.title == 0
    assert not by_team[6].title_closed


def test_standings_live_uses_the_saved_fetch() -> None:
    state = replace(season(11), set_weeks=11)
    rows = [
        {
            "team_id": team,
            "live_score": 40.0 + team,
            "projected_score": 100.0 + team,
            "live_done": team == 1,
        }
        for team in TEAMS
    ]
    live = with_standings_live(state, rows)
    assert live.set_weeks == 12
    assert live.projected[12][1] == 101.0
    assert live.live_score[1] == 41.0
    assert live.live_left[1] == 0.0
    assert live.live_done == frozenset({1})
    assert live.live_left[2] == 60.0
    assert with_standings_live(state, [{"team_name": "P1"}]) is state


def test_live_view_keeps_the_finished_record() -> None:
    projected = {12: {team: 200.0 if team == 12 else 80.0 for team in TEAMS}}
    state = replace(season(11, projected=projected), set_weeks=12)
    finished = build(season(11), runs=20, exact=False)[11]
    live = live_view(state, finished, runs=20)
    assert live is not None and live.week == 12
    assert {row.team: row.record for row in live.rows} == {
        row.team: row.record for row in finished.rows
    }
    assert all(row.playoffs_settled is None for row in live.rows)
    missing = replace(state, projected={12: {1: 100.0}})
    assert live_view(missing, finished, runs=20) is None
    assert live_view(season(11, projected=projected), finished, runs=20) is None
    live = live_view(state, finished, runs=20)
    assert live is not None
    game = next(row.game for row in live.rows if row.team == 1)
    assert game is not None and game.live and game.expected == 80.0
    explained = explain_live(state, finished, live, runs=40)
    row = next(item for item in explained.rows if item.team == 1)
    before = next(item for item in finished.rows if item.team == 1)
    assert row.parts is not None and row.game is not None
    assert row.parts[2].title == 0 and row.parts[2].sacko == 0
    total = sum(part.title for part in row.parts)
    assert abs(total - (row.odds.title - before.odds.title) * 100) < 0.2
    page = to_json({explained.week: explained})[0]["rows"][0]
    assert len(page["parts"][0]) == 6
    assert page["game"]["live"] is True


def test_best_opponent_is_someone_else() -> None:
    state = season(11)
    fit = model(state, 11)
    usual = simulate(state, 11, fit, runs=40)
    opponent, delta = best_opponent(state, 12, 1, usual[1].playoffs, runs=40)
    assert opponent in TEAMS and opponent != 1
    assert isinstance(delta, float)


def test_rest_of_season_only_for_the_latest_week() -> None:
    projected = {11: dict.fromkeys(TEAMS, 100.0), 12: dict.fromkeys(TEAMS, 100.0)}
    rest = {13: dict.fromkeys(TEAMS, 50.0), 14: dict.fromkeys(TEAMS, 50.0)}
    state = replace(season(11, projected=projected), rest=rest)
    latest = model(state, 11)
    strength = latest.strength[1]
    assert (
        abs(latest.means[12][1] - (ESPN_NEXT_WEEK * 100 + (1 - ESPN_NEXT_WEEK) * strength)) < 1e-9
    )
    assert (
        abs(latest.means[13][1] - (ESPN_LATER_WEEKS * 50 + (1 - ESPN_LATER_WEEKS) * strength))
        < 1e-9
    )
    earlier = model(state, 10)
    assert earlier == model(season(11, projected=projected), 10)


def race(wins: dict, points: dict, weeks: tuple, top_half: bool = False) -> Race:
    return Race(tuple(sorted(wins)), wins, points, weeks, top_half)


def test_clinch_checks() -> None:
    # Four teams, one week left, two spots by record.
    wins = {1: 5.0, 2: 3.0, 3: 2.0, 4: 1.0}
    points = {1: 600.0, 2: 500.0, 3: 450.0, 4: 400.0}
    week = (((1, 2), (3, 4)),)
    standing = race(wins, points, week)
    assert can_miss(standing, 1, 2, False) is False
    assert can_miss(standing, 2, 2, False) is True
    assert can_make(standing, 4, 2, False) is False
    assert can_make(standing, 3, 2, False) is True
    # Any matchups: team 3 can still catch team 2 on points.
    assert can_make(race(wins, points, (None,)), 3, 2, False) is True
    # The points spot: the most points in the league always gets in.
    assert can_make(standing, 4, 2, True) is True
    far = {1: 600.0, 2: 500.0, 3: 450.0, 4: 400.0 - 2000}
    assert can_make(race(wins, far, week), 4, 2, True) is False
    assert can_miss(race(wins, points, week), 1, 2, True) is False


def test_a_165_point_week_cannot_erase_a_200_point_lead() -> None:
    # Team 2 can take the record spot. Falling out of the points spot takes 200.
    wins = {1: 5.0, 2: 4.0, 3: 3.0, 4: 3.0}
    far = {1: 500.0, 2: 480.0, 3: 300.0, 4: 300.0}
    close = {1: 500.0, 2: 480.0, 3: 450.0, 4: 450.0}
    week = (((1, 2), (3, 4)),)
    standing = race(wins, far, week)
    assert can_miss(standing, 1, 1, True) is True
    assert can_miss(standing, 1, 1, True, spread=165) is False
    assert can_miss(race(wins, close, week), 1, 1, True, spread=165) is True


def test_settle_only_proves_what_is_certain() -> None:
    state = season(14)
    fit = model(state, 14)
    odds = simulate(state, 14, fit, runs=50)
    done = settle(state, 14, odds)
    assert done[1] == ("in", "in")
    assert done[12] == ("out", "out")
    assert sum(1 for playoffs, _bye in done.values() if playoffs == "in") == 6
    nothing_sure = {team: Odds(0.5, 0.2, 0.1) for team in TEAMS}
    assert all(value == (None, None) for value in settle(season(10), 10, nothing_sure).values())


def test_build_and_breakdown() -> None:
    state = season(3)
    seen: list[list[int]] = []
    views = build(state, runs=150, publish=lambda v: seen.append(sorted(v)), exact=False)
    assert sorted(views) == [0, 1, 2, 3]
    assert seen[0] == [3]
    latest = views[3]
    assert [row.rank for row in latest.rows] == list(range(1, 13))
    for row in latest.rows:
        assert row.parts is not None and row.game is not None
        before = next(r for r in views[2].rows if r.team == row.team)
        total = sum(part.playoffs for part in row.parts)
        assert abs(total - 100 * (row.odds.playoffs - before.odds.playoffs)) < 0.2
        title = sum(part.title for part in row.parts)
        assert abs(title - 100 * (row.odds.title - before.odds.title)) < 0.2
        sacko = sum(part.sacko for part in row.parts)
        assert abs(sacko - 100 * (row.odds.sacko - before.odds.sacko)) < 0.2
    assert views[0].rows[0].parts is None
    assert views[1].rows[0].parts is None
    for row in latest.rows:
        assert row.others is not None and len(row.others) == 5
        assert all(row.team not in (effect.home, effect.away) for effect in row.others)
    assert views[2].rows[0].others is None
    for view in views.values():
        assert abs(sum(row.odds.sacko for row in view.rows) - 1) < 1e-9
    kept = build(state, runs=150, exact=False, keep={0: views[0], 1: views[1]})
    assert kept[0] is views[0] and kept[1] is views[1]
    page = to_json(views)
    assert [week["week"] for week in page] == [0, 1, 2, 3]
    top = page[-1]["rows"][0]
    assert {"person", "title", "playoffs", "bye", "parts", "game", "playoffs_settled"} <= set(top)
    assert {"sacko", "others"} <= set(top)
    assert set(top["others"][0]) == {
        "teams",
        "scores",
        "playoffs",
        "title",
        "bye",
        "top_five",
        "points_spot",
        "sacko",
    }
    assert len(top["parts"][0]) == 6


def test_sacko_bracket() -> None:
    # The lower id always wins: losers 6, 5, 4. Six waits, 4 beats 5, then 5 beats 6.
    assert _sacko([1, 2, 3, 4, 5, 6], min) == 6
    # The higher id always wins: losers 1, 2, 3. Three waits, 2 beats 1, then 3 beats 1.
    assert _sacko([1, 2, 3, 4, 5, 6], max) == 1
    late = season(14)
    odds = simulate(late, 14, model(late, 14), runs=400)
    for row in odds.values():
        assert row.sacko == 0 or row.playoffs == 0


def test_sacko_leaves_other_odds_alone() -> None:
    # Fingerprint of these odds from before the Sacko was added. The losers' bracket has its
    # own random stream, so the playoff, bye, title, top-five, and 6th odds must not move.
    state = season(9)
    odds = simulate(state, 9, model(state, 9), runs=300)
    text = repr(
        sorted((t, o.playoffs, o.bye, o.title, o.top_five, o.points_spot) for t, o in odds.items())
    )
    assert (
        hashlib.sha256(text.encode()).hexdigest()
        == "90ff4774b3cd57a9d98f6e6078b10c8a3ab1e2188f06133f19ea0c5447da5908"
    )


def fake_league(played: int) -> SimpleNamespace:
    weeks = schedule()
    teams = {}
    for team in TEAMS:
        teams[team] = SimpleNamespace(
            team_id=team,
            team_name=f"Team {team}",
            scores=[180.0 - 10 * (team - 1)] * played + [0.0] * (14 - played),
        )
    for team in TEAMS:
        opponents = []
        for pairs in weeks:
            other = next(b if a == team else a for a, b in pairs if team in (a, b))
            opponents.append(teams[other])
        teams[team].schedule = opponents

    def boxes(week: int) -> list:
        return [
            SimpleNamespace(
                home_team=teams[a], away_team=teams[b], home_projected=110.0, away_projected=90.0
            )
            for a, b in weeks[week - 1]
        ]

    return SimpleNamespace(
        year=2026,
        teams=list(teams.values()),
        settings=SimpleNamespace(reg_season_count=14),
        box_scores=boxes,
    )


def test_playoff_byes_are_not_matchups() -> None:
    teams = twelve_team_season()
    set_game(teams, 2, (7, 12, 50, 40))
    league = SimpleNamespace(
        year=2024,
        teams=teams,
        settings=SimpleNamespace(reg_season_count=1),
    )

    def boxes(_week: int) -> list:
        return []

    state = season_from_league(league, lambda team: f"P{team.team_id}", 3, False, boxes, 100.0)
    assert (7, 12) not in state.playoff_games[1] and (12, 7) not in state.playoff_games[1]
    assert (1, 2) not in {tuple(sorted(pair)) for pair in state.playoff_games[0]}
    playing = {team for pair in state.playoff_games[1] for team in pair}
    assert playing == {1, 2, 3, 4, 8, 9, 10, 11}


def test_season_from_espn() -> None:
    league = fake_league(5)

    def person(team: SimpleNamespace) -> str:
        return f"P{team.team_id}"

    state = season_from_league(league, person, 5, True, league.box_scores, 123.0)
    assert state.played == 5 and state.set_weeks == 6
    assert state.schedule == tuple(tuple(sorted(tuple(sorted(p)) for p in w)) for w in schedule())
    assert state.scores[0][1] == 180.0
    assert sorted(state.projected) == [1, 2, 3, 4, 5, 6]
    assert state.league_average == 123.0
    quiet = season_from_league(league, person, 5, False, league.box_scores, 123.0)
    assert quiet.set_weeks == 5 and quiet.picked == frozenset()


def test_a_blank_schedule_week_uses_the_box_score() -> None:
    league = fake_league(2)
    for team in league.teams:
        team.scores[1] = 0.0

    def boxes(week: int) -> list[SimpleNamespace]:
        return [
            SimpleNamespace(
                home_team=next(team for team in league.teams if team.team_id == home),
                away_team=next(team for team in league.teams if team.team_id == away),
                home_projected=110.0,
                away_projected=90.0,
                home_score=100.0 + home,
                away_score=50.0 + away,
            )
            for home, away in schedule()[week - 1]
        ]

    state = season_from_league(league, lambda team: f"P{team.team_id}", 2, False, boxes, 100.0)
    assert state.scores[0][1] == 180.0
    assert state.scores[1][1] == 101.0
    assert all(row.ties == 0 for row in records(state, rules_for(2026), 2).values())


def test_picks_show_up_when_espn_changes_the_placeholder() -> None:
    league = fake_league(11)

    def person(team: SimpleNamespace) -> str:
        return f"P{team.team_id}"

    same = {13: schedule()[12], 14: schedule()[13]}
    path = os.path.join(tempfile.mkdtemp(), "placeholders.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"2026": {str(w): [[b, a] for a, b in p] for w, p in same.items()}}, handle)
    saved = load_placeholders(2026, path)
    assert load_placeholders(2025, path) == {} and load_placeholders(2026, path + "x") == {}
    waiting = season_from_league(league, person, 11, False, league.box_scores, 120.0, saved)
    assert waiting.picked == frozenset()
    moved = {**saved, 14: schedule()[0]}
    picked = season_from_league(league, person, 11, False, league.box_scores, 120.0, moved)
    assert picked.picked == frozenset({14}) and picked.set_weeks == 11
    # A different number of games (a partial ESPN read) isn't taken as picks.
    short = {13: saved[13] + ((13, 14),)}
    assert (
        season_from_league(league, person, 11, False, league.box_scores, 0, short).picked == set()
    )


def test_power_snapshot_reuses_unchanged_weeks() -> None:
    state = season(3)
    views = build(state, runs=40, exact=False)
    snap = capture_snapshot(state, views)
    assert snapshot_current(snap, state)
    text = dump_power(snap)
    loaded = load_power(text)
    assert dump_power(loaded) == text
    assert snapshot_current(loaded, state)
    assert to_json(loaded.views) == to_json(views)
    # A corrected score rebuilds that week and every week after it.
    corrected = replace(
        state, scores=(state.scores[0], {**state.scores[1], 1: 0.0}, state.scores[2])
    )
    assert set(reusable_weeks(loaded, corrected)) == {0, 1}
    # Picks, rest-of-season projections, and a started week rebuild only the latest week.
    picked = replace(state, picked=frozenset({14}))
    rested = replace(state, rest={6: dict.fromkeys(TEAMS, 110.0)})
    started = replace(state, set_weeks=4)
    for changed in (picked, rested, started):
        assert set(reusable_weeks(loaded, changed)) == {0, 1, 2}
        assert not snapshot_current(loaded, changed)
    # A new finished week rebuilds the week that used to be the latest.
    newer = replace(state, scores=state.scores + ({team: 100.0 for team in TEAMS},))
    assert set(reusable_weeks(loaded, newer)) == {0, 1, 2}
    renamed = replace(state, people={**state.people, 1: "Renamed"})
    kept = reusable_weeks(loaded, renamed)
    assert snapshot_current(loaded, renamed)
    assert next(row for row in kept[3].rows if row.team == 1).person == "Renamed"
    assert reusable_weeks(loaded, replace(state, league_average=90.0)) == {}
    assert reusable_weeks(loaded, replace(state, year=2020)) == {}
    # An older save only stored Title and Playoffs in Why it moved.
    narrow = json.loads(text)
    for row in narrow["views"][-1]["rows"]:
        if "parts" in row:
            row["parts"] = [part[:2] for part in row["parts"]]
    old = load_power(json.dumps(narrow))
    assert not old.views[3].wide_parts
    assert set(reusable_weeks(old, state)) == {0, 1, 2}
    try:
        load_power("{")
    except ValueError:
        return
    raise AssertionError("bad snapshot")


def test_power_page() -> None:
    from fantasy_tracker_realtime import FantasyTracker
    from visit_log import VisitLog

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    eastern = pytz.timezone("America/New_York")
    tracker = FantasyTracker.__new__(FantasyTracker)
    tracker.app = Flask(__name__, template_folder=os.path.join(root, "templates"))
    tracker.eastern = eastern
    tracker.version = "local"
    tracker.started_at = eastern.localize(datetime(2026, 12, 2, 6, 0))
    tracker.visit_log = VisitLog(os.path.join(tempfile.mkdtemp(), "visits.log"), eastern)
    tracker.nfl_year = 2026
    tracker.power_views = {}
    tracker.power_key = None
    tracker.power_season = None
    tracker.power_what_ifs = {}
    tracker.power_building = True
    tracker.power_error = ""
    tracker._setup_routes()
    client = tracker.app.test_client()
    waiting = client.get("/power").get_data(as_text=True)
    assert "Crunching the numbers" in waiting and 'http-equiv="refresh"' in waiting
    assert "schmacked-power" in waiting and "last rankings on this phone" in waiting
    tracker.power_views = build(season(2), runs=100, exact=False)
    tracker.power_key = (2026, 2, 2)
    tracker.power_building = False
    page = client.get("/power").get_data(as_text=True)
    assert "Schmacked Power" in page and "const WEEKS" in page and '"person": "P1"' in page
    assert "Title odds race, 2026" in page and 'id="race-playoffs"' in page
    assert 'id="race-bye"' in page and 'id="race-top-five"' in page and 'id="race-sacko"' in page
    assert '<th class="seed-col">Playoffs</th>' in page and "<th>Sacko</th>" in page
    assert "playoffWeek" in page and "Live chances for week" in page and "title_closed" in page
    assert "byWeek.get(liveOn && LIVE ? latest : current - 1)" in page
    assert 'id="live-since"' in page and "Live since" in page and "EventSource('/stream')" in page
    assert "whyFields" in page and "partValue" in page and "proj " in page
    assert "Strength is the average score with 22 weeks" in page
    assert "slice(0, 6)" not in page and "six teams on top" not in page and "Tap a week" in page
    assert "refresh" not in page.split("<body>")[0]
    assert "What if:" not in page
    assert client.get("/power/whatif.json?week=12&pairs=1-2").status_code == 503
    assert client.get("/power/best.json?week=12&team=1").status_code == 503

    tracker.power_season = season(11)
    tracker.power_views = build(tracker.power_season, runs=100, exact=False)
    tracker.power_key = (2026, 11, 11)
    page = client.get("/power").get_data(as_text=True)
    assert "What if:" not in page and "7 points weaker" in page
    assert "Schmacked Power Rankings" in page
    tracker.league = None
    tracker._pick_state = lambda: None
    picks = client.get("/picks").get_data(as_text=True)
    assert "What if: week 12 picks" in picks and "Running 4,000 seasons" in picks
    assert 'id="what-if"' in picks and 'href="/picks#what-if"' in picks
    import routes_season

    routes_season.WHAT_IF_RUNS = 80
    answer = client.get("/power/whatif.json?week=12&pairs=1-2,3-4")
    assert answer.status_code == 200
    odds = answer.get_json()["odds"]
    assert set(odds) == {str(team) for team in TEAMS}
    assert abs(sum(row["playoffs"] for row in odds.values()) - 600) < 1
    assert client.get("/power/whatif.json?week=12&pairs=1-2").get_json() != answer.get_json()
    assert client.get("/power/whatif.json?week=12&pairs=1-1").status_code == 400
    assert client.get("/power/whatif.json?week=9&pairs=1-2").status_code == 400
    assert client.get("/power/whatif.json?week=12&pairs=x").status_code == 400
    routes_season.BEST_RUNS = 30
    best = client.get("/power/best.json?week=12&team=1")
    assert best.status_code == 200
    found = best.get_json()
    assert found["opponent"] != 1 and found["person"] and "delta" in found
    assert client.get("/power/best.json?week=12&team=1").get_json() == found
    assert client.get("/power/best.json?week=9&team=1").status_code == 400
    for name in ("dashboard", "history", "moves", "picks", "recap", "team"):
        with open(os.path.join(root, "templates", f"{name}.html"), encoding="utf-8") as handle:
            html = handle.read()
        linked = 'href="/power"' in html or '{% include "_nav.html" %}' in html
        assert linked, name


def main() -> None:
    test_records_count_the_top_half_game()
    test_model_shrinks_and_blends_espn()
    test_simulated_odds_add_up()
    test_pick_weeks_are_simulated_until_set()
    test_picks_vary_toward_weaker_teams()
    test_what_if()
    test_playoff_weeks_lock_finished_games()
    test_live_playoff_week_keeps_a_chance()
    test_a_finished_playoff_game_closes_the_title()
    test_live_locks_a_game_whose_starters_are_done()
    test_standings_live_uses_the_saved_fetch()
    test_live_view_keeps_the_finished_record()
    test_best_opponent_is_someone_else()
    test_rest_of_season_only_for_the_latest_week()
    test_clinch_checks()
    test_a_165_point_week_cannot_erase_a_200_point_lead()
    test_settle_only_proves_what_is_certain()
    test_build_and_breakdown()
    test_sacko_bracket()
    test_sacko_leaves_other_odds_alone()
    test_playoff_byes_are_not_matchups()
    test_season_from_espn()
    test_a_blank_schedule_week_uses_the_box_score()
    test_picks_show_up_when_espn_changes_the_placeholder()
    test_power_snapshot_reuses_unchanged_weeks()
    test_power_page()
    print("power ok")


if __name__ == "__main__":
    main()
