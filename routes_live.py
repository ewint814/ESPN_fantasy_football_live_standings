"""Standings page, the scores JSON, and the live update stream."""

from __future__ import annotations

from typing import Any, cast

from flask import Flask, Response, jsonify, stream_with_context


def register_live(app: Flask, tracker: Any) -> None:
    @app.route("/")
    def dashboard() -> str:
        return cast(str, tracker._render_dashboard())

    @app.route("/api/scores")
    def api_scores() -> Response:
        return jsonify(
            {
                "scores": tracker.live_scores,
                "last_update": tracker.last_update.isoformat() if tracker.last_update else None,
                "week": tracker.current_week,
                "nfl_year": tracker.nfl_year,
            }
        )

    @app.route("/stream")
    def stream() -> Response:
        """Server-Sent Events endpoint for real-time updates."""
        return Response(
            stream_with_context(tracker._event_stream()),
            mimetype="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )
