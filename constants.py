"""
Constants for Fantasy Football Tracker
Centralized configuration values and magic numbers
"""

# Update intervals (seconds)
UPDATE_INTERVAL_ACTIVE_GAMES = 10  # Noon–11pm ET, and until 1am after Sunday or Monday
UPDATE_INTERVAL_OFF_HOURS = 30     # Before noon on a day with a game
UPDATE_INTERVAL_NO_GAMES = 120     # When no game is scheduled

# Time window for the 10-second updates (hours, Eastern, 24-hour format)
GAME_TIME_START_HOUR = 12  # noon ET
GAME_TIME_END_HOUR = 23    # 11pm ET
# Monday before this hour is still Sunday night. Tuesday before it is still Monday night.
LATE_NIGHT_END_HOUR = 1

# Retry configuration
MAX_CONSECUTIVE_FAILURES = 3
RETRY_BASE_DELAY = 10  # seconds
RETRY_MAX_DELAY = 60   # seconds

# How often the moves page re-reads this season's pickups, trades, and lineups
MOVES_REFRESH_SECONDS = 3600
# How long the Picks page reuses ESPN's standings and projections.
PICKS_REFRESH_SECONDS = 120
# How long the Recap page reuses its ESPN connection before checking the current week again.
RECAP_LEAGUE_SECONDS = 3600
# How long a saved finished week is kept before one background re-check for a corrected score.
RECAP_RECHECK_SECONDS = 6 * 60 * 60
# How often the Power page checks whether a week has finished or started.
POWER_REFRESH_SECONDS = 1800

# NFL Season configuration
PLAYOFF_CUTOFF = 6  # Top 6 teams make playoffs

# ESPN lineup slots that are not starters (bench / injured reserve)
NON_STARTER_SLOTS = frozenset({'BE', 'IR', 'IR+', 'FA'})
