"""
Real-time Fantasy Football Live Tracker with Server-Sent Events
================================================================
Provides INSTANT updates as scores change - no more waiting!
Uses SSE (Server-Sent Events) for push-based real-time updates.
"""

import os
import logging
import requests
from urllib.parse import urlencode
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Any, Generator
from flask import Flask, redirect, render_template, jsonify, request, Response, stream_with_context
from visit_log import VisitLog, register_visit_routes
import threading
import time
import gzip
import json
from dataclasses import replace
from espn_api.football import League
from dotenv import load_dotenv
import pytz

# Import local modules
from config import Config
from byollm import Sources as ExportSources, export as byollm_export, raw_season
from espn_history import _person, dump_snapshot, load_season, load_snapshot, read_history
from league_history import SEASONS, active_people, champion, finishes, season_views
from league_drafts import draft_view, load_draft_snapshot
from league_moves import dump_moves, load_moves, load_moves_snapshot, moves_view
from league_players import (
    PlayerSeason,
    dump_players,
    load_player_season,
    load_players_snapshot,
    players_view,
)
from league_recap import Recap, week_complete, week_recap
from league_rules import rules_for
from league_rivals import BOX_SCORE_FIRST_YEAR, matchup_weeks, rivals_json, weeks_to_dict
from league_stats import stats_view
from league_streaks import SHOWN_STREAKS, streaks_board
from pick_odds import (
    GOALS,
    PICKERS,
    SIMULATIONS,
    SOURCES,
    PickBoard,
    PickState,
    Settings,
    lineup_projection,
    made_from_pairs,
    made_text,
    parse_made,
    pick_board,
    pick_order,
    state_from_league,
)
from power_rankings import (
    CALIBRATION,
    PICK_TEMPERATURE,
    SIMULATIONS as POWER_SIMULATIONS,
    Season as PowerSeason,
    WeekView,
    build as build_power,
    league_average,
    load_placeholders,
    open_pick_weeks,
    season_from_league,
    to_json as power_json,
    what_if,
)
from nfl_utils import NFLSeasonHelper
from constants import (
    UPDATE_INTERVAL_ACTIVE_GAMES,
    UPDATE_INTERVAL_OFF_HOURS,
    UPDATE_INTERVAL_NO_GAMES,
    GAME_TIME_END_HOUR,
    GAME_TIME_START_HOUR,
    LATE_NIGHT_END_HOUR,
    MAX_CONSECUTIVE_FAILURES,
    RETRY_BASE_DELAY,
    RETRY_MAX_DELAY,
    NON_STARTER_SLOTS,
    PLAYOFF_CUTOFF,
    MOVES_REFRESH_SECONDS,
    PICKS_REFRESH_SECONDS,
    RECAP_LEAGUE_SECONDS,
    POWER_REFRESH_SECONDS,
)

# Finished seasons, saved from /history/data.json so they load without ESPN.
SNAPSHOT_FILE = 'history_snapshot.json'
# Finished seasons' moves, saved from /moves/data.json. The current season always comes from ESPN.
MOVES_SNAPSHOT_FILE = 'moves_snapshot.json'
# Responses worth gzipping: pages and JSON are 5-20x smaller compressed.
COMPRESSIBLE = {'text/html', 'application/json', 'text/plain', 'text/css', 'application/javascript'}
COMPRESS_MIN_BYTES = 1024
# How often the warm-up thread rebuilds anything that went stale, so clicks never wait on it.
WARM_SECONDS = 60
# Finished seasons' rosters and player points, saved from /players/data.json.
PLAYERS_SNAPSHOT_FILE = 'players_snapshot.json'
# Draft boards from league_sheet.xlsx and each year's ADP (league_drafts.build_draft_snapshot).
DRAFT_SNAPSHOT_FILE = 'draft_snapshot.json'

# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[logging.StreamHandler()]
)
logger = logging.getLogger(__name__)


def slate_date(now_et: datetime) -> date:
    """The football day this moment belongs to, in Eastern time.

    Before 1:00am ET on Monday the day is still Sunday, and before 1:00am ET
    on Tuesday it is still Monday, so a night game keeps its slate after midnight.
    """
    if now_et.hour < LATE_NIGHT_END_HOUR and now_et.weekday() in (0, 1):
        return (now_et - timedelta(days=1)).date()
    return now_et.date()


def in_fast_window(now_et: datetime) -> bool:
    """True when scores update every 10 seconds.

    Noon through 11pm ET on any day, plus midnight until 1:00am ET after Sunday
    or Monday.
    """
    if now_et.hour < LATE_NIGHT_END_HOUR and now_et.weekday() in (0, 1):
        return True
    return GAME_TIME_START_HOUR <= now_et.hour <= GAME_TIME_END_HOUR


