"""Recap, pick-your-opponent weeks, and power rankings."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlencode

from flask import Flask, Response, jsonify, render_template, request

from espn_history import read_history
from league_history import champion
from league_marks import Marks, season_marks
from league_recap import (
    Recap,
    build_ranks,
    recap_table,
    recaps_from_record,
    season_counts,
    week_table_from_record,
)
from league_rules import rules_for
from pick_odds import (
    GOALS,
    PICKERS,
    SIMULATIONS,
    SOURCES,
    Settings,
    made_from_pairs,
    made_text,
    parse_made,
    pick_order,
)
from power_rankings import (
    BEST_RUNS,
    CALIBRATION,
    PICK_TEMPERATURE,
    WHAT_IF_RUNS,
    best_opponent,
    open_pick_weeks,
    what_if,
)
from power_rankings import SIMULATIONS as POWER_SIMULATIONS
from power_rankings import to_json as power_json

logger = logging.getLogger(__name__)


def _record_marks(tracker: Any, league: Any) -> Marks | None:
    """This season's records against the saved history. The live league fills the current year."""
    year = int(league.year)
    try:
        regular = int(league.settings.reg_season_count or 0) or 14
    except (AttributeError, TypeError, ValueError):
        regular = 14
    live = None
    try:
        _title, live = read_history(league.teams, year, None, regular)
    except Exception as exc:
        logger.warning("Record marks failed: %s", exc)
    book = dict(tracker.espn_records)
    if live is not None:
        book[year] = live
    if year not in book:
        return None
    return season_marks(book, year, regular)


def _what_if_payload(tracker: Any) -> dict[str, Any] | None:
    """The open pick week, in pick order, plus the latest odds the what-if compares against."""
    base = tracker._what_if_weeks()
    if not base or not tracker.power_views:
        return None
    latest = tracker.power_views[max(tracker.power_views)]
    year = tracker.power_key[0] if tracker.power_key else tracker.nfl_year
    rules = rules_for(year)
    return {
        **base,
        "rows": power_json({latest.week: latest})[0]["rows"],
        "byes": rules.byes > 0,
        "spot": bool(rules.points_seed and rules.playoff_teams == 6),
        "runs": WHAT_IF_RUNS,
    }


def _recap_years(tracker: Any) -> list[int]:
    years = set(getattr(tracker, "espn_records", {}))
    years.add(int(tracker.nfl_year))
    return sorted(years)


def _chosen_year(tracker: Any, years: list[int]) -> int:
    raw = request.args.get("year", "")
    try:
        year = int(raw) if raw else int(tracker.nfl_year)
    except ValueError:
        year = int(tracker.nfl_year)
    return year if year in years else int(tracker.nfl_year)


def _rank_records(tracker: Any) -> dict[int, Any]:
    """Finished seasons, plus this season while it is still off the history file.

    Career totals stay on finished seasons. This copy is only for the recap corner.
    """
    records = dict(getattr(tracker, "espn_records", {}))
    current = int(getattr(tracker, "nfl_year", 0) or 0)
    if not current or current in records:
        return records
    league = tracker._recap_league()
    if league is None:
        return records
    try:
        regular = int(getattr(league.settings, "reg_season_count", 0) or 0) or None
        record = read_history(list(league.teams), current, champion(current), regular)[1]
    except Exception as exc:
        logger.warning("Recap ranks skipped this season: %s", exc)
        return records
    if record is not None:
        records[current] = record
    return records


def _recap_ranks(tracker: Any, year: int, recaps: list[Recap]) -> Any:
    """Corner ranks for the cards on this page. Saved weeks fill a year the history file skips."""
    extras: dict[tuple[int, int], Recap] = {}
    for key, recap in getattr(tracker, "recaps", {}).items():
        if recap is not None:
            extras[(int(key[0]), int(key[1]))] = recap
    for recap in recaps:
        extras[(year, recap.week)] = recap
    return build_ranks(
        _rank_records(tracker),
        getattr(tracker, "espn_players", {}),
        extras,
    )


