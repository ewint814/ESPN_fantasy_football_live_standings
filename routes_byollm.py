"""BYOLLM downloads."""

from __future__ import annotations

import logging
from typing import Any, cast

from flask import Flask, Response, jsonify, redirect, render_template, request

from byollm import raw_season
from league_history import SEASONS

logger = logging.getLogger(__name__)


def register_byollm(app: Flask, tracker: Any) -> None:
    @app.route("/byollm")
    def byollm() -> str:
        first = min(season.year for season in SEASONS)
        return render_template(
            "byollm.html",
            people=tracker._export_people(),
            years=list(range(tracker.nfl_year, first - 1, -1)),
            first_year=first,
            nfl_year=tracker.nfl_year,
        )

    @app.route("/byollm/league.json")
    def byollm_league() -> Response:
        return cast(Response, tracker._export_response(None))

    @app.route("/byollm/team.json")
    def byollm_team() -> Any:
        person = request.args.get("person", "")
        if person not in tracker._export_people():
            return jsonify({"error": "Unknown manager."}), 404
        return tracker._export_response(person)

    @app.route("/byollm/raw")
    def byollm_raw_pick() -> Any:
        year = request.args.get("year", "")
        return redirect(f"/byollm/raw/{int(year)}.json" if year.isdigit() else "/byollm")

    @app.route("/byollm/raw/<int:year>.json")
    def byollm_raw(year: int) -> Any:
        first = min(season.year for season in SEASONS)
        if not first <= year <= tracker.nfl_year:
            return jsonify({"error": "No such season."}), 404
        if (
            not tracker.config.espn_league_id
            or not tracker.config.espn_s2
            or not tracker.config.espn_swid
        ):
            return jsonify({"error": "ESPN isn't connected."}), 503
        with tracker.raw_lock:
            league = (
                tracker._past_league(year) if year < tracker.nfl_year else tracker._recap_league()
            )
            if league is None:
                return jsonify(
                    {"error": "ESPN isn't answering right now. Try again in a minute."}
                ), 503
            try:
                data = raw_season(league.espn_request.league_get, year)
            except Exception as exc:
                logger.warning("Raw ESPN %s failed: %s", year, exc)
                return jsonify(
                    {"error": "ESPN isn't answering right now. Try again in a minute."}
                ), 503
        return tracker._download(data, f"espn_raw_{year}.json")
