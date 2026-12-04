"""Gzip, the deploy-version tag, and the small site-wide routes."""

from __future__ import annotations

import gzip
import json
from typing import Any

from flask import Flask, Response, jsonify, request

COMPRESSIBLE = {"text/html", "application/json", "text/plain", "text/css", "application/javascript"}
COMPRESS_MIN_BYTES = 1024


def register_web(app: Flask, tracker: Any) -> None:
    @app.after_request
    def compress(response: Response) -> Response:
        if (
            response.direct_passthrough
            or response.is_streamed
            or not 200 <= response.status_code < 300
            or "Content-Encoding" in response.headers
            or response.mimetype not in COMPRESSIBLE
            or "gzip" not in request.headers.get("Accept-Encoding", "").lower()
        ):
            return response
        data = response.get_data()
        if len(data) < COMPRESS_MIN_BYTES:
            return response
        response.set_data(gzip.compress(data, compresslevel=6))
        response.headers["Content-Encoding"] = "gzip"
        response.vary.add("Accept-Encoding")
        return response

    # A tap can reuse the page the browser already fetched. The live standings page stays
    # short so scores don't sit. Rankings stays uncached until the first week is ready.
    remembered = {
        "/recap": 60,
        "/picks": 60,
        "/history": 60,
        "/rivals": 60,
        "/moves": 60,
        "/drafts": 60,
        "/players": 60,
        "/byollm": 60,
        "/power": 30,
    }

    @app.after_request
    def remember_pages(response: Response) -> Response:
        if response.mimetype != "text/html" or not 200 <= response.status_code < 300:
            return response
        path = request.path
        if path == "/power" and not tracker.power_views:
            response.headers["Cache-Control"] = "no-store"
            return response
        if path == "/recap" and b"ESPN isn't answering" in response.get_data():
            response.headers["Cache-Control"] = "no-store"
            return response
        seconds = 10 if path == "/" else remembered.get(path)
        if seconds:
            response.headers["Cache-Control"] = f"private, max-age={seconds}"
        return response

    @app.context_processor
    def deploy_version() -> dict[str, str]:
        started = tracker.started_at
        return {
            "version": tracker.version,
            "live_since": (
                f"{started:%b} {started.day}, {started.hour % 12 or 12}:{started:%M %p} ET"
            ),
        }

    @app.route("/version")
    def version() -> Response:
        response = jsonify({"version": tracker.version})
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.route("/manifest.webmanifest")
    def manifest() -> Response:
        payload = {
            "name": "Schmacked Top Six Tracker",
            "short_name": "Schmacked",
            "start_url": "/",
            "display": "standalone",
            "background_color": "#f5f5f5",
            "theme_color": "#333333",
        }
        return Response(json.dumps(payload), mimetype="application/manifest+json")

    @app.route("/health")
    def health() -> tuple[Response, int]:
        is_healthy = tracker.league is not None and len(tracker.live_scores) > 0
        status_code = 200 if is_healthy else 503
        return jsonify(
            {
                "status": "healthy" if is_healthy else "unhealthy",
                "connected": tracker.league is not None,
                "teams_count": len(tracker.live_scores),
                "last_update": tracker.last_update.isoformat() if tracker.last_update else None,
                "nfl_year": tracker.nfl_year,
                "current_week": tracker.current_week,
                "real_time": True,
            }
        ), status_code
