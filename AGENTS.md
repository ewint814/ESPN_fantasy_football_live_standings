# AGENTS.md — ESPN fantasy football live tracker

Real-time ESPN fantasy football standings dashboard. Flask + Server-Sent
Events, no page reloads. Private league. Phone-first UI.

## Run

- Python 3.11+. The app is `fantasy_tracker_realtime.py`. Render starts it with
  `python fantasy_tracker.py` (port 5000). That file launches the same app.
- Needs ESPN league cookies: `ESPN_LEAGUE_ID`, `ESPN_S2`, `ESPN_SWID`
  (env vars or `.env`). `PORT` for deploy.
- Deploy: Render (`render.yaml`, `Procfile`). Start command is
  `python fantasy_tracker.py`, the same command as the service Settings.
  `gunicorn` is installed and unused.
- The live site is https://espn-fantasy-football-live-standings.onrender.com.
  Render's free plan sleeps after about 15 idle minutes. A monitor of `/version`
  every 5 minutes (UptimeRobot's free plan) keeps that service awake. Do not add
  a GitHub Actions schedule for this. GitHub drops most of those runs.

## Test & lint

- Tests run as scripts: `python tests/test_app.py`, `python tests/test_game_status.py`,
  `python tests/test_bracket.py`, `python tests/test_stats.py`, `python tests/test_streaks.py`,
  `python tests/test_rules.py`, `python tests/test_visit_log.py`, `python tests/test_moves.py`,
  `python tests/test_rivals_recap.py`, `python tests/test_picks.py`, `python tests/test_byollm.py`,
  `python tests/test_power.py`, `python tests/test_marks.py`, `python tests/test_players.py`, `python tests/test_drafts.py`,
  `python tests/test_badges.py`, `python tests/test_blunders.py`, `python tests/test_routes_golden.py`
- pytest collects the same tests. Coverage is not configured. Flat layout, no `src/` package. Ever.
- Ruff: line length 100, target py311 (isort + bugbear on, E501 ignored).
- mypy: `disallow_untyped_defs` — type your function signatures.

## Conventions

- Flat files at repo root. Don't invent a `src/` package.
- All times Eastern.
- A Light / Dark switch at the top forces a color and remembers it in the browser. Until it is used, the page follows the phone.
- The standings page is a light table with exactly two tabs: Current Standings,
  Live Projections. Don't add a tab there. Other features are their own pages.
  It opens on the full row. One underlined Show short control, under the tabs, collapses
  that tab to how many are playing and how many are left. On that short row the
  words are Show detail. Light mode underlines in the site link blue (`#1565c0`).
  Dark mode underlines in white (`#f2f2f2`), same as the other links.
  Each tab keeps its own choice for the visit. Don't put the tooltip or the
  two-button switch back.
- Phone layout matters: rows stack, no mid-word breaks on player names or kickoffs.
- Motion lives in `_nav.html` (`Motion` and the `m-*` keyframes). Lists stagger in on the first
 load only, never on live updates. Pop-ups open in 250ms from 0.95 and close in 150ms. Dropdowns
 open in 250ms. Moves (Rankings rows, odds bars, underlines) ease in-out. No bounce. Reduced
 motion turns all of it off. The dashboard's score flashes stay as they are.
 Changed scores on the dashboard and odds on Rankings roll to the new number (`Motion.roll`, 600ms),
 on top of the flash. The Light / Dark switch spreads the new colors out from the button in 500ms.
- "Currently playing" comes from the ESPN NFL scoreboard + Sleeper live flags —
  not ESPN fantasy's `game_played` heuristic. Overtime counts as playing until final.
- If ESPN credentials fail, the dashboard shows an error banner — check cookies first.
- BYOLLM (`/byollm`, `byollm.py`) exports everything the site computes. A new page or a
 new computed stat gets a section (and read-me text) in `byollm.SECTIONS`;
 `tests/test_byollm.py` fails while any page template has no section.
- Players (`/players`, `league_players.py`) and Drafts (`/drafts`, `league_drafts.py`) read
 finished seasons from `players_snapshot.json` and `draft_snapshot.json`; the current season
 comes from ESPN hourly. Refresh the players snapshot from `/players/data.json` after a season
 ends. The draft snapshot is built offline with `league_drafts.build_draft_snapshot` from the
 league's draft sheet (`league_sheet.xlsx`, needs `openpyxl`, not a runtime dependency) and
 Fantasy Football Calculator ADP.
- Badges (`/badges`, `league_badges.py`) are the PlayStation-style shelf Eli signed off on.
  Tiered bars are bronze, silver, gold, platinum, set so the leaders just reach silver.
  Head-to-head wins leave out the top-half bonus. 200 and 250 count one regular-season
  week. Don't move the bars without him.
- Power rankings (`power_rankings.py`): the published table uses `SIMULATIONS` (20,000).
  The what-if button on the picks page (`/picks#what-if`) uses `WHAT_IF_RUNS` (4,000).
  The picks page opens on who you are and what you are going for. The best pick is the
  one that helps that goal, with this week's projected score and a short reason. Score
  sources, chaos, the full odds table, and the what-if sit under More.
  Best opponent uses `BEST_RUNS` (2,000)
  per opponent. More draws steady the tenths of a percent. They do not change the model.
  A finished week whose schedule total is still 0 uses that week's box score.
  Leave the calibration chart as the record of 2019–2025. Don't retune from it without
  refitting on the historical seasons.
  A phone that has already shown the table keeps that copy up while a new build computes.
  The empty crunch line is for a phone with no saved table.
  Finished weeks are saved in `power_snapshot.json` and loaded on boot. A deploy reuses a
  saved week. The latest finished week is computed again when the week, the picks, the
  rest-of-season projections, or a started week change. The finished table still runs every
  30 minutes. A corrected score rebuilds that week and every week after it. Commit the
  file the running site wrote so the next deploy keeps it. The file stores the published
  tenths of a percent.
- Sacko % is losing the six-team losers' bracket (`bracket.losers_six`). Those games draw from
 their own random stream, so adding them left every other number exactly as it was.
- Playoff odds: above 99% means a simulation missed. 100% means every one of the
  20,000 made it and falling out would take more than 165 points in a week.
  IN and OUT stay on the 0-to-1000 check. After the last regular-season week every seed is
  decided. Rankings keep going through the last playoff week. A finished playoff game stays
  as it was played, and only the games still left are simulated. On those weeks the table
  shows Title and Sacko. Playoffs, Bye, Top 5, and 6th stay hidden. The record stays the
  regular-season record.
- Only the latest week splits a move into the team's own game, everyone else's games,
  and the strength update. Everyone else's games also lists each other game, measured on top of
 the team's own result. That list, and the strength line (the score, then the old strength
 and the new one), stay closed until they are tapped. Earlier weeks are the odds, so the
 chart can fill in through the last finished week. The chart draws every manager, and the
 same chart on a team. Each can show Title, Playoffs, Bye, Top 5, 6th, or Sacko. Tapping a
 week shows that week. A week still being played waits until it finishes on the published table.
  The chart runs through the last finished playoff week.
  Live is a separate view, including a playoff week. It reads the same live scores and
  ESPN projections the standings page already fetched, and it reruns when those change,
  on the standings cadence. An open Rankings page follows that stream. Live since is
  that fetch time, Eastern, to the second. The footer live since stays the deploy time.
  Points already scored stay locked. The live projection is the expected finish, and
  only the points still to come vary, so a team projected to lose keeps a chance to win.
  A finished game uses the real score. The record stays the last finished week.
  Live arrows compare to that last finished week.
  Live does not print IN. A title or Sacko that cannot happen shows 0%.
  Tapping a team on Live shows this week's score, opponent, and projection, and
  Why it moved from the last finished week to Live. Why switches match the columns
  on the table. Strength stays the last finished week, so that step is 0.0 until
  the week finishes. Live odds publish first; the split follows.
