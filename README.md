# Fantasy Football Live Tracker

Real-time ESPN Fantasy Football standings for a private league. The dashboard updates in place over Server-Sent Events (no full page reload).

The standings page is a light table with two tabs: **Current Standings** and **Live Projections**. History, Moves, Picks, Power, Recap, Rivals, Drafts, Players, and BYOLLM are separate pages.

## What it shows

- **Current Standings** — rank, team, live score, who is currently playing, who has yet to play, top-6 / last badges
- **Live Projections** — ESPN’s live team projection (`totalProjectedPointsLive`), the same number as the ESPN matchup page, scored with this league’s settings. In-progress players are points already scored plus the pregame projection scaled by regulation time left. Sleeper is used for game clocks only (its public projections are pregame, and only standard / half-PPR / PPR). Currently playing and yet to play are listed here too.
- **Currently playing** — taken from the ESPN NFL scoreboard and Sleeper live flags (not ESPN fantasy’s `game_played` heuristic). Overtime still counts as playing until the game is actually final
- **Yet to play** — remaining starters with projection and kickoff time (Eastern)
- **Score flash** — score cell blinks green/red when it changes
- **Add to Home Screen** — bulletin on the dashboard plus a web app manifest (`Schmacked`)
- **smooks story** — a plain link under that note. The label does not show the Instagram name. It does not mention, tag, or contact the account. Instagram only learns about it if someone taps the link.
- **Mobile** — rows stack on a phone so player names and kickoffs do not break mid-word
- **Last updated** — Eastern Time
- Auto-detected NFL season year and week
- Error banner if ESPN credentials fail

Other pages, each at its own URL:

- **History** — careers, records, streaks, head-to-head, and season results
- **Moves** — pickups, trades, and bench points
- **Picks** — weeks 12–14 pick-your-opponent odds
- **Power** — playoff and title odds, plus a what-if for the next pick week
- **Recap** — a finished week of the current season
- **Rivals** — one pair of managers, meeting by meeting
- **Drafts** — draft grades from the league sheet and ADP
- **Players** — roster points and manager profiles
- **BYOLLM** — downloads of everything the site computes, for use in your own model

Updates every **10 seconds** from noon to 11pm ET on a day with a game, and until 1am ET after Sunday and Monday. **30 seconds** before noon on a game day, and **2 minutes** when no game is scheduled.

## Run locally

Needs Python 3.11+ and ESPN league cookies.

```bash
git clone https://github.com/ewint814/ESPN_fantasy_football_live_standings.git
cd ESPN_fantasy_football_live_standings
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# fill in ESPN_LEAGUE_ID, ESPN_S2, ESPN_SWID
python fantasy_tracker_realtime.py
```

