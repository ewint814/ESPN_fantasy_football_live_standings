"""ESPN league connection and the public NFL scoreboard."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, cast

import requests
from espn_api.football import League

from nfl_utils import NFLSeasonHelper

SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"


def fetch_scoreboard(timeout: int = 10) -> requests.Response:
    """The ESPN NFL scoreboard. Callers decide what a non-200 response means."""
    return requests.get(SCOREBOARD_URL, timeout=timeout)


def open_league(league_id: str, year: int, espn_s2: str | None, swid: str | None) -> League:
    """One ESPN fantasy league. The caller handles a failed connection."""
    return League(league_id=int(league_id), year=year, espn_s2=espn_s2, swid=swid)


def current_week(league: Any, nfl_year: int, now: datetime) -> int:
    """Scoreboard week, then the league's week, then a calendar estimate. 1 if that fails."""
    try:
        response = fetch_scoreboard()
        if response.status_code == 200:
            data = response.json()
            if "week" in data and "number" in data["week"]:
                return cast(int, data["week"]["number"])

        if league and hasattr(league, "current_week"):
            return cast(int, league.current_week)

        return NFLSeasonHelper.calculate_week_from_date(nfl_year, now)
    except Exception:
        return 1


def scoreboard_has_game(slate: date, eastern: Any) -> bool:
    """True when a scoreboard game kicks off on this Eastern date.

    A scoreboard that does not answer counts as a game day.
    """
    try:
        response = fetch_scoreboard()
        if response.status_code != 200:
            return True

        games = response.json().get("events", [])
        for game in games:
            game_date_str = game.get("date", "")
            if not game_date_str:
                continue
            try:
                kickoff = datetime.fromisoformat(game_date_str.replace("Z", "+00:00"))
                if kickoff.astimezone(eastern).date() == slate:
                    return True
            except Exception:
                continue
        return False
    except Exception:
        return True
