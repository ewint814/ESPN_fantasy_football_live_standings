"""
Real-time Fantasy Football Live Tracker with Server-Sent Events
================================================================
Provides INSTANT updates as scores change - no more waiting!
Uses SSE (Server-Sent Events) for push-based real-time updates.
"""

import json
import logging
import os
import threading
import time
from collections.abc import Generator
from dataclasses import replace
from datetime import date, datetime
from typing import Any, cast

import pytz
from dotenv import load_dotenv
from espn_api.football import League
from flask import Flask, Response, render_template

from byollm import Sources as ExportSources
from byollm import export as byollm_export

# Import local modules
from config import Config
from constants import (
    PICKS_REFRESH_SECONDS,
    PLAYOFF_CUTOFF,
    RECAP_LEAGUE_SECONDS,
    RECAP_RECHECK_SECONDS,
)
from espn_access import current_week, open_league, scoreboard_has_game
from espn_history import _person, read_history, sitting_teams
from game_clocks import (
    calculate_live_projection,
    clock_for_team,
    espn_live_team_projection,
    is_nfl_game_live,
    is_starter_slot,
    nfl_game_clocks,
    player_detail,
)
from jobs import (
    load_espn_history,
    load_espn_moves,
    load_history_then_moves,
    load_power_snapshot,
    load_recap_snapshot,
    players_loop,
    power_loop,
    save_power_snapshot,
    save_recap_snapshot,
    slate_date,
    update_scores,
    warm_loop,
)
from league_drafts import draft_view
from league_history import active_people, champion, finishes
from league_players import (
    PlayerSeason,
    players_view,
)
from league_recap import Recap, week_complete, week_recap
from nfl_utils import NFLSeasonHelper
from pick_odds import (
    PickBoard,
    PickState,
    Settings,
    lineup_projection,
    made_text,
    pick_board,
    pick_order,
    state_from_league,
)
from power_rankings import (
    Season as PowerSeason,
)
from power_rankings import (
    WeekView,
    capture_snapshot,
    explain_live,
    league_average,
    live_inputs,
    live_view,
    load_placeholders,
    open_pick_weeks,
    rest_key,
    reusable_weeks,
    season_from_league,
    snapshot_current,
    with_standings_live,
)
from power_rankings import (
    build as build_power,
)
from power_rankings import (
    to_json as power_json,
)
from routes_byollm import register_byollm
from routes_league import register_league
from routes_live import register_live
from routes_players import register_players
from routes_season import register_season
from routes_web import register_web
from visit_log import VisitLog, register_visit_routes

# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[logging.StreamHandler()]
)
logger = logging.getLogger(__name__)


def real_league_side(team: Any, league_ids: set[int]) -> bool:
    """A box-score side that is one of this league's teams. A bye opponent is not."""
    team_id = getattr(team, "team_id", None)
    return isinstance(team_id, int) and team_id in league_ids


def top_half_week(week: int, regular_weeks: int) -> bool:
    """The top-half line is a regular-season win. A playoff week does not get it.

    A missing regular-season length keeps the line, so a failed settings read
    does not strip it during September.
    """
    if regular_weeks <= 0:
        return True
    return int(week) <= int(regular_weeks)