- `PICK_TEMPERATURE` is fit on the league's real picks. Refit it when a season's pick
  weeks finish. Season rules stay in `league_rules.py`. Don't put the year list back
  on the power page.
- Season recap records (`league_marks.py`) are regular-season games. Lead with the
  milestone in words: since the league went to 12 teams, since the top-half game,
  since the playoffs became six teams. Keep the back-to-2011 line, with the year on
  the old mark. Don't title a record "best since 2021". A playoff game is its own
  line. Don't add a "someone could score 200" line; that is true every week.
  A week card still says Record broken, Close, or Record watch. The season list does not.
  Two menus share one row. One is Records or Blunders. The other is By person or
  By week, and it hides on Blunders. High score, Low score, and Player of the week
  keep the underlined word. Light mode uses the site link blue (`#1565c0`).
  Dark mode uses white (`#f2f2f2`), same as the other links.
  Records come first, then Close. A tie sits with the records. A chase that is still open
  sits with Close. Each person, and each week, is its own block, the name on a bar.
  The bold line is the record. The result sits under it. A one-week mark sits on that week.
  A season-long mark sits under Season. Don't put the status cards back or the List view.
  A tap opens the old marks as short bullet lines, not sentences: the milestone, then
  old mark · who · when · result, like `12 teams: 106.6 · Elisha over Henry · 2023 Wk 13 · Passed`
  and `Since 2011: 119.0 · Eli over Noam · 2015 Wk 7 · Passed`. The result is Passed, Tied,
  or how short. `Since 2011: same` when the old mark is the same one.