Open [http://localhost:5000](http://localhost:5000).

`fantasy_tracker.py` is only a compatibility wrapper that starts the same app. Keep it until the Render start command is confirmed to be `python fantasy_tracker_realtime.py` (see below).

## ESPN credentials

1. Log into [ESPN Fantasy Football](https://fantasy.espn.com/football)
2. DevTools → Application / Storage → Cookies → `espn.com`
3. Copy `espn_s2` and `SWID`
4. League ID is in the URL: `...?leagueId=123456`

```env
ESPN_LEAGUE_ID=123456
ESPN_S2=AE...
ESPN_SWID={XXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXX}
PORT=5000
LOG_PASSWORD=
```

Cookies typically expire every few weeks. If the dashboard errors or `/health` shows `connected: false`, refresh them in Render (or `.env`).

## Project layout

```
fantasy_tracker_realtime.py   # Flask app, routes, background threads, SSE
fantasy_tracker.py            # thin wrapper that runs the realtime app
league_rules.py               # season rules (team count, playoffs, pick weeks)
league_history.py             # sheet standings and champions
league_stats.py league_streaks.py league_rivals.py league_recap.py
league_moves.py league_players.py league_drafts.py
espn_history.py               # ESPN season reads and the history snapshot
bracket.py clinch.py power_rankings.py pick_odds.py
byollm.py                     # export of every computed section
visit_log.py config.py constants.py nfl_utils.py
templates/                    # one page each, plus _version.html
tests/                        # python tests/test_*.py
render.yaml Procfile          # start: python fantasy_tracker_realtime.py
```

Saved data stays at the repo root: `history_snapshot.json`, `moves_snapshot.json`, `players_snapshot.json`, `draft_snapshot.json`, `pick_placeholders.json`, `league_sheet.xlsx`.

There is no `src/` package and no Dockerfile. Render runs Python directly. `gunicorn` is installed and is not the start command.

## Endpoints

| Path | Description |
|------|-------------|
| `/` | Standings (two tabs) |
| `/stream` | SSE score updates |
| `/api/scores` | JSON scores |
| `/health` | Liveness / ESPN connection. 503 until scores have loaded |
| `/version` | Deploy id. `Cache-Control: no-store` |
| `/manifest.webmanifest` | Add to Home Screen manifest |
| `/history`, `/history/data.json` | History page and its snapshot download |
| `/moves`, `/moves/data.json` | Moves page and its snapshot download |
| `/picks` | Pick-your-opponent odds |
| `/power`, `/power/whatif.json` | Power rankings and a what-if |
| `/recap` | Finished-week recap |
| `/rivals`, `/rivals/game.json` | A rivalry, and one meeting's box score |
| `/drafts` | Draft grades |
| `/players`, `/players/profiles.json`, `/players/data.json` | Players, profiles, snapshot download |
| `/byollm` | Export page |
| `/byollm/league.json`, `/byollm/team.json` | League and one-manager downloads |
| `/byollm/raw/<year>.json` | Raw ESPN download for one season |
| `/visit` | POST beacon for the visit log |
| `/log` | Private visit log. Not linked from any page. |

## Visit log

Set `LOG_PASSWORD` in Render (or `.env`). Open `/log` and sign in with any username and that password. If the password is not set, `/log` does not exist.

Each page load and each tab click adds one line: Eastern time, event, and a short device name (iPhone, Android, desktop). The dashboard looks and runs the same. The lines are also printed into the process log, which Render keeps. The file on the server is cleared on redeploy.

```bash
curl http://localhost:5000/health
```

```json
{
  "status": "healthy",
  "connected": true,
  "teams_count": 12,
  "last_update": "2026-09-21T04:30:00",
  "nfl_year": 2026,
  "current_week": 2,
  "real_time": true
}
```

`/health` returns **503** until ESPN is connected and scores have loaded.

## Deploy on Render

1. Connect this GitHub repo
2. **Build:** `pip install -r requirements.txt`
3. **Start:** `python fantasy_tracker_realtime.py`
4. Set `ESPN_LEAGUE_ID`, `ESPN_S2`, `ESPN_SWID`, and `PORT=5000`

`render.yaml` and the `Procfile` both start `python fantasy_tracker_realtime.py`.

To see what Render is actually running: open the web service (the blueprint name is `fantasy-football-tracker`) → **Settings** → **Build & Deploy** → **Start Command**. That field wins. If the service is attached to a Blueprint, the next sync of `render.yaml` overwrites a command typed in the dashboard, so a dashboard value that differs from the file is a temporary override. The boot log cannot tell the two entry files apart, because `fantasy_tracker.py` starts the same app.

## Tests

```bash
python tests/test_app.py
python tests/test_game_status.py
python tests/test_bracket.py
python tests/test_stats.py
python tests/test_streaks.py
python tests/test_rules.py
python tests/test_visit_log.py
python tests/test_moves.py
python tests/test_rivals_recap.py
python tests/test_picks.py
python tests/test_power.py
python tests/test_players.py
python tests/test_drafts.py
python tests/test_byollm.py
python tests/test_routes_golden.py
```

`test_routes_golden.py` hashes every page and download, the first SSE frames, and the score-loop sleep for each hour. It ships in the golden-harness PR. Re-record with `UPDATE_ROUTE_GOLDEN=1` only when an output change is intentional.

With dev extras (`pip install -r requirements-dev.txt`), `pytest` collects the same tests. Coverage is not configured.

## Troubleshooting

| Symptom | What to do |
|---------|------------|
| Missing credentials | Set the three ESPN vars in `.env` or Render |
| 401 / expired cookies | Refresh `ESPN_S2` and `ESPN_SWID` from espn.com |
| 404 league not found | Check `ESPN_LEAGUE_ID` in the ESPN URL |
| Loading spinner > 15s | Refresh; hit `/health` |
| Currently Playing is empty during OT | Should stay filled from ESPN + Sleeper after the latest deploy; hard-refresh if Render has not finished |
| Weird line breaks on a phone | Mobile stacking is on `main`; hard-refresh after deploy |

## License

MIT — see [LICENSE](LICENSE).

Uses [Flask](https://flask.palletsprojects.com/), [espn-api](https://github.com/cwendt94/espn-api), the ESPN NFL scoreboard, and Sleeper scores. Hosted on [Render](https://render.com/).
