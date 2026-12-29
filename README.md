# Fantasy Football Live Tracker

Real-time ESPN Fantasy Football standings for a private league. On the standings page, scores update in place over Server-Sent Events. The other pages are ordinary links.

The page follows the phone until you use the Light / Dark switch at the top. That switch remembers on this browser.

Five items sit in a bar at the bottom. The selected one is gold.

- **Top Six** opens the standings page. That page has two tabs: **Current Standings** and **Live Projections**. It opens on the full row. **Show short**, under the tabs, collapses that tab to how many are playing and how many are left. On that short row the words are **Show detail**. Light mode underlines them in the site's link blue. Dark mode underlines them in white, same as the other links. Each tab keeps its own choice until you leave.
- **Recap** opens the finished-week recap.
- **Rankings** opens the rankings page. Tap it again for Rankings, What-if, and Picks. What-if is on the Picks page.
- **History** opens the history page. Tap it again for History, Moves, Drafts, and Players.
- **Team** opens one manager on that team's record. Tap it again for Team and Badges.
- **Export** opens BYOLLM.

## What it shows

- **Current Standings** — rank, team, live score, who is currently playing, who has yet to play, top-6 / last badges
- **Live Projections** — ESPN’s live team projection (`totalProjectedPointsLive`), the same number as the ESPN matchup page, scored with this league’s settings. In-progress players are points already scored plus the pregame projection scaled by regulation time left. Sleeper is used for game clocks only (its public projections are pregame, and only standard / half-PPR / PPR). Currently playing and yet to play are listed here too.
- **Currently playing** — taken from the ESPN NFL scoreboard and Sleeper live flags (not ESPN fantasy’s `game_played` heuristic). Overtime still counts as playing until the game is actually final
- **Yet to play** — remaining starters with projection and kickoff time (Eastern)
- **Score flash** — score cell blinks green/red when it changes
- **Add to Home Screen** — web app manifest, title Schmacked
- **Mobile** — rows stack on a phone so player names and kickoffs do not break mid-word
- **Last updated** — Eastern Time
- Auto-detected NFL season year and week
- Error banner if ESPN credentials fail

The other chips, each page at its own URL:

- **Recap** — a year, then a finished week or the season recap. A playoff bye is not a game, including the losers' bracket byes ESPN still schedules. This season is the live recap. Older years use the saved scores from 2011, player of the week from 2018, and a bench blunder from 2018. The week card shows the bench blunder headline, and a tap lists every move in that lineup. The season counts every manager who left points. A tap on Top score, Low score, Blowout, or Nail-biter loads that week. A week card says when that week broke a record, came close, or is on Record watch. The corner is that card's place, like 68/204. One sentence under the record line says what that place is counting. The year carries a note: since 2011 (the start of the league), or since 2018 (when lineups start). A tap on a fact in that sentence changes it. A tap on the corner opens the list. The season recap has two menus on one row: Records or Blunders, and By person or By week. The second menu hides on Blunders. The bold line is the record and the result sits under it. A tap opens the old mark. Player of the week is chips: the name and the count, then Week 2 · 42.5 · Yossi.
- **Rankings** — playoff and title odds after each finished week. The title chart draws every manager and can switch to playoff odds. Tap a week to show that week. Live, next to the week menu, uses this week's live projections as the expected finish. Those projections and scores come from the same ESPN fetch as the standings page, and Live updates on that same cadence. An open Rankings page follows along. Live since is that fetch time, Eastern. Points already scored stay locked, and a game still being played keeps a chance to go either way. A title or Sacko that cannot happen shows 0%. The record stays the last finished week. The arrows on Live compare to that last finished week. Tap a team on Live to see this week's score, opponent, and projection, and why the odds moved from the last finished week. Why switches match the columns on the table. Older weeks fill in after the latest one is up. Finished weeks are saved in `power_snapshot.json`. Commit that file after a week finishes so the next deploy keeps it. Above 99% means a simulation missed. 100% means every simulation made it and falling out would take more than 165 points in a week.
- **Picks** — weeks 12–14 pick-your-opponent odds. What-if is on this page: set a matchup, or tap Best for the opponent that helps that team's playoff chance the most.
- **History** — careers, records, streaks, and season results.
- **Team** — opens on that manager's record and career. Head to head against every rival sits below, with the total and kryptonite on one short line. Pick one rival for every meeting, and tap a meeting for the lineups. This season's marks, Badges, and the players he has started sit below that.
- **Badges** — the shelf. Tiered bars are bronze, silver, gold, platinum, set so the leaders just reach silver.
- **Rivals** — the Team page. `/rivals` opens Team.
- **Moves** — pickups, trades, and bench points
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