def _past_recap(tracker: Any, year: int, years: list[int]) -> str:
    record = tracker.espn_records[year]
    recaps = recaps_from_record(record, tracker.espn_players.get(year))
    if not recaps:
        return render_template(
            "recap.html",
            recap=None,
            weeks=[],
            week=0,
            year=year,
            years=years,
            message="No saved weeks for that season.",
        )
    weeks = [item.week for item in recaps]
    raw_week = request.args.get("week", "")
    season_on = raw_week == "season"
    try:
        week = int(raw_week)
    except ValueError:
        week = weeks[-1]
    if week not in weeks:
        week = weeks[-1]
    summary = next(item for item in recaps if item.week == week)
    return render_template(
        "recap.html",
        recap=summary,
        recaps=recaps,
        weeks=weeks,
        week=week,
        year=year,
        years=years,
        season_on=season_on,
        season=season_counts(recaps),
        record_marks=season_marks(dict(tracker.espn_records), year, max(weeks)),
        ranks=_recap_ranks(tracker, year, recaps),
        message="",
    )


def _week_payload(tracker: Any, year: int, week: int) -> dict[str, Any]:
    """Scores and games for one week. A saved week without rows is fetched once."""
    if week < 1:
        return {"ready": False, "week": week}
    if year == int(tracker.nfl_year):
        stored = tracker._stored_recap(week)
        if stored is not None and (stored.scores or stored.games):
            return recap_table(stored)
        league = tracker._recap_league()
        if stored is None or league is None:
            return {"ready": False, "week": week}
        try:
            fresh = tracker._compute_recap(league, week, force=False)
        except Exception as exc:
            logger.warning("Recap week %s failed: %s", week, exc)
            return {"ready": False, "week": week}
        if fresh is None or not (fresh.scores or fresh.games):
            return {"ready": False, "week": week}
        tracker._remember_recap((year, week), fresh)
        return recap_table(fresh)
    record = tracker.espn_records.get(year)
    if record is None:
        return {"ready": False, "week": week}
    return week_table_from_record(record, week)


