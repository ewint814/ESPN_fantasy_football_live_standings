"""History, rivals, and moves."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlencode

from flask import Flask, Response, jsonify, redirect, render_template, request

from espn_history import _person, dump_snapshot
from league_badges import BadgeStatus, badge_board, finish_chart
from league_history import finishes, season_views
from league_moves import dump_moves, moves_view
from league_rivals import BOX_SCORE_FIRST_YEAR, matchup_weeks, rivals_json, weeks_to_dict
from league_stats import KRYPTONITE_MIN_GAMES, stats_view
from league_streaks import SHOWN_STREAKS, streaks_board
from league_team import live_from_teams, people_by_standings, team_page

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


def _badges_body(tracker: Any, person: str, show_locked: bool) -> str:
    key = (id(tracker.espn_records), id(tracker.espn_titles), person, show_locked, tracker.version)

    def render() -> str:
        board = badge_board(tracker.espn_records, finishes(tracker.espn_titles))
        shelf = board.shelf_for(person) if person else None
        if shelf is None and board.shelves:
            shelf = board.shelves[0]
        groups: list[tuple[str, tuple[BadgeStatus, ...]]] = []
        if shelf is not None:
            for name in ("Tiered", "Special", "Hall of shame"):
                rows = tuple(
                    status
                    for status in shelf.badges
                    if status.badge.group == name and (show_locked or status.earned)
                )
                if rows:
                    groups.append((name, rows))
        return str(
            render_template(
                "badges.html",
                board=board,
                shelf=shelf,
                groups=groups,
                show_locked=show_locked,
                chart=finish_chart(shelf) if shelf is not None else "",
            )
        )

    return _page(tracker, f"badges:{person}:{int(show_locked)}", key, render)


def prime_pages(tracker: Any) -> None:
    """Build the heavy pages once, in the background, before a tap asks for them."""
    with tracker.app.app_context():
        _history_body(tracker)
        _moves_body(tracker)
        _badges_body(tracker, "", False)


def register_league(app: Flask, tracker: Any) -> None:
    @app.route("/history")
    def history() -> str:
        return _history_body(tracker)

    def _team_body() -> str:
        league = tracker.league
        clubs = getattr(league, "teams", None) if league is not None else None
        year = int(tracker.nfl_year)
        with tracker.recap_lock:
            recaps = [
                recap
                for (season, _week), recap in tracker.recaps.items()
                if season == year and recap is not None
            ]
        profiles = (tracker._players_view() or {}).get("profiles") or {}
        final_places = finishes(tracker.espn_titles)
        active = tracker._active_owners(final_places)
        live = live_from_teams(clubs, _person) if clubs else ()
        person = request.args.get("p", "").strip() or request.args.get("a", "").strip()
        page = team_page(
            tracker.espn_records,
            person=person,
            active=active,
            live=live,
            year=year,
            recaps=recaps,
            profiles=profiles,
            titles=tracker.espn_titles,
            kind=request.args.get("kind", "overall"),
            sort=request.args.get("sort", "points"),
            more=request.args.get("more") == "1",
        )
        names = {team.person for record in tracker.espn_records.values() for team in record.teams}
        current = people_by_standings(names & set(active), live, tracker.espn_records)
        former = tuple(sorted(names - set(current)))
        view = stats_view(tracker.espn_records, final_places, active)
        return str(
            render_template(
                "team.html",
                page=page,
                data=rivals_json(tracker.espn_records),
                people=current + former,
                current=current,
                head_to_head=view.head_to_head,
                matchups=view.matchups,
                min_games=KRYPTONITE_MIN_GAMES,
            )
        )

    @app.route("/team")
    def team() -> str:
        return _team_body()

    @app.route("/badges")
    def badges() -> str:
        person = request.args.get("p", "").strip()
        return _badges_body(tracker, person, request.args.get("locked") == "1")

    @app.route("/history/data.json")
    def history_data() -> Response:
        return Response(
            dump_snapshot(tracker.espn_titles, tracker.espn_records),
            mimetype="application/json",
        )

    @app.route("/rivals")
    def rivals() -> Any:
        params: list[tuple[str, str]] = []
        person = request.args.get("p", "").strip() or request.args.get("a", "").strip()
        rival = request.args.get("b", "").strip()
        kind = request.args.get("kind", "").strip()
        sort = request.args.get("sort", "").strip()
        if person:
            params.append(("p", person))
        if rival:
            params.append(("b", rival))
        if kind:
            params.append(("kind", kind))
        if sort:
            params.append(("sort", sort))
        if request.args.get("more") == "1":
            params.append(("more", "1"))
        target = "/team"
        if params:
            target = f"{target}?{urlencode(params)}"
        return redirect(target, code=302)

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