- Finished recap weeks for this season live in `recap_snapshot.json`. A deploy reads that
  file and asks ESPN only for a week that is not in it. Saved weeks are re-checked in the
  background, one week at a time, about every 6 hours, so a corrected score can replace
  the saved copy. After a new week finishes, commit the file the running site wrote so
  the next deploy keeps it. Past years on `/recap` are rebuilt from `history_snapshot.json`
  (scores from 2011) and `players_snapshot.json` (player of the week from 2018). From 2018
  the saved slot and position rebuild the bench blunder. Before 2018 the lineup is not saved.
  Playoff weeks are weekly recaps too, from 2018, when those lineups are saved. A playoff
  week names the round, like first round of the playoffs. Its corner starts on the
  postseason, and a tap switches that word to all time. A playoff week has its own
  Record broken or Close, against earlier playoff weeks. High score, low score, and
  player of the week on the season recap stay regular-season stats.
  Player of the week on the season page is chips. The name keeps the count, then
  Week 2 · 42.5 · Yossi. A chip stays on one line.
  Each week card except the bench blunder has its place in the corner, like 68/204.
  Since 2011 is every regular-season week. Since 2018 is the other total.
  One sentence under the record line says what that place is counting: since 2011
  (the start of the league) or since 2018 (when lineups start), the regular season
  or the postseason or all time, and each week's winner or every score. The three facts are underlined.
  A tap changes that fact, and the year note changes with it. A tap on the
  corner opens the list.
  The bench blunder week card shows the headline, the full gap. A tap opens every
  move in that best lineup. Season Blunders and Blunder points count every manager who left points
  that week. A saved week that only has the one card still counts that card until
  it is checked again. Commit a `recap_snapshot.json` that has every manager's moves
  (`blunders`), or the live counts stay short after each deploy.
  The blunder stats (`league_blunders.py`) read regular-season weeks saved with every
  manager's score. The season table adds Lineup %, losses the bench would have won, the
  head-to-head record with the best lineup (the opponent keeps his real score), and the
  worst position. Cards under it: worst blunder, biggest single swap, bench hero, should
  have sat, points left by position, perfect lineups, top-half games lost to the bench, and
  season blunder points since 2018 (every saved lineup, regular-season weeks). A tap on Top score, Low score, Blowout, or Nail-biter loads
  that week's rows. Those rows are saved with the week, so a deploy does not fetch
  them again. A week saved before the rows existed is fetched once, on the tap or
  on the six-hour check.
- Team (`/team`, `league_team.py`) is one manager. It opens on the current
  standings leader, with a Person menu and a Rival menu. This season's record
  and the career line come first. Overall is how that person does against every
  team. The head-to-head total and kryptonite are one short line. A Games menu
  picks All games, Regular season, Winners' bracket, or Losers' bracket. One
  rival opens that pair's meetings and lineups. This season's marks, a Badges
  link, and the players he has started sit below. `/rivals` redirects to `/team`.
- The two weeks of the 5th-place game stay on the week card. They stay out of
  the playoff record boards, including high score, low score, blowout, and
  nail-biter. The two-week total stays out of the one-week records.

## League rules

Confirmed by Eli. `league_rules.py` (`rules_for(year)`) is the source of truth;
use it instead of hard-coding years.

- 2011: 8 teams. 2012–2020: 10 teams. 2021 on: 12 teams.
- 2011–2020: 4 playoff teams, no byes. 2021 on: 6 playoff teams, seeds 1–2 get byes.
  In the losers' bracket the best first-round winner and the worst first-round loser sit
  the second playoff week. ESPN still pairs those two. Treat that pairing as a bye:
  it is not a game, it stays off the week card, and it counts nowhere.
- 2011 playoff rounds are two weeks added together.
- 2023 on: a second weekly game, the top-half game (top half of scores win). Bracket reseeds
  after the first playoff week.
- 2021 on: the two first-round playoff losers play a two-week matchup over the last
  two weeks. The higher total is 5th, the lower is 6th.
- 2025 on: seeds 1–5 by record (points for breaks ties), 6 seed is the most points among
  the rest (the points spot).
- 2025 on: weeks 12–14 are pick-your-opponent weeks; see `pick_odds.py` for the pick orders.

## Working agreement

- Ask before assuming. Change nothing until Eli approves.
- Ask in the chat. Do not open a question form. The form covers the canvas.
- Update cadence is intentional: 10s from noon to 11pm ET on a game day, and
  until 1am ET after Sunday and Monday. 30s before noon on a game day, 2 min
  when no game is scheduled. Don't "simplify" it.