def register_season(app: Flask, tracker: Any) -> None:
    @app.route("/recap")
    def recap() -> str:
        years = _recap_years(tracker)
        year = _chosen_year(tracker, years)
        if year != int(tracker.nfl_year) and year in tracker.espn_records:
            return _past_recap(tracker, year, years)
        league = tracker._recap_league()
        if league is None:
            return render_template(
                "recap.html",
                recap=None,
                weeks=[],
                week=0,
                year=year,
                years=years,
                message="ESPN isn't answering right now. Try again in a minute.",
            )
        try:
            weeks = tracker._finished_weeks(league)
            if not weeks:
                return render_template(
                    "recap.html",
                    recap=None,
                    weeks=[],
                    week=0,
                    year=year,
                    years=years,
                    message="No finished weeks yet this season.",
                )
            raw_week = request.args.get("week", "")
            season_on = raw_week == "season"
            try:
                week = int(raw_week)
            except ValueError:
                week = weeks[-1]
            if week not in weeks:
                week = weeks[-1]
            summary = tracker._week_recap(league, week)
            recaps = [
                summary if number == week else tracker._stored_recap(number) for number in weeks
            ]
            recaps = [item for item in recaps if item is not None]
        except Exception as exc:
            logger.warning("Recap failed: %s", exc)
            return render_template(
                "recap.html",
                recap=None,
                weeks=[],
                week=0,
                year=year,
                years=years,
                message="ESPN isn't answering right now. Try again in a minute.",
            )
        return render_template(
            "recap.html",
            recap=summary,
            recaps=recaps,
            weeks=weeks,
            week=week,
            year=year,
            years=years,
            season_on=season_on,
            season=season_counts(recaps),
            record_marks=_record_marks(tracker, league),
            ranks=_recap_ranks(tracker, year, recaps),
            message="" if summary or season_on else "No games that week.",
        )

    @app.route("/recap/week.json")
    def recap_week() -> Response:
        try:
            year = int(request.args.get("year", "") or 0)
            week = int(request.args.get("week", "") or 0)
        except ValueError:
            year, week = 0, 0
        payload = _week_payload(tracker, year, week)
        response = jsonify(payload)
        if payload.get("ready"):
            response.headers["Cache-Control"] = "private, max-age=60"
        else:
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.route("/picks")
    def picks() -> str:
        state = tracker._pick_state()
        if state is None:
            return render_template(
                "picks.html",
                board=None,
                what_if=_what_if_payload(tracker),
                message=(
                    "Picks are for weeks 12-14. Nothing to pick this week."
                    if tracker.league is not None
                    else "ESPN isn't answering right now. Try again in a minute."
                ),
            )
        order = pick_order(state.week, state.standings)
        if request.args.get("use") == "espn":
            made = made_from_pairs(order, state.espn_pairs)
        else:
            made = parse_made(request.args.get("made", ""))
        settings = Settings.read(
            request.args.get("src", ""),
            request.args.get("others", ""),
            request.args.get("goal", ""),
        )
        chaos = request.args.get("chaos") == "1"
        compare = request.args.get("view") == "compare"
        board = tracker._pick_board(state, made, settings, chaos, compare)
        current = {
            "made": made_text(board.made),
            "src": settings.source,
            "others": settings.picker,
            "goal": settings.goal,
            "chaos": "1" if chaos else "",
            "view": "compare" if compare else "",
        }

        def link(**changes: str) -> str:
            query = {key: value for key, value in {**current, **changes}.items() if value}
            return "/picks?" + urlencode(query) if query else "/picks"

        return render_template(
            "picks.html",
            board=board,
            teams={team.team_id: team for team in state.teams},
            standings=state.standings,
            made_text=made_text,
            link=link,
            sources=SOURCES,
            pickers=PICKERS,
            goals=GOALS,
            runs=SIMULATIONS,
            what_if=_what_if_payload(tracker),
        )

    @app.route("/power")
    def power() -> str:
        views = tracker.power_views
        message = ""
        if not views:
            message = tracker.power_error or "Crunching the numbers. Check back in a minute."
        year = tracker.power_key[0] if tracker.power_key else tracker.nfl_year
        rules = rules_for(year)
        return render_template(
            "power.html",
            weeks=power_json(views),
            year=year,
            byes=rules.byes > 0,
            spot=rules.points_seed and rules.playoff_teams == 6,
            building=tracker.power_building or not views,
            message=message,
            calibration=CALIBRATION,
            runs=POWER_SIMULATIONS,
            temperature=PICK_TEMPERATURE,
            live=power_json({tracker.power_live.week: tracker.power_live})[0]
            if getattr(tracker, "power_live", None) is not None
            else None,
        )

    @app.route("/power/whatif.json")
    def power_what_if() -> tuple[Response, int] | Response:
        season = tracker.power_season
        if season is None or not tracker.power_views:
            return jsonify({"error": "Still crunching. Try again in a minute."}), 503
        try:
            week = int(request.args.get("week", "0"))
            pairs = tuple(
                (int(home), int(away))
                for home, away in (
                    part.split("-") for part in request.args.get("pairs", "").split(",") if part
                )
            )
        except ValueError:
            return jsonify({"error": "Bad matchups"}), 400
        key = (tracker.power_key, week, tuple(sorted(tuple(sorted(pair)) for pair in pairs)))
        cached = tracker.power_what_ifs.get(key)
        if cached is None:
            try:
                odds = what_if(season, week, pairs, runs=WHAT_IF_RUNS)
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400
            cached = {
                "week": week,
                "odds": {
                    str(team): {
                        "playoffs": round(100 * chance.playoffs, 1),
                        "bye": round(100 * chance.bye, 1),
                        "title": round(100 * chance.title, 1),
                        "top_five": round(100 * chance.top_five, 1),
                        "points_spot": round(100 * chance.points_spot, 1),
                    }
                    for team, chance in odds.items()
                },
            }
            if len(tracker.power_what_ifs) >= 64:
                tracker.power_what_ifs.clear()
            tracker.power_what_ifs[key] = cached
        return jsonify(cached)

    @app.route("/power/best.json")
    def power_best() -> tuple[Response, int] | Response:
        season = tracker.power_season
        if season is None or not tracker.power_views:
            return jsonify({"error": "Still crunching. Try again in a minute."}), 503
        try:
            week = int(request.args.get("week", "0"))
            team = int(request.args.get("team", "0"))
        except ValueError:
            return jsonify({"error": "Bad team"}), 400
        if team not in season.teams:
            return jsonify({"error": "Bad team"}), 400
        if week not in open_pick_weeks(season):
            return jsonify({"error": "Bad week"}), 400
        latest = tracker.power_views[max(tracker.power_views)]
        row = next((item for item in latest.rows if item.team == team), None)
        if row is None:
            return jsonify({"error": "Bad team"}), 400
        key = (tracker.power_key, "best", week, team)
        cached = tracker.power_what_ifs.get(key)
        if cached is None:
            opponent, delta = best_opponent(
                season, week, team, row.odds.playoffs, runs=BEST_RUNS
            )
            cached = {
                "team": team,
                "opponent": opponent,
                "person": season.people[opponent],
                "delta": round(delta, 1),
            }
            if len(tracker.power_what_ifs) >= 64:
                tracker.power_what_ifs.clear()
            tracker.power_what_ifs[key] = cached
        return jsonify(cached)
