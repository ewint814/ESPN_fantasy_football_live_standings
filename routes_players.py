"""Draft grades and player profiles."""

from __future__ import annotations

from typing import Any

from flask import Flask, Response, jsonify, render_template

from league_players import dump_players


def register_players(app: Flask, tracker: Any) -> None:
    @app.route("/drafts")
    def drafts() -> str:
        return render_template(
            "drafts.html",
            view=tracker._drafts_view(),
            loading=tracker.players_loading,
            nfl_year=tracker.nfl_year,
        )

    @app.route("/players")
    def players() -> str:
        view = tracker._players_view()
        return render_template(
            "players.html",
            players=view.get("players", []),
            people=sorted(view.get("profiles", {})),
            teams=view.get("teams", {}),
            years=sorted(year for year in tracker.espn_players if year < tracker.nfl_year),
            loading=tracker.players_loading,
        )

    @app.route("/players/profiles.json")
    def players_profiles() -> Response:
        return jsonify(tracker._players_view().get("profiles", {}))

    @app.route("/players/data.json")
    def players_data() -> Response:
        finished = {
            year: season for year, season in tracker.espn_players.items() if year < tracker.nfl_year
        }
        return Response(dump_players(finished), mimetype="application/json")