`fantasy_tracker.py` is what Render runs. It starts the same app.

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
fantasy_tracker.py            # Render starts this; it runs the realtime app
fantasy_tracker_realtime.py   # app, live scores, power refresh, SSE
routes_live.py routes_season.py routes_league.py
routes_players.py routes_byollm.py routes_web.py
jobs.py                       # score, history, moves, players, power, and warm-up loops
espn_access.py                # ESPN league and NFL scoreboard reads
game_clocks.py                # live clocks, who's playing, live projections
league_rules.py               # season rules (team count, playoffs, pick weeks)
league_history.py             # sheet standings and champions
league_stats.py league_streaks.py league_rivals.py league_recap.py
league_marks.py league_moves.py league_players.py league_drafts.py
league_badges.py league_team.py
espn_history.py               # ESPN season reads and the history snapshot
bracket.py clinch.py power_rankings.py pick_odds.py
byollm.py                     # export of every computed section
visit_log.py config.py constants.py nfl_utils.py
static/theme.css              # dark colors when the phone is set to dark
templates/                    # one page each, plus _nav.html and _version.html
tests/                        # python tests/test_*.py
render.yaml Procfile          # start: python fantasy_tracker.py
```

Saved data stays at the repo root: `history_snapshot.json`, `moves_snapshot.json`, `players_snapshot.json`, `draft_snapshot.json`, `recap_snapshot.json`, `power_snapshot.json`, `pick_placeholders.json`, `league_sheet.xlsx`.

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
| `/team` | One manager: record, career, rivals, badges, and players |
| `/badges` | Badge shelf |
| `/moves`, `/moves/data.json` | Moves page and its snapshot download |
| `/picks` | Pick-your-opponent odds, and the what-if matchups |
| `/power`, `/power/whatif.json`, `/power/best.json` | Power rankings. The what-if form is on `/picks`; these two JSON paths run it |
| `/recap` | Finished-week recap |
| `/rivals` | Redirects to `/team` |
| `/rivals/game.json` | One meeting's box score |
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
3. **Start:** `python fantasy_tracker.py`
4. Set `ESPN_LEAGUE_ID`, `ESPN_S2`, `ESPN_SWID`, and `PORT=5000`

`render.yaml` and the `Procfile` both start `python fantasy_tracker.py`, which is the command in the service Settings. That file launches `fantasy_tracker_realtime.py`. Locally, `python fantasy_tracker_realtime.py` starts the same app.

The live site is [https://espn-fantasy-football-live-standings.onrender.com](https://espn-fantasy-football-live-standings.onrender.com). Render's free plan sleeps after about 15 idle minutes, and waking it reloads everything. A monitor of `/version` every 5 minutes keeps the free service awake. UptimeRobot's free plan does that. GitHub Actions cannot.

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
python tests/test_marks.py
python tests/test_players.py
python tests/test_drafts.py
python tests/test_byollm.py
python tests/test_routes_golden.py
```

`test_routes_golden.py` hashes every page and download, the first SSE frames, and the score-loop sleep for each hour. Re-record with `UPDATE_ROUTE_GOLDEN=1` only when an output change is intentional.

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