class FantasyTracker:
    """Main Fantasy Football tracking application with real-time updates."""
    
    def __init__(self, config: Optional[Config] = None) -> None:
        """Initialize the Fantasy Tracker with real-time capabilities."""
        self.config = config or Config.from_env()
        self.app: Flask = Flask(__name__)
        self.league: Optional[League] = None
        self.live_scores: List[Dict[str, Any]] = []
        self.last_update: Optional[datetime] = None
        self.nfl_year: int = NFLSeasonHelper.get_current_nfl_year()
        self.current_week: int = self._get_current_week()
        self.game_clocks: Dict[str, Dict[str, Any]] = {}
        self.api_error: Optional[str] = None
        self.espn_titles: Dict[int, Any] = {}
        self.espn_records: Dict[int, Any] = {}
        self.espn_moves: Dict[int, Any] = {}
        self.moves_loading: bool = True
        self.games_today_cache: Optional[bool] = None
        self.games_check_date: Optional[date] = None
        self.pick_state: Optional[PickState] = None
        self.pick_state_at: float = 0.0
        self.pick_boards: Dict[str, PickBoard] = {}
        self.pick_lock = threading.Lock()
        # Finished seasons' leagues and box scores, kept for good: past weeks never change.
        self.past_leagues: dict[int, League] = {}
        self.past_boxes: dict[tuple[int, int], list[Any]] = {}
        self.past_lock = threading.Lock()
        # Recaps of finished weeks only; ESPN stat corrections after that are rare.
        self.recaps: dict[tuple[int, int], Recap | None] = {}
        self.recap_lock = threading.Lock()
        self.recap_league: tuple[League | None, float] = (None, 0.0)
        # Power rankings for each finished week, rebuilt when a week finishes or starts, or when
        # a pick week's picks show up on ESPN.
        self.power_views: dict[int, WeekView] = {}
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
        logger.info(f"⚡ Real-time updates: ENABLED")
        
        # Validate configuration
        is_valid, error_msg = self.config.validate()
        if not is_valid:
            logger.error(f"❌ Configuration error: {error_msg}")
        
        # Initialize ESPN connection
        if not self._connect_to_espn():
            logger.error("❌ Failed to connect to ESPN API - will retry in background")
        
        # Set up web routes
        self._setup_routes()
        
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
            
            self.league = League(
                league_id=int(self.config.espn_league_id),
                year=self.nfl_year,
                espn_s2=self.config.espn_s2,
                swid=self.config.espn_swid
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
        try:
            response = requests.get(
                'https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard',
                timeout=10
            )
            if response.status_code == 200:
                data = response.json()
                if 'week' in data and 'number' in data['week']:
                    return data['week']['number']
            
            if self.league and hasattr(self.league, 'current_week'):
                return self.league.current_week
            
            return NFLSeasonHelper.calculate_week_from_date(self.nfl_year, datetime.now())
            
        except Exception:
            return 1
    
    def _get_nfl_game_clocks(self) -> Dict[str, Dict[str, Any]]:
        """Merge ESPN scoreboard + Sleeper live flags for currently-playing."""
        espn_clocks = self._get_espn_game_clocks()
        sleeper_clocks = self._get_sleeper_game_clocks()
        return self._merge_game_clocks(espn_clocks, sleeper_clocks)

    def _get_espn_game_clocks(self) -> Dict[str, Dict[str, Any]]:
        """Live clocks from the ESPN NFL scoreboard."""
        try:
            response = requests.get(
                "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard",
                timeout=10
            )
            
            if response.status_code != 200:
                return {}
            
            data = response.json()
            games = data.get('events', [])
            game_clocks: Dict[str, Dict[str, Any]] = {}
            
            for game in games:
                competitors = game.get('competitions', [{}])[0].get('competitors', [])
                if len(competitors) < 2:
                    continue
                
                team1 = competitors[0].get('team', {}).get('abbreviation', '')
                team2 = competitors[1].get('team', {}).get('abbreviation', '')
                
                status = game.get('status', {})
                status_type = status.get('type', {}) or {}
                clock = status.get('displayClock', '0:00')
                period = status.get('period', 1)
                game_status = status_type.get('name', 'unknown')
                espn_state = str(status_type.get('state', '')).lower()  # pre, in, post
                short_detail = status_type.get('shortDetail', '') or status_type.get('detail', '')
                
                minutes_played = self._calculate_minutes_played(clock, period, game_status, espn_state)
                
                clock_info = {
                    'clock': clock,
                    'period': period,
                    'status': game_status,
                    'espn_state': espn_state,
                    'short_detail': short_detail,
                    'minutes_played': minutes_played,
                    'game_progress': min(minutes_played / 60.0, 1.0)
                }
                
                self._index_clock(game_clocks, team1, clock_info)
                self._index_clock(game_clocks, team2, clock_info)
            
            return game_clocks
            
        except Exception:
            return {}

    def _get_sleeper_game_clocks(self) -> Dict[str, Dict[str, Any]]:
        """Live in-progress / overtime flags from Sleeper scores."""
        try:
            payload = {
                'operationName': 'batch_scores',
                'variables': {},
                'query': (
                    'query batch_scores { scores: scores(sport: "nfl", season_type: "regular", '
                    f'season: "{self.nfl_year}", week: {int(self.current_week)}) '
                    '{ date game_id status week metadata } }'
                ),
            }
            response = requests.post(
                'https://api.sleeper.app/graphql',
                json=payload,
                timeout=10,
                headers={'Content-Type': 'application/json'},
            )
            if response.status_code != 200:
                return {}
            scores = (response.json() or {}).get('data', {}).get('scores') or []
            return self._clocks_from_sleeper_scores(scores)
        except Exception:
            return {}

    def _clocks_from_sleeper_scores(self, scores: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
        """Turn Sleeper score objects into the same per-team clock map ESPN uses."""
        game_clocks: Dict[str, Dict[str, Any]] = {}
        for game in scores:
            clock_info = self._sleeper_clock_from_game(game)
            if not clock_info:
                continue
            metadata = game.get('metadata') or {}
            self._index_clock(game_clocks, metadata.get('home_team', ''), clock_info)
            self._index_clock(game_clocks, metadata.get('away_team', ''), clock_info)
        return game_clocks

    def _sleeper_clock_from_game(self, game: Dict[str, Any]) -> Dict[str, Any]:
        """Map one Sleeper game to clock fields, including live OT flags."""
        metadata = game.get('metadata') or {}
        in_progress = bool(metadata.get('is_in_progress'))
        is_over = bool(metadata.get('is_over'))
        is_overtime = bool(metadata.get('is_overtime'))
        if in_progress:
            state = 'in'
        elif is_over or str(game.get('status') or '').lower() == 'complete':
            state = 'post'
        else:
            state = 'pre'

        quarter_num = metadata.get('quarter_num')
        try:
            period = int(quarter_num) if quarter_num not in ('', None) else 0
        except (TypeError, ValueError):
            period = 0
        if not period:
            if is_overtime:
                period = 5
            elif is_over:
                period = 4

        clock = str(metadata.get('time_remaining') or '0:00')
        status = str(game.get('status') or metadata.get('status') or '')
        short_detail = str(metadata.get('quarter') or '')
        minutes_played = self._calculate_minutes_played(clock, period or 1, status, state)
        return {
            'clock': clock,
            'period': period,
            'status': status,
            'espn_state': state,
            'short_detail': short_detail,
            'minutes_played': minutes_played,
            'game_progress': min(minutes_played / 60.0, 1.0),
            'sleeper_in_progress': in_progress,
            'sleeper_is_over': is_over,
            'sleeper_is_overtime': is_overtime,
        }

    def _merge_game_clocks(
        self,
        espn_clocks: Dict[str, Dict[str, Any]],
        sleeper_clocks: Dict[str, Dict[str, Any]],
    ) -> Dict[str, Dict[str, Any]]:
        """Prefer ESPN clocks; attach Sleeper live flags. Use Sleeper if ESPN missed a team."""
        merged: Dict[str, Dict[str, Any]] = {}
        for team in set(espn_clocks) | set(sleeper_clocks):
            espn = espn_clocks.get(team) or {}
            sleeper = sleeper_clocks.get(team) or {}
            info = dict(espn) if espn else dict(sleeper)
            if sleeper:
                info['sleeper_in_progress'] = bool(sleeper.get('sleeper_in_progress'))
                info['sleeper_is_over'] = bool(sleeper.get('sleeper_is_over'))
                info['sleeper_is_overtime'] = bool(sleeper.get('sleeper_is_overtime'))
                if not info.get('espn_state'):
                    info['espn_state'] = sleeper.get('espn_state', '')
                if not info.get('period') and sleeper.get('period'):
                    info['period'] = sleeper['period']
                if not info.get('short_detail') and sleeper.get('short_detail'):
                    info['short_detail'] = sleeper['short_detail']
            merged[team] = info
        return merged
    
    _TEAM_ALIASES = {
        'WAS': 'WSH', 'WSH': 'WAS',
        'LA': 'LAR', 'LAR': 'LA',
        'JAC': 'JAX', 'JAX': 'JAC',
    }

    def _index_clock(self, dest: Dict[str, Dict[str, Any]], abbr: str, clock_info: Dict[str, Any]) -> None:
        """Store scoreboard clock under a team abbr and common aliases."""
        if not abbr:
            return
        keys = {abbr, abbr.upper()}
        alias = self._TEAM_ALIASES.get(abbr.upper())
        if alias:
            keys.add(alias)
            keys.add(alias.upper())
        for key in keys:
            dest[key] = clock_info

    def _is_nfl_game_live(self, clock_data: Dict[str, Any]) -> bool:
        """True when the NFL game is in progress, including overtime.

        ESPN scoreboard + Sleeper live flags both count. espn-api's
        game_played=100 (kickoff + 3 hours) is ignored.
        Live wins if either source still says the game is going.
        """
        if not clock_data:
            return False
        if clock_data.get('sleeper_in_progress') or clock_data.get('espn_state') == 'in':
            return True
        if clock_data.get('espn_state') == 'post' or clock_data.get('sleeper_is_over'):
            return False
        status = str(clock_data.get('status') or '').lower()
        detail = str(clock_data.get('short_detail') or '').lower()
        if 'final' in status or 'final' in detail:
            return False
        if 'progress' in status or 'halftime' in status:
            return True
        if (clock_data.get('period') or 0) >= 5:
            return True
        if clock_data.get('sleeper_is_overtime') and not clock_data.get('sleeper_is_over'):
            return True
        if 'ot' in detail:
            return True
        return False

    def _clock_for_team(self, pro_team: str) -> Dict[str, Any]:
        """Look up scoreboard clock data for an NFL team abbreviation."""
        if not pro_team or str(pro_team).strip() in ('', 'None'):
            return {}
        if pro_team in self.game_clocks:
            return self.game_clocks[pro_team]
        target = str(pro_team).upper()
        for key in (target, self._TEAM_ALIASES.get(target, '')):
            if not key:
                continue
            if key in self.game_clocks:
                return self.game_clocks[key]
            for abbr, info in self.game_clocks.items():
                if str(abbr).upper() == key:
                    return info
        return {}

    def _calculate_minutes_played(self, clock: str, period: int, status: str, espn_state: str = '') -> float:
        """Calculate minutes played in game."""
        try:
            status_lower = (status or '').lower()
            state = (espn_state or '').lower()
            
            # Do not treat STATUS_END_PERIOD as final — that fires between quarters and before OT
            if state == 'post' or 'final' in status_lower:
                return 70.0 if 'overtime' in status_lower else 60.0
            
            if state == 'pre' or any(word in status_lower for word in ['scheduled', 'pregame', 'upcoming']):
                return 0.0
            
            remaining_in_period = 0.0
            if ':' in clock:
                parts = clock.split(':')
                if len(parts) == 2:
                    minutes = int(parts[0])
                    seconds = int(parts[1])
                    remaining_in_period = minutes + seconds / 60.0
            
            # NFL OT is period 5+, 10-minute periods
            period_length = 10.0 if period >= 5 else 15.0
            regulation_minutes = 60.0
            if period >= 5:
                ot_completed = max(0, period - 5)
                minutes_in_ot = period_length - remaining_in_period
                return regulation_minutes + (ot_completed * period_length) + minutes_in_ot
            
            completed_quarters = max(0, period - 1)
            minutes_in_current_quarter = 15.0 - remaining_in_period
            return (completed_quarters * 15.0) + minutes_in_current_quarter
            
        except Exception:
            return 30.0
    
    def _calculate_live_projection(self, pre_game: float, current: float, minutes: float) -> float:
        """ESPN in-game player projection.

        Points already scored, plus the pregame projection scaled by regulation
        time still left. This is the fantasycast formula (not a pace blend).
        Before kickoff the result is the pregame line. After regulation,
        including overtime, it is points already scored.
        """
        try:
            current = max(float(current or 0.0), 0.0)
            pre_game = max(float(pre_game or 0.0), 0.0)
            minutes = max(float(minutes or 0.0), 0.0)

            if minutes <= 0:
                return pre_game
            if minutes >= 60:
                return current

            remaining = (60.0 - minutes) / 60.0
            return current + (pre_game * remaining)

        except Exception as e:
            logger.debug(f"Projection calculation error: {e}, returning pre_game: {pre_game}")
            return max(pre_game, current, 0.0)

    def _espn_live_team_projection(self, espn_projected: Any) -> Optional[float]:
        """ESPN matchup live total (totalProjectedPointsLive), or None if absent.

        Box scores expose this as home_projected / away_projected. ESPN uses
        the league's scoring settings, and the value updates during games.
        Missing data comes through as -1.
        """
        try:
            value = float(espn_projected)
        except (TypeError, ValueError):
            return None
        if value < 0:
            return None
        return value

    def _format_kickoff(self, player: Any) -> str:
        """Format a player's NFL kickoff time in Eastern Time."""
        game_date = getattr(player, 'game_date', None)
        if not game_date:
            return ''
        try:
            if getattr(game_date, 'tzinfo', None) is None:
                game_date = pytz.UTC.localize(game_date)
            et = game_date.astimezone(self.eastern)
            hour = et.strftime('%I').lstrip('0') or '0'
            return et.strftime(f'%a {hour}:%M %p ET')
        except Exception:
            return ''

    def _player_status_flags(self, player: Any) -> Dict[str, Any]:
        """Injury / bye flags for preview UI."""
        on_bye = bool(getattr(player, 'on_bye_week', False))
        injury = getattr(player, 'injuryStatus', None) or getattr(player, 'injury_status', None)
        if injury in (True, 'True'):
            injury = 'INJ'
        if isinstance(injury, str):
            injury = injury.strip().upper()
        else:
            injury = ''
        if injury in ('ACTIVE', 'HEALTHY', 'N/A', 'NONE'):
            injury = ''
        return {'on_bye': on_bye, 'injury': injury or ''}

    def _is_starter_slot(self, player: Any) -> bool:
        """False for bench and IR slots — they are not yet-to-play starters."""
        slot = str(
            getattr(player, 'slot_position', None)
            or getattr(player, 'lineupSlot', None)
            or ''
        ).strip().upper()
        if not slot:
            return True
        if slot in NON_STARTER_SLOTS or slot.startswith('IR'):
            return False
        return True

    def _player_detail(self, player: Any, points: float, projection: float) -> Dict[str, Any]:
        flags = self._player_status_flags(player)
        return {
            'name': getattr(player, 'name', 'Unknown'),
            'points': float(points or 0.0),
            'projection': float(projection or 0.0),
            'kickoff': self._format_kickoff(player),
            'injury': flags['injury'],
            'on_bye': flags['on_bye'],
        }
    
    def _get_live_scores(self) -> List[Dict[str, Any]]:
        """Fetch current live scores."""
        if not self.league:
            if not self._connect_to_espn():
                return []
        
        try:
            self.game_clocks = self._get_nfl_game_clocks()
            box_scores = self.league.box_scores(week=self.current_week)
            teams_data: List[Dict[str, Any]] = []
            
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
                    team_name = getattr(team, 'team_name', 'Unknown Team')
                    
                    currently_playing: List[str] = []
                    yet_to_play: List[str] = []
                    finished_playing: List[str] = []
                    currently_playing_details: List[Dict[str, Any]] = []
                    yet_to_play_details: List[Dict[str, Any]] = []
                    total_starters = 0
                    projected_total = 0.0
                    remaining_projection = 0.0
                    
                    for player in lineup:
                        if not self._is_starter_slot(player):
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
                        
                        clock_data = self._clock_for_team(pro_team)
                        minutes_played = clock_data.get('minutes_played', 30.0)
                        espn_state = clock_data.get('espn_state', '')  # pre, in, post
                        
                        live_projection = self._calculate_live_projection(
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
                        if self._is_nfl_game_live(clock_data):
                            currently_playing.append(f"{player_name} ({player_points:.1f})")
                            currently_playing_details.append(
                                self._player_detail(player, player_points, live_projection)
                            )
                            projected_total += live_projection if player_points or minutes_played > 0 else pre_game_projection
                        elif espn_state == 'pre':
                            yet_to_play.append(f"{player_name} (proj: {pre_game_projection:.1f})")
                            yet_to_play_details.append(
                                self._player_detail(player, player_points, pre_game_projection)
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
                                    self._player_detail(player, player_points, live_projection)
                                )
                                projected_total += live_projection
                        else:
                            if game_played == 0:
                                yet_to_play.append(f"{player_name} (proj: {pre_game_projection:.1f})")
                                yet_to_play_details.append(
                                    self._player_detail(player, player_points, pre_game_projection)
                                )
                                projected_total += pre_game_projection
                                remaining_projection += float(pre_game_projection or 0.0)
                            elif game_played in (100, 2):
                                finished_playing.append(f"{player_name} (0.0)")
                                projected_total += player_points
                            elif game_played == 1:
                                currently_playing.append(f"{player_name} (0.0)")
                                currently_playing_details.append(
                                    self._player_detail(player, player_points, live_projection)
                                )
                                projected_total += live_projection
                            else:
                                yet_to_play.append(f"{player_name} (proj: {pre_game_projection:.1f})")
                                yet_to_play_details.append(
                                    self._player_detail(player, player_points, pre_game_projection)
                                )
                                projected_total += pre_game_projection
                                remaining_projection += float(pre_game_projection or 0.0)

                    # Prefer ESPN's live team total. It is scored with this
                    # league's rules and is the number on the matchup page.
                    espn_live = self._espn_live_team_projection(espn_projected)
                    if espn_live is not None:
                        projected_total = espn_live

                    teams_data.append({
                        'team_name': team_name,
                        'live_score': float(score) if score else 0.0,
                        'projected_score': projected_total,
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
                team['is_current_top6'] = i < 6
            
            teams_sorted_by_projection = sorted(teams_data, key=lambda x: x['projected_score'], reverse=True)
            
            for i, team in enumerate(teams_sorted_by_projection):
                team['projected_rank'] = i + 1
                team['is_projected_top6'] = i < 6
            
            teams_data.sort(key=lambda x: x['live_score'], reverse=True)
            
            return teams_data
            
        except Exception as e:
            logger.error(f"❌ Error fetching scores: {e}")
            return []
    
    def _update_scores(self) -> None:
        """Background function with aggressive real-time updates."""
        consecutive_failures = 0
        
        while True:
            try:
                old_scores = json.dumps(self.live_scores, sort_keys=True)
                self.live_scores = self._get_live_scores()
                self.last_update = datetime.now(pytz.UTC)  # Store as UTC
                new_scores = json.dumps(self.live_scores, sort_keys=True)
                
                # Check if data actually changed
                if old_scores != new_scores:
                    self.data_changed = True
                    logger.info("📊 Scores updated - pushing to clients")
                
                consecutive_failures = 0
                self.api_error = None
                
            except Exception as e:
                consecutive_failures += 1
                logger.error(f"❌ Update failed (attempt {consecutive_failures}): {e}")
                
                if "429" in str(e) or "rate" in str(e).lower():
                    self.api_error = "⚠️ API rate limited"
                elif consecutive_failures > MAX_CONSECUTIVE_FAILURES:
                    self.api_error = f"⚠️ Connection issues ({consecutive_failures} failures)"
            
            # 10s from noon to 11pm ET, and until 1am after Sunday or Monday.
            now = datetime.now(self.eastern)
            has_games = self._check_if_games_today_cached()
            is_game_time = in_fast_window(now)
            
            if consecutive_failures > 0:
                sleep_time = min(RETRY_MAX_DELAY, RETRY_BASE_DELAY * (2 ** min(consecutive_failures, MAX_CONSECUTIVE_FAILURES)))
            elif has_games and is_game_time:
                sleep_time = UPDATE_INTERVAL_ACTIVE_GAMES
            elif has_games:
                sleep_time = UPDATE_INTERVAL_OFF_HOURS
            else:
                sleep_time = UPDATE_INTERVAL_NO_GAMES
            
            time.sleep(sleep_time)
    
    def _check_if_games_today_cached(self) -> bool:
        """Check if the current slate has a game (cached until the slate changes)."""
        slate = slate_date(datetime.now(self.eastern))
        if self.games_check_date != slate:
            self.games_today_cache = self._check_if_games_today()
            self.games_check_date = slate
        return self.games_today_cache or False
    
    def _check_if_games_today(self) -> bool:
        """Check if there are NFL games today."""
        try:
            response = requests.get(
                'https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard',
                timeout=10
            )
            
            if response.status_code != 200:
                return True
            
            data = response.json()
            games = data.get('events', [])
            slate = slate_date(datetime.now(self.eastern))

            for game in games:
                game_date_str = game.get('date', '')
                if not game_date_str:
                    continue

                try:
                    kickoff = datetime.fromisoformat(game_date_str.replace('Z', '+00:00'))
                    if kickoff.astimezone(self.eastern).date() == slate:
                        return True
                except Exception:
                    continue
            
            return False
            
        except Exception:
            return True
    
    def _start_score_updates(self) -> None:
        """Start background update thread."""
        thread = threading.Thread(target=self._update_scores, daemon=True)
        thread.start()
        logger.info("🔄 Started real-time update thread (10s intervals during games)")
    
    def _event_stream(self) -> Generator[str, None, None]:
        """Server-Sent Events stream for real-time updates."""
        logger.info("⚡ New client connected to real-time stream")
        
        # Send initial data immediately
        yield f"data: {json.dumps({'scores': self.live_scores, 'last_update': self.last_update.isoformat() if self.last_update else None})}\n\n"
        
        last_sent = time.time()
        
        while True:
            # Send update if data changed or every 30 seconds (heartbeat)
            if self.data_changed or (time.time() - last_sent > 30):
                data = {
                    'scores': self.live_scores,
                    'last_update': self.last_update.isoformat() if self.last_update else None,
                    'week': self.current_week,
                    'nfl_year': self.nfl_year,
                    'api_error': self.api_error
                }
                yield f"data: {json.dumps(data)}\n\n"
                self.data_changed = False
                last_sent = time.time()
            
            time.sleep(1)  # Check every second for changes
    
    def _setup_routes(self) -> None:
        """Set up Flask routes with SSE support."""

        @self.app.after_request
        def compress(response: Response) -> Response:
            if (
                response.direct_passthrough
                or response.is_streamed
                or not 200 <= response.status_code < 300
                or 'Content-Encoding' in response.headers
                or response.mimetype not in COMPRESSIBLE
                or 'gzip' not in request.headers.get('Accept-Encoding', '').lower()
            ):
                return response
            data = response.get_data()
            if len(data) < COMPRESS_MIN_BYTES:
                return response
            response.set_data(gzip.compress(data, compresslevel=6))
            response.headers['Content-Encoding'] = 'gzip'
            response.vary.add('Accept-Encoding')
            return response

        @self.app.context_processor
        def deploy_version() -> Dict[str, str]:
            started = self.started_at
            return {
                'version': self.version,
                'live_since': (
                    f"{started:%b} {started.day}, {started.hour % 12 or 12}:{started:%M %p} ET"
                ),
            }

        @self.app.route('/version')
        def version() -> Response:
            response = jsonify({'version': self.version})
            response.headers['Cache-Control'] = 'no-store'
            return response
        
        @self.app.route('/')
        def dashboard() -> str:
            return self._render_dashboard()

        @self.app.route('/history')
        def history() -> str:
            final_places = finishes(self.espn_titles)
            active = self._active_owners(final_places)
            return render_template(
                'history.html',
                seasons=season_views(final_places),
                titles=self.espn_titles,
                stats=stats_view(self.espn_records, final_places, active),
                streaks=streaks_board(self.espn_records, active),
                shown_streaks=SHOWN_STREAKS,
                season_count=len(final_places),
            )

        @self.app.route('/history/data.json')
        def history_data() -> Response:
            return Response(
                dump_snapshot(self.espn_titles, self.espn_records),
                mimetype='application/json',
            )

        @self.app.route('/rivals')
        def rivals() -> str:
            final_places = finishes(self.espn_titles)
            active = self._active_owners(final_places)
            return render_template(
                'rivals.html',
                data=rivals_json(self.espn_records),
                people=sorted(
                    {team.person for record in self.espn_records.values() for team in record.teams},
                    key=lambda person: (person not in active, person),
                ),
            )

        @self.app.route('/rivals/game.json')
        def rivals_game() -> Any:
            try:
                year = int(request.args.get('year', ''))
                team_a = int(request.args.get('a', ''))
                team_b = int(request.args.get('b', ''))
                meeting = int(request.args.get('n', '0') or 0)
            except ValueError:
                return jsonify({'error': 'Bad game.'}), 400
            kind = request.args.get('kind', '')
            label = request.args.get('label', '')
            if year < BOX_SCORE_FIRST_YEAR or year >= self.nfl_year or year not in self.espn_records:
                return jsonify({'weeks': []})
            league = self._past_league(year)
            if league is None:
                return jsonify({'error': "ESPN isn't answering right now. Try again in a minute."}), 503
            try:
                weeks = matchup_weeks(
                    league.settings,
                    lambda week: self._past_box_scores(league, year, week),
                    kind,
                    label,
                    team_a,
                    team_b,
                    meeting,
                )
            except Exception as exc:
                logger.warning("Box score %s %s failed: %s", year, label, exc)
                return jsonify({'error': "ESPN isn't answering right now. Try again in a minute."}), 503
            return jsonify(weeks_to_dict(weeks))

        @self.app.route('/recap')
        def recap() -> str:
            league = self._recap_league()
            if league is None:
                return render_template(
                    'recap.html',
                    recap=None,
                    weeks=[],
                    week=0,
                    message="ESPN isn't answering right now. Try again in a minute.",
                )
            try:
                weeks = self._finished_weeks(league)
                if not weeks:
                    return render_template(
                        'recap.html',
                        recap=None,
                        weeks=[],
                        week=0,
                        message="No finished weeks yet this season.",
                    )
                try:
                    week = int(request.args.get('week', ''))
                except ValueError:
                    week = weeks[-1]
                if week not in weeks:
                    week = weeks[-1]
                summary = self._week_recap(league, week)
            except Exception as exc:
                logger.warning("Recap failed: %s", exc)
                return render_template(
                    'recap.html',
                    recap=None,
                    weeks=[],
                    week=0,
                    message="ESPN isn't answering right now. Try again in a minute.",
                )
            return render_template(
                'recap.html',
                recap=summary,
                weeks=weeks,
                week=week,
                year=self.nfl_year,
                message="" if summary else "No games that week.",
            )

        @self.app.route('/moves')
        def moves() -> str:
            return render_template(
                'moves.html',
                view=moves_view(self.espn_moves, self.espn_records),
                loading=self.moves_loading,
                nfl_year=self.nfl_year,
            )

        @self.app.route('/moves/data.json')
        def moves_data() -> Response:
            finished = {
                year: season for year, season in self.espn_moves.items() if year < self.nfl_year
            }
            return Response(dump_moves(finished), mimetype='application/json')

        @self.app.route('/picks')
        def picks() -> str:
            state = self._pick_state()
            if state is None:
                return render_template(
                    'picks.html',
                    board=None,
                    message=(
                        "Picks are for weeks 12-14. Nothing to pick this week."
                        if self.league is not None
                        else "ESPN isn't answering right now. Try again in a minute."
                    ),
                )
            order = pick_order(state.week, state.standings)
            if request.args.get('use') == 'espn':
                made = made_from_pairs(order, state.espn_pairs)
            else:
                made = parse_made(request.args.get('made', ''))
            settings = Settings.read(
                request.args.get('src', ''),
                request.args.get('others', ''),
                request.args.get('goal', ''),
            )
            chaos = request.args.get('chaos') == '1'
            compare = request.args.get('view') == 'compare'
            board = self._pick_board(state, made, settings, chaos, compare)
            current = {
                'made': made_text(board.made),
                'src': settings.source,
                'others': settings.picker,
                'goal': settings.goal,
                'chaos': '1' if chaos else '',
                'view': 'compare' if compare else '',
            }

            def link(**changes: str) -> str:
                query = {key: value for key, value in {**current, **changes}.items() if value}
                return '/picks?' + urlencode(query) if query else '/picks'

            return render_template(
                'picks.html',
                board=board,
                teams={team.team_id: team for team in state.teams},
                standings=state.standings,
                made_text=made_text,
                link=link,
                sources=SOURCES,
                pickers=PICKERS,
                goals=GOALS,
                runs=SIMULATIONS,
            )

        @self.app.route('/power')
        def power() -> str:
            views = self.power_views
            message = ''
            if not views:
                message = self.power_error or "Crunching the numbers. Check back in a minute."
            year = self.power_key[0] if self.power_key else self.nfl_year
            rules = rules_for(year)
            return render_template(
                'power.html',
                weeks=power_json(views),
                year=year,
                byes=rules.byes > 0,
                spot=rules.points_seed and rules.playoff_teams == 6,
                building=self.power_building or not views,
                message=message,
                calibration=CALIBRATION,
                runs=POWER_SIMULATIONS,
                temperature=PICK_TEMPERATURE,
                what_if=self._what_if_weeks(),
            )

        @self.app.route('/power/whatif.json')
        def power_what_if() -> tuple[Response, int] | Response:
            season = self.power_season
            if season is None or not self.power_views:
                return jsonify({'error': 'Still crunching. Try again in a minute.'}), 503
            try:
                week = int(request.args.get('week', '0'))
                pairs = tuple(
                    (int(home), int(away))
                    for home, away in (
                        part.split('-') for part in request.args.get('pairs', '').split(',') if part
                    )
                )
            except ValueError:
                return jsonify({'error': 'Bad matchups'}), 400
            key = (self.power_key, week, tuple(sorted(tuple(sorted(pair)) for pair in pairs)))
            cached = self.power_what_ifs.get(key)
            if cached is None:
                try:
                    odds = what_if(season, week, pairs)
                except ValueError as exc:
                    return jsonify({'error': str(exc)}), 400
                cached = {
                    'week': week,
                    'odds': {
                        str(team): {
                            'playoffs': round(100 * chance.playoffs, 1),
                            'bye': round(100 * chance.bye, 1),
                            'title': round(100 * chance.title, 1),
                            'top_five': round(100 * chance.top_five, 1),
                            'points_spot': round(100 * chance.points_spot, 1),
                        }
                        for team, chance in odds.items()
                    },
                }
                if len(self.power_what_ifs) >= 64:
                    self.power_what_ifs.clear()
                self.power_what_ifs[key] = cached
            return jsonify(cached)

        @self.app.route('/drafts')
        def drafts() -> str:
            return render_template(
                'drafts.html',
                view=self._drafts_view(),
                loading=self.players_loading,
                nfl_year=self.nfl_year,
            )

        @self.app.route('/players')
        def players() -> str:
            view = self._players_view()
            return render_template(
                'players.html',
                players=view.get('players', []),
                people=sorted(view.get('profiles', {})),
                teams=view.get('teams', {}),
                years=sorted(year for year in self.espn_players if year < self.nfl_year),
                loading=self.players_loading,
            )

        @self.app.route('/players/profiles.json')
        def players_profiles() -> Response:
            return jsonify(self._players_view().get('profiles', {}))

        @self.app.route('/players/data.json')
        def players_data() -> Response:
            finished = {
                year: season for year, season in self.espn_players.items() if year < self.nfl_year
            }
            return Response(dump_players(finished), mimetype='application/json')

        @self.app.route('/byollm')
        def byollm() -> str:
            first = min(season.year for season in SEASONS)
            return render_template(
                'byollm.html',
                people=self._export_people(),
                years=list(range(self.nfl_year, first - 1, -1)),
                first_year=first,
                nfl_year=self.nfl_year,
            )

        @self.app.route('/byollm/league.json')
        def byollm_league() -> Response:
            return self._export_response(None)

        @self.app.route('/byollm/team.json')
        def byollm_team() -> Any:
            person = request.args.get('person', '')
            if person not in self._export_people():
                return jsonify({'error': 'Unknown manager.'}), 404
            return self._export_response(person)

        @self.app.route('/byollm/raw')
        def byollm_raw_pick() -> Any:
            year = request.args.get('year', '')
            return redirect(f'/byollm/raw/{int(year)}.json' if year.isdigit() else '/byollm')

        @self.app.route('/byollm/raw/<int:year>.json')
        def byollm_raw(year: int) -> Any:
            first = min(season.year for season in SEASONS)
            if not first <= year <= self.nfl_year:
                return jsonify({'error': 'No such season.'}), 404
            if not self.config.espn_league_id or not self.config.espn_s2 or not self.config.espn_swid:
                return jsonify({'error': "ESPN isn't connected."}), 503
            with self.raw_lock:
                league = self._past_league(year) if year < self.nfl_year else self._recap_league()
                if league is None:
                    return jsonify({'error': "ESPN isn't answering right now. Try again in a minute."}), 503
                try:
                    data = raw_season(league.espn_request.league_get, year)
                except Exception as exc:
                    logger.warning("Raw ESPN %s failed: %s", year, exc)
                    return jsonify({'error': "ESPN isn't answering right now. Try again in a minute."}), 503
            return self._download(data, f'espn_raw_{year}.json')

        @self.app.route('/manifest.webmanifest')
        def manifest() -> Response:
            payload = {
                'name': 'Schmacked Top Six Tracker',
                'short_name': 'Schmacked',
                'start_url': '/',
                'display': 'standalone',
                'background_color': '#f5f5f5',
                'theme_color': '#333333',
            }
            return Response(
                json.dumps(payload),
                mimetype='application/manifest+json'
            )
        
        @self.app.route('/api/scores')
        def api_scores() -> Response:
            return jsonify({
                'scores': self.live_scores,
                'last_update': self.last_update.isoformat() if self.last_update else None,
                'week': self.current_week,
                'nfl_year': self.nfl_year
            })
        
        @self.app.route('/stream')
        def stream() -> Response:
            """Server-Sent Events endpoint for real-time updates."""
            return Response(
                stream_with_context(self._event_stream()),
                mimetype='text/event-stream',
                headers={
                    'Cache-Control': 'no-cache',
                    'X-Accel-Buffering': 'no'
                }
            )
        
        register_visit_routes(
            self.app,
            self.visit_log,
            lambda: os.getenv('LOG_PASSWORD', ''),
        )

        @self.app.route('/health')
        def health() -> Response:
            is_healthy = self.league is not None and len(self.live_scores) > 0
            status_code = 200 if is_healthy else 503
            
            return jsonify({
                'status': 'healthy' if is_healthy else 'unhealthy',
                'connected': self.league is not None,
                'teams_count': len(self.live_scores),
                'last_update': self.last_update.isoformat() if self.last_update else None,
                'nfl_year': self.nfl_year,
                'current_week': self.current_week,
                'real_time': True
            }), status_code

    def _pick_state(self) -> Optional[PickState]:
        """The pick week from ESPN, fetched at most every PICKS_REFRESH_SECONDS."""
        with self.pick_lock:
            if self.pick_state_at and time.time() - self.pick_state_at < PICKS_REFRESH_SECONDS:
                return self.pick_state
            try:
                league = League(
                    league_id=int(self.config.espn_league_id),
                    year=self.nfl_year,
                    espn_s2=self.config.espn_s2,
                    swid=self.config.espn_swid,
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
            league = League(
                league_id=int(self.config.espn_league_id),
                year=year,
                espn_s2=self.config.espn_s2,
                swid=self.config.espn_swid,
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
            league = League(
                league_id=int(self.config.espn_league_id),
                year=self.nfl_year,
                espn_s2=self.config.espn_s2,
                swid=self.config.espn_swid,
            )
        except Exception as exc:
            logger.warning("ESPN recap league failed: %s", exc)
            return league
        with self.recap_lock:
            self.recap_league = (league, time.time())
        return league

    def _finished_weeks(self, league: League) -> list[int]:
        """This season's weeks with every started player's game over."""
        current = int(league.current_week or 0)
        weeks = list(range(1, current))
        if current and week_complete(league.box_scores(current)):
            weeks.append(current)
        return weeks

    def _week_recap(self, league: League, week: int) -> Recap | None:
        key = (self.nfl_year, week)
        with self.recap_lock:
            if key in self.recaps:
                return self.recaps[key]
        periods = getattr(league.settings, 'matchup_periods', {}) or {}
        weekly_score = not any(
            week in weeks and len(weeks) > 1 for weeks in periods.values()
        )
        summary = week_recap(
            league.box_scores(week),
            week,
            self.nfl_year,
            int(getattr(league.settings, 'reg_season_count', 0) or 0),
            weekly_score,
            _person,
        )
        with self.recap_lock:
            self.recaps[key] = summary
        return summary

    def _power_loop(self) -> None:
        while True:
            try:
                self._refresh_power()
            except Exception as exc:
                logger.warning("Power rankings failed: %s", exc)
                self.power_error = "ESPN isn't answering right now. Try again in a minute."
            finally:
                self.power_building = False
            time.sleep(POWER_REFRESH_SECONDS)

    def _refresh_power(self) -> None:
        """Rebuild the power rankings when a week finishes or the next one starts."""
        league = self._recap_league()
        if league is None:
            self.power_error = "ESPN isn't answering right now. Try again in a minute."
            return
        finished = self._finished_weeks(league)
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
        rest_key = tuple(
            (week, team, round(value)) for week, teams in sorted(rest.items())
            for team, value in sorted(teams.items())
        )
        key = (season.year, season.played, season.set_weeks, season.picked, rest_key)
        if key == self.power_key:
            return
        old_views: dict[int, WeekView] = {}
        keep: dict[int, WeekView] = {}
        if self.power_key is not None and self.power_key[0] == season.year:
            old_views = self.power_views
            keep = {week: view for week, view in old_views.items() if week < self.power_key[1]}
        self.power_building = True
        self.power_season = season
        self.power_what_ifs = {}

        def publish(views: dict[int, WeekView]) -> None:
            self.power_views = {**old_views, **views}

        self.power_views = build_power(season, publish=publish, keep=keep)
        self.power_key = key
        self.power_what_ifs = {}
        self.power_error = ''
        logger.info("Power rankings built through week %s", season.played)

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
        self._load_espn_history()
        threading.Thread(target=self._power_loop, daemon=True).start()
        self._load_espn_moves()
        while True:
            time.sleep(MOVES_REFRESH_SECONDS)
            self._load_moves_year(self.nfl_year)
            self._load_history_year(self.nfl_year)

    def _players_loop(self) -> None:
        """Snapshots first, then ESPN for missing finished seasons and this season, hourly."""
        root = os.path.dirname(os.path.abspath(__file__))
        try:
            with open(os.path.join(root, DRAFT_SNAPSHOT_FILE), encoding='utf-8') as handle:
                self.draft_boards = load_draft_snapshot(handle.read())
        except Exception as exc:
            logger.warning("Draft snapshot failed: %s", exc)
        try:
            with open(os.path.join(root, PLAYERS_SNAPSHOT_FILE), encoding='utf-8') as handle:
                saved = load_players_snapshot(handle.read())
            self.espn_players = {year: season for year, season in saved.items() if year < self.nfl_year}
        except Exception as exc:
            logger.warning("Players snapshot failed: %s", exc)
        while True:
            try:
                if self.config.espn_league_id and self.config.espn_s2 and self.config.espn_swid:
                    first = min(season.year for season in SEASONS)
                    for year in range(first, self.nfl_year + 1):
                        if year in self.espn_players and year < self.nfl_year:
                            continue
                        season = load_player_season(
                            int(self.config.espn_league_id),
                            self.config.espn_s2,
                            self.config.espn_swid,
                            year,
                        )
                        if season is not None:
                            self.espn_players = {**self.espn_players, year: season}
                            self.players_version += 1
            except Exception as exc:
                logger.warning("ESPN players failed: %s", exc)
            finally:
                self.players_loading = False
            time.sleep(MOVES_REFRESH_SECONDS)

    def _warm_loop(self) -> None:
        """Build the slow views in the background so the first click doesn't wait for them."""
        while True:
            time.sleep(WARM_SECONDS)
            try:
                self._drafts_view()
                self._players_view()
                state = self._pick_state()
                if state is not None:
                    self._pick_board(state, (), Settings.read('', '', ''), False, False)
            except Exception as exc:
                logger.warning("Warm-up failed: %s", exc)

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

    def _load_history_year(self, year: int) -> None:
        """This season's final places, once ESPN has every playoff game.

        Until then nothing is kept, so career totals stay on finished seasons.
        """
        if year in self.espn_titles and self.espn_titles[year].places:
            return
        if not self.config.espn_league_id or not self.config.espn_s2 or not self.config.espn_swid:
            return
        title, record = load_season(
            int(self.config.espn_league_id),
            self.config.espn_s2,
            self.config.espn_swid,
            year,
        )
        if title is None or not title.places or record is None:
            return
        self.espn_titles = {**self.espn_titles, year: title}
        self.espn_records = {**self.espn_records, year: record}

    def _load_moves_year(self, year: int) -> None:
        if not self.config.espn_league_id or not self.config.espn_s2 or not self.config.espn_swid:
            return
        season = load_moves(
            int(self.config.espn_league_id),
            self.config.espn_s2,
            self.config.espn_swid,
            year,
        )
        if season is not None:
            self.espn_moves = {**self.espn_moves, year: season}

    def _load_espn_moves(self) -> None:
        """Saved seasons first, then ESPN for the rest, oldest first, and this season last."""
        snapshot = os.path.join(os.path.dirname(os.path.abspath(__file__)), MOVES_SNAPSHOT_FILE)
        if os.path.exists(snapshot):
            try:
                with open(snapshot, encoding='utf-8') as handle:
                    saved = load_moves_snapshot(handle.read())
                self.espn_moves = {
                    year: season for year, season in saved.items() if year < self.nfl_year
                }
            except Exception as exc:
                logger.warning("Moves snapshot failed: %s", exc)
        try:
            if not self.config.espn_league_id or not self.config.espn_s2 or not self.config.espn_swid:
                return
            first = min(season.year for season in SEASONS)
            for year in range(first, self.nfl_year + 1):
                if year in self.espn_moves:
                    continue
                self._load_moves_year(year)
            logger.info("ESPN moves loaded for %s seasons", len(self.espn_moves))
        except Exception as exc:
            logger.warning("ESPN moves failed: %s", exc)
        finally:
            self.moves_loading = False

    def _load_espn_history(self) -> None:
        """Past seasons from the saved snapshot, then ESPN for any year it lacks."""
        snapshot = os.path.join(os.path.dirname(os.path.abspath(__file__)), SNAPSHOT_FILE)
        if os.path.exists(snapshot):
            try:
                with open(snapshot, encoding='utf-8') as handle:
                    self.espn_titles, self.espn_records = load_snapshot(handle.read())
            except Exception as exc:
                logger.warning("History snapshot failed: %s", exc)
        if not self.config.espn_league_id or not self.config.espn_s2 or not self.config.espn_swid:
            return
        try:
            first = min(season.year for season in SEASONS)
            for year in range(first, self.nfl_year):
                if year in self.espn_records:
                    continue
                title, record = load_season(
                    int(self.config.espn_league_id),
                    self.config.espn_s2,
                    self.config.espn_swid,
                    year,
                )
                if title is not None:
                    self.espn_titles = {**self.espn_titles, year: title}
                if record is not None:
                    self.espn_records = {**self.espn_records, year: record}
            self._load_history_year(self.nfl_year)
            logger.info("ESPN history loaded for %s seasons", len(self.espn_records))
        except Exception as exc:
            logger.warning("ESPN history failed: %s", exc)
    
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
            playoff_cutoff=PLAYOFF_CUTOFF,
        )
    
    def run(self, host: Optional[str] = None, port: Optional[int] = None, debug: Optional[bool] = None) -> None:
        """Start the web server."""
        host = host or self.config.host
        port = port or self.config.port
        debug = debug if debug is not None else self.config.debug
        
        logger.info(f"🚀 Starting REAL-TIME Fantasy Tracker on http://{host}:{port}")
        logger.info(f"⚡ Updates every 10 seconds during games!")
        self.app.run(host=host, port=port, debug=debug, threaded=True)


if __name__ == "__main__":
    try:
        tracker = FantasyTracker()
        tracker.run(debug=False)
    except KeyboardInterrupt:
        logger.info("\n👋 Shutting down Fantasy Tracker...")
    except Exception as e:
        logger.error(f"❌ Fatal error: {e}", exc_info=True)