class FantasyTracker:
    """Main Fantasy Football tracking application with real-time updates."""

    def __init__(self, config: Config | None = None) -> None:
        """Initialize the Fantasy Tracker with real-time capabilities."""
        self.config = config or Config.from_env()
        self.app: Flask = Flask(__name__)
        self.league: League | None = None
        self.live_scores: list[dict[str, Any]] = []
        self.last_update: datetime | None = None
        self.nfl_year: int = NFLSeasonHelper.get_current_nfl_year()
        self.current_week: int = self._get_current_week()
        self.game_clocks: dict[str, dict[str, Any]] = {}
        self.api_error: str | None = None
        self.espn_titles: dict[int, Any] = {}
        self.espn_records: dict[int, Any] = {}
        self.espn_moves: dict[int, Any] = {}
        self.moves_loading: bool = True
        self.games_today_cache: bool | None = None
        self.games_check_date: date | None = None
        self.pick_state: PickState | None = None
        self.pick_state_at: float = 0.0
        self.pick_boards: dict[str, PickBoard] = {}
        self.pick_lock = threading.Lock()
        # Finished seasons' leagues and box scores, kept for good: past weeks never change.
        self.past_leagues: dict[int, League] = {}
        self.past_boxes: dict[tuple[int, int], list[Any]] = {}
        self.past_lock = threading.Lock()
        # Recaps of finished weeks only. The snapshot fills these before any ESPN call.
        # A background re-check can replace one later if ESPN corrects a score.
        self.recaps: dict[tuple[int, int], Recap | None] = {}
        # Rank lists for the recap corners. Rebuilt when a saved week changes, not on each visit.
        self.recap_ranks: tuple[Any, Any] | None = None
        self.recap_checked: dict[tuple[int, int], float] = {}
        self.recap_lock = threading.Lock()
        self.recap_league: tuple[League | None, float] = (None, 0.0)
        # Box scores and the finished-week list. Past weeks stay. The current week is
        # refreshed by the warm loop, so a tap does not call ESPN again.
        self.box_cache: dict[tuple[int, int], tuple[float, list[Any]]] = {}
        self.finished_cache: tuple[tuple[int, int], float, list[int]] | None = None
        self.html_cache: dict[str, tuple[tuple[Any, ...], str]] = {}
        # Power rankings for each finished week. The snapshot fills these before any rebuild.
        # A week is simulated again when its score changes, and the latest week also when the
        # picks, the rest-of-season projections, or a started week change.
        self.power_views: dict[int, WeekView] = {}
        self.power_snapshot: Any = None
        self.power_live: WeekView | None = None
        self.power_live_key: tuple[Any, ...] | None = None
        self.power_live_busy: bool = False
        self.power_live_lock = threading.Lock()
        self.power_key: tuple[Any, ...] | None = None
        self.power_season: PowerSeason | None = None
        self.power_what_ifs: dict[tuple[Any, ...], dict[str, Any]] = {}
        self.power_building: bool = True
        self.power_error: str = ''
        # Finished seasons' players from the snapshot; this season's refreshed hourly.
        self.espn_players: dict[int, PlayerSeason] = {}
        self.draft_boards: dict[str, Any] = {}
        self.players_loading: bool = True
        self.players_version: int = 0
        self.players_lock = threading.Lock()
        self.players_cache: tuple[tuple[int, ...], dict[str, Any]] | None = None
        self.drafts_cache: tuple[tuple[int, ...], dict[str, Any]] | None = None
        # One raw ESPN download at a time; each is ~20 ESPN requests.
        self.raw_lock = threading.Lock()

        # Timezone for display
        self.eastern = pytz.timezone('America/New_York')
        # Render sets RENDER_GIT_COMMIT on each deploy; pages reload when it changes.
        self.version: str = (os.getenv('RENDER_GIT_COMMIT') or '')[:7] or 'local'
        self.started_at: datetime = datetime.now(self.eastern)
        self.visit_log = VisitLog(
            path=os.getenv('VISIT_LOG_PATH', 'visits.log'),
            timezone=self.eastern,
        )

        # Real-time update tracking
        self.data_changed: bool = False

        logger.info(f"🏈 Initializing Real-Time Fantasy Tracker for {self.nfl_year} NFL season")
        logger.info(f"📅 Current week: {self.current_week}")
        logger.info("⚡ Real-time updates: ENABLED")

        # Validate configuration
        is_valid, error_msg = self.config.validate()
        if not is_valid:
            logger.error(f"❌ Configuration error: {error_msg}")

        # Initialize ESPN connection
        if not self._connect_to_espn():
            logger.error("❌ Failed to connect to ESPN API - will retry in background")

        # Set up web routes
        self._setup_routes()

        load_recap_snapshot(self)
        load_power_snapshot(self)

        # Start aggressive background updates for real-time experience
        self._start_score_updates()
        threading.Thread(target=self._load_espn_history_then_moves, daemon=True).start()
        threading.Thread(target=self._players_loop, daemon=True).start()
        threading.Thread(target=self._warm_loop, daemon=True).start()

    def _connect_to_espn(self) -> bool:
        """Connect to ESPN Fantasy Football API with timeout."""
        try:
            is_valid, error_msg = self.config.validate()
            if not is_valid:
                logger.error(f"❌ {error_msg}")
                self.api_error = f"❌ Configuration Error: {error_msg}\n\n💡 Fix: Set ESPN_LEAGUE_ID, ESPN_S2, and ESPN_SWID in Render Dashboard → Environment"
                return False

            logger.info(f"🔌 Connecting to ESPN league {self.config.espn_league_id}...")

            self.league = open_league(
                cast(str, self.config.espn_league_id),
                self.nfl_year,
                self.config.espn_s2,
                self.config.espn_swid,
            )

            # Test connection by fetching teams (this is where it can hang)
            teams = self.league.teams
            logger.info(f"✅ Connected! Found {len(teams)} teams")
            return True

        except Exception as e:
            error_str = str(e).lower()
            logger.error(f"❌ ESPN connection failed: {e}")

            # Provide specific, actionable error messages
            if "401" in error_str or "unauthorized" in error_str or "authentication" in error_str:
                self.api_error = "❌ ESPN Authentication Failed\n\n💡 Fix: Your ESPN cookies (ESPN_S2 and ESPN_SWID) have expired.\n\n1. Go to ESPN.com and log in\n2. Press F12 → Application → Cookies → espn.com\n3. Copy fresh ESPN_S2 and ESPN_SWID values\n4. Update in Render Dashboard → Environment"
            elif "404" in error_str or "not found" in error_str:
                self.api_error = f"❌ League Not Found\n\n💡 Fix: League ID '{self.config.espn_league_id}' doesn't exist or you don't have access.\n\nCheck your ESPN_LEAGUE_ID in Render environment variables."
            elif "timeout" in error_str or "timed out" in error_str:
                self.api_error = "❌ ESPN API Timeout\n\n💡 ESPN's servers are slow or unreachable. Try again in a few minutes."
            else:
                self.api_error = f"❌ ESPN Connection Failed: {str(e)}\n\n💡 Fix: Check your ESPN credentials in Render Dashboard → Environment.\n\nMake sure ESPN_S2 and ESPN_SWID cookies are fresh (they expire every few weeks)."

            self.league = None
            return False

    def _get_current_week(self) -> int:
        """Get current NFL week."""
        return current_week(self.league, self.nfl_year, datetime.now())

    def _league_ids(self) -> set[int]:
        league = self.league
        if league is None:
            return set()
        return {int(team.team_id) for team in league.teams}

    def _top_half_line(self) -> bool:
        """The green six is a regular-season win. A playoff week does not get it."""
        league = self.league
        regular = int(getattr(getattr(league, "settings", None), "reg_season_count", 0) or 0)
        return top_half_week(int(self.current_week or 0), regular)

    def _get_live_scores(self) -> list[dict[str, Any]]:
        """Fetch current live scores."""
        league = self.league
        if not league:
            if not self._connect_to_espn():
                return []
            league = cast(League, self.league)

        try:
            self.game_clocks = nfl_game_clocks(self.nfl_year, self.current_week)
            box_scores = league.box_scores(week=self.current_week)
            teams_data: list[dict[str, Any]] = []
            league_ids = self._league_ids()
            mark_top = self._top_half_line()

            for matchup in box_scores:
                for team, lineup, score, espn_projected in [
                    (
                        matchup.home_team,
                        matchup.home_lineup,
                        matchup.home_score,
                        getattr(matchup, 'home_projected', -1),
                    ),
                    (
                        matchup.away_team,
                        matchup.away_lineup,
                        matchup.away_score,
                        getattr(matchup, 'away_projected', -1),
                    ),
                ]:
                    if league_ids and not real_league_side(team, league_ids):
                        continue
                    team_name = getattr(team, 'team_name', 'Unknown Team')
                    team_id = int(getattr(team, 'team_id', 0) or 0)

                    currently_playing: list[str] = []
                    yet_to_play: list[str] = []
                    finished_playing: list[str] = []
                    currently_playing_details: list[dict[str, Any]] = []
                    yet_to_play_details: list[dict[str, Any]] = []
                    total_starters = 0
                    projected_total = 0.0
                    remaining_projection = 0.0

                    for player in lineup:
                        if not is_starter_slot(player):
                            continue

                        total_starters += 1
                        player_name = getattr(player, 'name', 'Unknown')
                        player_points = getattr(player, 'points', 0.0)

                        # Try multiple projection attributes (ESPN API inconsistency)
                        pre_game_projection = (
                            getattr(player, 'projected_points', None) or
                            getattr(player, 'projected_avg_points', None) or
                            getattr(player, 'avg_points', None) or
                            0.0
                        )

                        pro_team = getattr(player, 'proTeam', None) or getattr(player, 'pro_team', '') or ''

                        clock_data = clock_for_team(self.game_clocks, pro_team)
                        minutes_played = clock_data.get('minutes_played', 30.0)
                        espn_state = clock_data.get('espn_state', '')  # pre, in, post

                        live_projection = calculate_live_projection(
                            pre_game_projection, player_points, minutes_played
                        )

                        game_played = getattr(player, 'game_played', None)

                        if player_points > 0 or pre_game_projection > 0:
                            logger.debug(
                                f"Player: {player_name}, Points: {player_points}, "
                                f"Proj: {pre_game_projection}, game_played: {game_played}, "
                                f"nfl_state: {espn_state}, period: {clock_data.get('period')}"
                            )

                        # Scoreboard 'in' includes overtime. ESPN fantasy often marks
                        # game_played=100 after regulation even when OT is still going.
                        if is_nfl_game_live(clock_data):
                            currently_playing.append(f"{player_name} ({player_points:.1f})")
                            currently_playing_details.append(
                                player_detail(player, player_points, live_projection, self.eastern)
                            )
                            projected_total += live_projection if player_points or minutes_played > 0 else pre_game_projection
                        elif espn_state == 'pre':
                            yet_to_play.append(f"{player_name} (proj: {pre_game_projection:.1f})")
                            yet_to_play_details.append(
                                player_detail(player, player_points, pre_game_projection, self.eastern)
                            )
                            projected_total += pre_game_projection
                            remaining_projection += float(pre_game_projection or 0.0)
                        elif espn_state == 'post':
                            finished_playing.append(f"{player_name} ({player_points:.1f})")
                            projected_total += player_points
                        elif player_points > 0:
                            if game_played in (100, 2):
                                finished_playing.append(f"{player_name} ({player_points:.1f})")
                                projected_total += player_points
                            else:
                                currently_playing.append(f"{player_name} ({player_points:.1f})")
                                currently_playing_details.append(
                                    player_detail(player, player_points, live_projection, self.eastern)
                                )
                                projected_total += live_projection
                        else:
                            if game_played == 0:
                                yet_to_play.append(f"{player_name} (proj: {pre_game_projection:.1f})")
                                yet_to_play_details.append(
                                    player_detail(player, player_points, pre_game_projection, self.eastern)
                                )
                                projected_total += pre_game_projection
                                remaining_projection += float(pre_game_projection or 0.0)
                            elif game_played in (100, 2):
                                finished_playing.append(f"{player_name} (0.0)")
                                projected_total += player_points
                            elif game_played == 1:
                                currently_playing.append(f"{player_name} (0.0)")
                                currently_playing_details.append(
                                    player_detail(player, player_points, live_projection, self.eastern)
                                )
                                projected_total += live_projection
                            else:
                                yet_to_play.append(f"{player_name} (proj: {pre_game_projection:.1f})")
                                yet_to_play_details.append(
                                    player_detail(player, player_points, pre_game_projection, self.eastern)
                                )
                                projected_total += pre_game_projection
                                remaining_projection += float(pre_game_projection or 0.0)

                    # Prefer ESPN's live team total. It is scored with this
                    # league's rules and is the number on the matchup page.
                    espn_live = espn_live_team_projection(espn_projected)
                    if espn_live is not None:
                        projected_total = espn_live

                    teams_data.append({
                        'team_id': team_id,
                        'team_name': team_name,
                        'live_score': float(score) if score else 0.0,
                        'projected_score': projected_total,
                        'live_done': (
                            total_starters > 0
                            and not currently_playing
                            and not yet_to_play
                        ),
                        'remaining_projection': remaining_projection,
                        'currently_playing': currently_playing,
                        'yet_to_play': yet_to_play,
                        'finished_playing': finished_playing,
                        'currently_playing_details': currently_playing_details,
                        'yet_to_play_details': yet_to_play_details,
                        'players_playing_count': len(currently_playing),
                        'players_remaining_count': len(yet_to_play),
                        'players_finished_count': len(finished_playing),
                        'total_starters': total_starters
                    })

            teams_data.sort(key=lambda x: x['live_score'], reverse=True)

            for i, team in enumerate(teams_data):
                team['rank'] = i + 1
                team['is_current_top6'] = mark_top and i < PLAYOFF_CUTOFF

            teams_sorted_by_projection = sorted(teams_data, key=lambda x: x['projected_score'], reverse=True)

            for i, team in enumerate(teams_sorted_by_projection):
                team['projected_rank'] = i + 1
                team['is_projected_top6'] = mark_top and i < PLAYOFF_CUTOFF

            teams_data.sort(key=lambda x: x['live_score'], reverse=True)

            return teams_data

        except Exception as e:
            logger.error(f"❌ Error fetching scores: {e}")
            return []

    def _update_scores(self) -> None:
        """Background function with aggressive real-time updates."""
        update_scores(self)

    def _check_if_games_today_cached(self) -> bool:
        """Check if the current slate has a game (cached until the slate changes)."""
        slate = slate_date(datetime.now(self.eastern))
        if self.games_check_date != slate:
            self.games_today_cache = self._check_if_games_today()
            self.games_check_date = slate
        return self.games_today_cache or False

    def _check_if_games_today(self) -> bool:
        """Check if there are NFL games today."""
        now_et = datetime.now(self.eastern)
        return scoreboard_has_game(slate_date(now_et), self.eastern)

    def _start_score_updates(self) -> None:
        """Start background update thread."""
        thread = threading.Thread(target=self._update_scores, daemon=True)
        thread.start()
        logger.info("🔄 Started real-time update thread (10s intervals during games)")

    def _event_stream(self) -> Generator[str, None, None]:
        """Server-Sent Events stream for real-time updates."""
        logger.info("⚡ New client connected to real-time stream")

        # Send initial data immediately
        yield f"data: {json.dumps(self._stream_payload())}\n\n"

        last_sent = time.time()
        last_stamp = self.last_update

        while True:
            # Send update if data changed, a new fetch landed, or every 30 seconds.
            stamp = self.last_update
            if self.data_changed or stamp != last_stamp or (time.time() - last_sent > 30):
                yield f"data: {json.dumps(self._stream_payload())}\n\n"
                self.data_changed = False
                last_sent = time.time()
                last_stamp = stamp

            time.sleep(1)  # Check every second for changes

    def _setup_routes(self) -> None:
        """Set up Flask routes with SSE support."""
        register_web(self.app, self)
        register_live(self.app, self)
        register_league(self.app, self)
        register_season(self.app, self)
        register_players(self.app, self)
        register_byollm(self.app, self)
        register_visit_routes(
            self.app,
            self.visit_log,
            lambda: os.getenv('LOG_PASSWORD', ''),
        )

    def _pick_state(self) -> PickState | None:
        """The pick week from ESPN, fetched at most every PICKS_REFRESH_SECONDS."""
        with self.pick_lock:
            if self.pick_state_at and time.time() - self.pick_state_at < PICKS_REFRESH_SECONDS:
                return self.pick_state
            try:
                league = open_league(
                    cast(str, self.config.espn_league_id),
                    self.nfl_year,
                    self.config.espn_s2,
                    self.config.espn_swid,
                )
                state = state_from_league(league, _person)
            except Exception as exc:
                logger.warning("Pick week failed: %s", exc)
                return self.pick_state
            if state != self.pick_state:
                self.pick_boards = {}
            self.pick_state, self.pick_state_at = state, time.time()
            return state

    def _pick_board(
        self, state: PickState, made: Any, settings: Settings, chaos: bool, compare: bool
    ) -> PickBoard:
        key = f"{made_text(made)}|{settings}|{chaos}|{compare}"
        with self.pick_lock:
            board = self.pick_boards.get(key)
        if board is None or self.pick_state is not state:
            board = pick_board(state, made, settings, chaos=chaos, compare=compare)
            with self.pick_lock:
                if len(self.pick_boards) > 200:
                    self.pick_boards = {}
                if self.pick_state is state:
                    self.pick_boards[key] = board
        return board

    def _past_league(self, year: int) -> League | None:
        with self.past_lock:
            league = self.past_leagues.get(year)
        if league is not None:
            return league
        if not self.config.espn_league_id or not self.config.espn_s2 or not self.config.espn_swid:
            return None
        try:
            league = open_league(
                self.config.espn_league_id,
                year,
                self.config.espn_s2,
                self.config.espn_swid,
            )
        except Exception as exc:
            logger.warning("ESPN %s league failed: %s", year, exc)
            return None
        with self.past_lock:
            self.past_leagues[year] = league
        return league

    def _past_box_scores(self, league: League, year: int, week: int) -> list[Any]:
        with self.past_lock:
            boxes = self.past_boxes.get((year, week))
        if boxes is None:
            boxes = league.box_scores(week)
            with self.past_lock:
                self.past_boxes[(year, week)] = boxes
        return boxes

    def _recap_league(self) -> League | None:
        """This season's league, reconnected hourly so ESPN's current week stays fresh."""
        with self.recap_lock:
            league, at = self.recap_league
        if league is not None and time.time() - at < RECAP_LEAGUE_SECONDS:
            return league
        if not self.config.espn_league_id or not self.config.espn_s2 or not self.config.espn_swid:
            return None
        try:
            league = open_league(
                self.config.espn_league_id,
                self.nfl_year,
                self.config.espn_s2,
                self.config.espn_swid,
            )
        except Exception as exc:
            logger.warning("ESPN recap league failed: %s", exc)
            return league
        with self.recap_lock:
            self.recap_league = (league, time.time())
        return league

    def _cached_boxes(
        self, league: League, week: int, *, refresh: bool = False, force: bool = False
    ) -> list[Any]:
        """One week's box scores. A finished week is kept. The current week is fetched again
        only when the warm loop asks, or after two minutes. ``force`` is the quiet re-check."""
        key = (self.nfl_year, week)
        current = int(league.current_week or 0)
        now = time.monotonic()
        if not force:
            with self.recap_lock:
                cached = self.box_cache.get(key)
            if cached is not None and (
                week < current or (not refresh and now - cached[0] < 120)
            ):
                return cached[1]
        boxes = list(league.box_scores(week))
        with self.recap_lock:
            self.box_cache[key] = (time.monotonic(), boxes)
        return boxes

    def _finished_weeks(self, league: League, *, refresh: bool = False) -> list[int]:
        """This season's weeks with every started player's game over.

        A tap uses the list the warm loop just stored. ``refresh`` is the warm loop and the
        power rebuild, which are the calls that talk to ESPN.
        """
        current = int(league.current_week or 0)
        key = (self.nfl_year, current)
        now = time.monotonic()
        if not refresh:
            with self.recap_lock:
                cached = self.finished_cache
            if cached is not None and cached[0] == key and now - cached[1] < 120:
                return list(cached[2])
        weeks = list(range(1, current))
        sitting = self._sitting(league, current) if current else frozenset()
        if current and week_complete(self._cached_boxes(league, current, refresh=refresh), sitting):
            weeks.append(current)
        with self.recap_lock:
            self.finished_cache = (key, time.monotonic(), list(weeks))
        return list(weeks)

    def _sitting(self, league: League, week: int) -> frozenset[int]:
        """Teams on a playoff bye that week. Empty when the bracket is not known yet."""
        regular = int(getattr(league.settings, "reg_season_count", 0) or 0) or None
        return sitting_teams(list(league.teams), int(league.year), week, regular)

    def _recap_has_bye(self, recap: Recap, sitting: frozenset[int]) -> bool:
        """A saved week that still counts a playoff bye as a game."""
        if not sitting:
            return False
        playing = 12 - len(sitting)
        return len(recap.scores) > playing or len(recap.games) > playing // 2

    def _stored_recap(self, week: int) -> Recap | None:
        """A recap already built. A tap must not wait on ESPN for a week it did not ask for."""
        key = (self.nfl_year, week)
        with self.recap_lock:
            stored = self.recaps.get(key)
        if stored is None:
            return None
        league = self._recap_league()
        if league is not None and self._recap_has_bye(stored, self._sitting(league, week)):
            return None
        return stored

    def _compute_recap(self, league: League, week: int, *, force: bool) -> Recap | None:
        periods = getattr(league.settings, 'matchup_periods', {}) or {}
        weekly_score = not any(
            week in weeks and len(weeks) > 1 for weeks in periods.values()
        )
        return week_recap(
            self._cached_boxes(league, week, force=force),
            week,
            self.nfl_year,
            int(getattr(league.settings, 'reg_season_count', 0) or 0),
            weekly_score,
            _person,
            self._sitting(league, week),
        )

    def _remember_recap(self, key: tuple[int, int], summary: Recap | None) -> None:
        with self.recap_lock:
            previous = self.recaps.get(key)
            known = key in self.recaps
            self.recaps[key] = summary
            self.recap_checked[key] = time.monotonic()
            saved = {item: recap for item, recap in self.recaps.items() if recap is not None}
        if summary is not None and (not known or previous != summary):
            try:
                save_recap_snapshot(saved)
            except Exception as exc:
                logger.warning("Recap snapshot save failed: %s", exc)

    def _week_recap(self, league: League, week: int) -> Recap | None:
        key = (self.nfl_year, week)
        sitting = self._sitting(league, week)
        with self.recap_lock:
            if key in self.recaps:
                stored = self.recaps[key]
                if stored is None or not self._recap_has_bye(stored, sitting):
                    return stored
        summary = self._compute_recap(league, week, force=False)
        self._remember_recap(key, summary)
        return summary

    def _warm_recaps(self, league: League, weeks: list[int]) -> None:
        """Build a week the snapshot lacks. Re-check one saved week when it is due."""
        year = self.nfl_year
        now = time.monotonic()
        missing: list[int] = []
        due: list[int] = []
        for week in weeks:
            key = (year, week)
            with self.recap_lock:
                stored = key in self.recaps
                recap = self.recaps.get(key)
                checked = self.recap_checked.get(key, 0.0)
            if not stored or (
                recap is not None and self._recap_has_bye(recap, self._sitting(league, week))
            ):
                missing.append(week)
            elif now - checked >= RECAP_RECHECK_SECONDS:
                due.append(week)
        for week in missing:
            try:
                self._remember_recap((year, week), self._compute_recap(league, week, force=False))
            except Exception as exc:
                logger.warning("Recap warm-up failed for week %s: %s", week, exc)
        if not due:
            return
        week = due[0]
        try:
            fresh = self._compute_recap(league, week, force=True)
        except Exception as exc:
            logger.warning("Recap re-check failed for week %s: %s", week, exc)
            return
        if fresh is None:
            with self.recap_lock:
                self.recap_checked[(year, week)] = time.monotonic()
            return
        self._remember_recap((year, week), fresh)

    def _power_loop(self) -> None:
        power_loop(self)

    def _refresh_power(self) -> None:
        """Rebuild the power rankings when a week finishes or the next one starts."""
        league = self._recap_league()
        if league is None:
            self.power_error = "ESPN isn't answering right now. Try again in a minute."
            return
        finished = self._finished_weeks(league, refresh=True)
        played = finished[-1] if finished else 0
        current = int(league.current_week or 0)
        started = current > played and any(
            box.home_score or box.away_score for box in league.box_scores(current)
        )
        year = int(league.year)

        def boxes(week: int) -> list[Any]:
            if week <= played:
                return self._past_box_scores(league, year, week)
            return list(league.box_scores(week))

        season = season_from_league(
            league,
            _person,
            played,
            started,
            boxes,
            league_average(self.espn_records.get(year - 1)),
            load_placeholders(year),
        )
        slots = dict(getattr(league.settings, 'position_slot_counts', {}) or {})
        rest = {
            week: {
                int(team.team_id): lineup_projection(list(team.roster), slots, week, False)
                for team in league.teams
            }
            for week in range(season.played + 2, season.regular_weeks + 1)
        }
        season = replace(season, rest=rest)
        key = (season.year, season.played, season.set_weeks, season.picked, rest_key(season))
        saved = self.power_snapshot
        if snapshot_current(saved, season):
            # This week's projections move. The finished table does not, so only live reruns.
            self.power_season = season
            if self.power_key != key:
                self.power_what_ifs = {}
            self.power_key = key
            self.power_views = reusable_weeks(saved, season)
            self.power_error = ''
            self._refresh_live_now()
            logger.info("Power rankings reused through week %s", season.played)
            return
        keep = reusable_weeks(saved, season)
        old_views = dict(self.power_views)
        self.power_building = True
        self.power_season = season
        self.power_what_ifs = {}

        def publish(views: dict[int, WeekView]) -> None:
            self.power_views = {**old_views, **views}

        built = build_power(season, publish=publish, keep=keep)
        self.power_views = built
        self.power_key = key
        self.power_what_ifs = {}
        self.power_error = ''
        snap = capture_snapshot(season, built)
        self.power_snapshot = snap
        try:
            save_power_snapshot(snap)
        except Exception as exc:
            logger.warning("Power snapshot save failed: %s", exc)
        self._refresh_live_now()
        logger.info(
            "Power rankings built through week %s (%s weeks reused)",
            season.played,
            len(keep),
        )

    def _stream_payload(self) -> dict[str, Any]:
        """Scores, the fetch clock, and the current Live rankings for an open page."""
        live = self.power_live
        return {
            'scores': self.live_scores,
            'last_update': self.last_update.isoformat() if self.last_update else None,
            'week': self.current_week,
            'nfl_year': self.nfl_year,
            'api_error': self.api_error,
            'live': power_json({live.week: live})[0] if live is not None else None,
        }

    def _kick_live(self) -> None:
        """Rerun Live from the standings fetch, unless a run is already going."""
        with self.power_live_lock:
            if self.power_live_busy:
                return
            self.power_live_busy = True
        threading.Thread(target=self._run_live, daemon=True).start()

    def _refresh_live_now(self) -> None:
        """Run Live on this thread, unless the standings fetch already started a run."""
        with self.power_live_lock:
            if self.power_live_busy:
                return
            self.power_live_busy = True
        self._run_live()

    def _run_live(self) -> None:
        again = False
        try:
            again = self._refresh_live()
        finally:
            self.power_live_busy = False
        if again:
            self._kick_live()

    def _refresh_live(self) -> bool:
        """One more run with this week's live chances. The finished table stays.

        Returns True when the scores moved during the run and Live should run again.
        """
        season = self.power_season
        if season is None or not self.power_views:
            self.power_live = None
            self.power_live_key = None
            return False
        season = with_standings_live(season, list(self.live_scores))
        key = live_inputs(season)
        if key == self.power_live_key and self.power_live is not None:
            return False
        latest = self.power_views[max(self.power_views)]
        try:
            live = live_view(season, latest)
            if live is None:
                self.power_live = None
                self.power_live_key = key
                return False
            # First paint can show the odds alone. After that, keep the last split up
            # until the new one is ready, so an open sheet does not lose Why it moved.
            previous = self.power_live
            if previous is None or not any(row.parts for row in previous.rows):
                self.power_live = live
                self.data_changed = True
            explained = explain_live(season, latest, live)
            current = self.power_season
            if current is None:
                return True
            season = with_standings_live(current, list(self.live_scores))
            if live_inputs(season) != key:
                return True
            self.power_live = explained
            self.power_live_key = key
            self.data_changed = True
            return False
        except Exception as exc:
            logger.warning("Live rankings failed: %s", exc)
            self.power_live = None
            self.power_live_key = None
            return False

    def _what_if_weeks(self) -> dict[str, Any] | None:
        """The next open pick week's teams in its projected pick order, for the what-if."""
        season = self.power_season
        if season is None or not self.power_views:
            return None
        weeks = open_pick_weeks(season)
        if not weeks:
            return None
        latest = self.power_views[max(self.power_views)]
        standings = tuple(
            row.team for row in sorted(
                latest.rows,
                key=lambda row: (-row.record.standing_wins, -row.record.points_for),
            )
        )
        week = weeks[0]
        return {
            'week': week,
            'order': list(pick_order(week, standings)),
            'final': week == season.played + 1,
        }

    def _active_owners(self, final_places: Any) -> frozenset[str]:
        """People in this season's league, or the newest finished season's if ESPN is down."""
        league = self.league
        if league is not None and getattr(league, 'teams', None):
            return frozenset(_person(team) for team in league.teams)
        return active_people(final_places)

    def _export_people(self) -> list[str]:
        """Managers for the BYOLLM picker: this season's first, then everyone else."""
        active = self._active_owners(finishes(self.espn_titles))
        names = {team.person for record in self.espn_records.values() for team in record.teams}
        return sorted(names | active, key=lambda name: (name not in active, name))

    def _export_sources(self) -> ExportSources:
        """Everything the pages show, gathered for the BYOLLM download."""
        current = None
        recaps: dict[int, Recap | None] = {}
        league = self._recap_league()
        if league is not None:
            year = int(league.year)
            if year not in self.espn_records:
                try:
                    regular = int(getattr(league.settings, 'reg_season_count', 0) or 0) or None
                    current = read_history(league.teams, year, champion(year), regular)[1]
                except Exception as exc:
                    logger.warning("BYOLLM current season failed: %s", exc)
            try:
                recaps = {week: self._week_recap(league, week) for week in self._finished_weeks(league)}
            except Exception as exc:
                logger.warning("BYOLLM recaps failed: %s", exc)
        return ExportSources(
            titles=self.espn_titles,
            records=self.espn_records,
            current=current,
            moves=self.espn_moves,
            active=self._active_owners(finishes(self.espn_titles)),
            power=power_json(self.power_views),
            power_year=self.power_key[0] if self.power_key else self.nfl_year,
            recaps=recaps,
            picks=self._pick_state(),
            live=list(self.live_scores),
            nfl_year=self.nfl_year,
            week=self.current_week,
            drafts=self._drafts_view(),
            players=self._players_view(),
            lineups=self.espn_players,
        )

    def _export_response(self, person: str | None) -> Response:
        data = byollm_export(
            self._export_sources(), person, datetime.now(self.eastern), self.version
        )
        stamp = datetime.now(self.eastern).strftime('%Y-%m-%d')
        name = person.lower().replace(' ', '_') if person else 'league'
        return self._download(data, f'byollm_{name}_{stamp}.json')

    @staticmethod
    def _download(data: Any, filename: str) -> Response:
        response = Response(
            json.dumps(data, ensure_ascii=False, separators=(',', ':')),
            mimetype='application/json',
        )
        response.headers['Content-Disposition'] = f'attachment; filename="{filename}"'
        response.headers['Cache-Control'] = 'no-store'
        return response

    def _load_espn_history_then_moves(self) -> None:
        load_history_then_moves(self)

    def _players_loop(self) -> None:
        """Snapshots first, then ESPN for missing finished seasons and this season, hourly."""
        players_loop(self)

    def _warm_loop(self) -> None:
        """Build the slow views in the background so the first click doesn't wait for them."""
        warm_loop(self)

    def _players_view(self) -> dict[str, Any]:
        """Players and profiles from finished seasons, rebuilt when a season is added."""
        finished = {
            year: season for year, season in self.espn_players.items() if year < self.nfl_year
        }
        key = (*sorted(finished), *sorted(self.espn_records), len(self.espn_moves))
        with self.players_lock:
            if self.players_cache is not None and self.players_cache[0] == key:
                return self.players_cache[1]
        try:
            view = players_view(
                finished,
                self.espn_titles,
                self.espn_records,
                self.espn_moves,
                self._active_owners(finishes(self.espn_titles)),
            )
        except Exception as exc:
            logger.warning("Players view failed: %s", exc)
            return {}
        with self.players_lock:
            self.players_cache = (key, view)
        return view

    def _drafts_view(self) -> dict[str, Any]:
        """Draft grades, rebuilt when this season's player points refresh."""
        key = (*sorted(self.espn_records), self.players_version, len(self.espn_players))
        with self.players_lock:
            if self.drafts_cache is not None and self.drafts_cache[0] == key:
                return self.drafts_cache[1]
        if not self.draft_boards or not self.espn_players:
            return {}
        try:
            view = draft_view(self.draft_boards, self.espn_players, self.espn_records, self.nfl_year)
        except Exception as exc:
            logger.warning("Draft grades failed: %s", exc)
            return {}
        with self.players_lock:
            self.drafts_cache = (key, view)
        return view

    def _load_espn_moves(self) -> None:
        """Saved seasons first, then ESPN for the rest, oldest first, and this season last."""
        load_espn_moves(self)

    def _load_espn_history(self) -> None:
        """Past seasons from the saved snapshot, then ESPN for any year it lacks."""
        load_espn_history(self)

    def _render_dashboard(self) -> str:
        """Render dashboard with real-time SSE updates."""
        return render_template(
            'dashboard.html',
            scores=self.live_scores,
            last_update=self.last_update,
            week=self.current_week,
            nfl_year=self.nfl_year,
            api_error=self.api_error,
            eastern=self.eastern,
            playoff_cutoff=PLAYOFF_CUTOFF if self._top_half_line() else 0,
        )

    def run(self, host: str | None = None, port: int | None = None, debug: bool | None = None) -> None:
        """Start the web server."""
        host = host or self.config.host
        port = port or self.config.port
        debug = debug if debug is not None else self.config.debug

        logger.info(f"🚀 Starting REAL-TIME Fantasy Tracker on http://{host}:{port}")
        logger.info("⚡ Updates every 10 seconds during games!")
        self.app.run(host=host, port=port, debug=debug, threaded=True)


if __name__ == "__main__":
    try:
        tracker = FantasyTracker()
        tracker.run(debug=False)
    except KeyboardInterrupt:
        logger.info("\n👋 Shutting down Fantasy Tracker...")
    except Exception as e:
        logger.error(f"❌ Fatal error: {e}", exc_info=True)
