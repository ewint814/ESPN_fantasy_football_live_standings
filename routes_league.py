"""History, rivals, and moves."""

from __future__ import annotations

import logging
from typing import Any

from flask import Flask, Response, jsonify, render_template, request

from espn_history import dump_snapshot
from league_history import finishes, season_views
from league_moves import dump_moves, moves_view
from league_rivals import BOX_SCORE_FIRST_YEAR, matchup_weeks, rivals_json, weeks_to_dict
from league_stats import stats_view
from league_streaks import SHOWN_STREAKS, streaks_board

logger = logging.getLogger(__name__)


def _page(tracker: Any, name: str, key: tuple[Any, ...], render: Any) -> str:
    cached = tracker.html_cache.get(name)
    if cached is not None and cached[0] == key:
        return str(cached[1])
    html = str(render())
    tracker.html_cache[name] = (key, html)
    return html


def _history_body(tracker: Any) -> str:
    league = tracker.league
    teams = (
        tuple(sorted(team.team_id for team in league.teams))
        if league is not None and getattr(league, "teams", None)
        else ()
    )
    key = (id(tracker.espn_records), id(tracker.espn_titles), teams, tracker.version)

    def render() -> str:
        final_places = finishes(tracker.espn_titles)
        active = tracker._active_owners(final_places)
        return str(
            render_template(
                "history.html",
                seasons=season_views(final_places),
                titles=tracker.espn_titles,
                stats=stats_view(tracker.espn_records, final_places, active),
                streaks=streaks_board(tracker.espn_records, active),
                shown_streaks=SHOWN_STREAKS,
                season_count=len(final_places),
            )
        )

    return _page(tracker, "history", key, render)


def _moves_body(tracker: Any) -> str:
    key = (
        id(tracker.espn_moves),
        id(tracker.espn_records),
        tracker.moves_loading,
        tracker.nfl_year,
        tracker.version,
    )

    def render() -> str:
        return str(
            render_template(
                "moves.html",
                view=moves_view(tracker.espn_moves, tracker.espn_records),
                loading=tracker.moves_loading,
                nfl_year=tracker.nfl_year,
            )
        )

    return _page(tracker, "moves", key, render)


def prime_pages(tracker: Any) -> None:
    """Build the heavy pages once, in the background, before a tap asks for them."""
    with tracker.app.app_context():
        _history_body(tracker)
        _moves_body(tracker)


def register_league(app: Flask, tracker: Any) -> None:
    @app.route("/history")
    def history() -> str:
        return _history_body(tracker)

    @app.route("/history/data.json")
    def history_data() -> Response:
        return Response(
            dump_snapshot(tracker.espn_titles, tracker.espn_records),
            mimetype="application/json",
        )

    @app.route("/rivals")
    def rivals() -> str:
        final_places = finishes(tracker.espn_titles)
        active = tracker._active_owners(final_places)
        return render_template(
            "rivals.html",
            data=rivals_json(tracker.espn_records),
            people=sorted(
                {team.person for record in tracker.espn_records.values() for team in record.teams},
                key=lambda person: (person not in active, person),
            ),
        )

    @app.route("/rivals/game.json")
    def rivals_game() -> Any:
        try:
            year = int(request.args.get("year", ""))
            team_a = int(request.args.get("a", ""))
            team_b = int(request.args.get("b", ""))
            meeting = int(request.args.get("n", "0") or 0)
        except ValueError:
            return jsonify({"error": "Bad game."}), 400
        kind = request.args.get("kind", "")
        label = request.args.get("label", "")
        if (
            year < BOX_SCORE_FIRST_YEAR
            or year >= tracker.nfl_year
            or year not in tracker.espn_records
        ):
            return jsonify({"weeks": []})
        league = tracker._past_league(year)
        if league is None:
            return jsonify({"error": "ESPN isn't answering right now. Try again in a minute."}), 503
        try:
            weeks = matchup_weeks(
                league.settings,
                lambda week: tracker._past_box_scores(league, year, week),
                kind,
                label,
                team_a,
                team_b,
                meeting,
            )
        except Exception as exc:
            logger.warning("Box score %s %s failed: %s", year, label, exc)
            return jsonify({"error": "ESPN isn't answering right now. Try again in a minute."}), 503
        return jsonify(weeks_to_dict(weeks))

    @app.route("/moves")
    def moves() -> str:
        return _moves_body(tracker)

    @app.route("/moves/data.json")
    def moves_data() -> Response:
        finished = {
            year: season for year, season in tracker.espn_moves.items() if year < tracker.nfl_year
        }
        return Response(dump_moves(finished), mimetype="application/json")
