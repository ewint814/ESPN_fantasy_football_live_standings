"""Achievement badges from finished seasons.

The set and the bronze / silver / gold / platinum bars are the round Eli signed
off on. Tiered badges stop at silver for the current leaders, so gold and
platinum stay open as the league goes on. One-time badges are either a special
achievement or the hall of shame. Head-to-head wins leave out the top-half
bonus. 200 and 250 count a single regular-season week, not a two-week playoff.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from league_history import SHEET_ORDER, Season, ordinal
from league_rules import fifth_place_week, rules_for
from league_stats import SeasonRecord, weekly_extremes

TIER_NAMES: tuple[str, ...] = ("Locked", "Bronze", "Silver", "Gold", "Platinum")


@dataclass(frozen=True)
class BadgeDef:
    """One badge on the shelf."""

    id: str
    name: str
    code: str
    group: str
    how: str
    unit: str = ""
    steps: tuple[int, ...] = ()


BADGES: tuple[BadgeDef, ...] = (
    BadgeDef("rings", "Champion", "CH", "Tiered", "Win the title", "titles", (1, 3, 6, 10)),
    BadgeDef("high", "High Score", "HS", "Tiered", "Post the league's top score of the week", "weeks", (10, 20, 40, 60)),
    BadgeDef("trips", "Playoffs", "PO", "Tiered", "Make the playoffs", "trips", (3, 8, 12, 16)),
    BadgeDef("clutch", "Clutch", "CL", "Tiered", "Win championship-bracket games", "wins", (3, 10, 20, 30)),
    BadgeDef("wins", "Win Collector", "W", "Tiered", "Win regular-season head-to-head games", "wins", (40, 100, 150, 200)),
    BadgeDef("half", "Top Half", "½", "Tiered", "Finish a week in the top half of scores", "weeks", (40, 100, 150, 200)),
    BadgeDef("points", "Point Machine", "PTS", "Tiered", "Score career points", "points", (10000, 22500, 30000, 40000)),
    BadgeDef("seasons", "Lifer", "YRS", "Tiered", "Play seasons in the league", "seasons", (5, 15, 20, 25)),
    BadgeDef("topseed", "Top Seed", "#1", "Tiered", "Earn the 1 seed", "times", (1, 3, 5, 8)),
    BadgeDef("king", "Points King", "PK", "Tiered", "Score the most points in a season", "seasons", (1, 3, 5, 8)),
    BadgeDef("c200", "200 Club", "200", "Tiered", "Score 200 or more in a single week", "weeks", (1, 2, 4, 6)),
    BadgeDef("b2b", "Back-to-Back", "B2B", "Special", "Win titles in back-to-back years"),
    BadgeDef("wire", "Wire to Wire", "WW", "Special", "Win the title as the 1 seed"),
    BadgeDef("cinderella", "Cinderella", "CIN", "Special", "Win the title as the 4 seed or lower"),
    BadgeDef("redeem", "Redemption", "RED", "Special", "Win the title the year after missing the playoffs"),
    BadgeDef("giant", "Giant Killer", "GK", "Special", "Beat the 1 seed in the championship bracket"),
    BadgeDef("improved", "Most Improved", "MI", "Special", "Make the playoffs the year after finishing last"),
    BadgeDef("triple", "Triple Crown", "TC", "Special", "1 seed, most points, and the title in the same season"),
    BadgeDef("threepeat", "Three-Peat", "3P", "Special", "Win three titles in a row"),
    BadgeDef("perfect", "Perfect Season", "PS", "Special", "Go unbeaten head-to-head in the regular season"),
    BadgeDef("c250", "250 Club", "250", "Special", "Score 250 or more in a single week"),
    BadgeDef("spotless", "Spotless", "SPT", "Special", "Finish in the top half every week of a regular season"),
    BadgeDef("lows", "Cellar Dweller", "CD", "Hall of shame", "Post the league's low score of the week", "weeks", (10, 20, 30, 40)),
    BadgeDef("sacko", "Sacko", "SAC", "Hall of shame", "Finish last"),
    BadgeDef("bridesmaid", "Bridesmaid", "2ND", "Hall of shame", "Lose in the final"),
    BadgeDef("heartbreak", "Heartbreak", "HB", "Hall of shame", "Lose a championship-bracket game by under 3"),
    BadgeDef("lucky", "Lucky Duck", "LKY", "Hall of shame", "Make the playoffs with bottom-half points"),
)


@dataclass(frozen=True)
class BadgeStatus:
    """One person's standing on one badge."""

    badge: BadgeDef
    value: int
    tier: int
    detail: str

    @property
    def earned(self) -> bool:
        return self.tier > 0

    @property
    def tier_name(self) -> str:
        if self.badge.steps:
            return TIER_NAMES[self.tier]
        return "Earned" if self.earned else "Locked"

    @property
    def next_text(self) -> str:
        steps = self.badge.steps
        if not steps:
            return ""
        if self.tier >= len(steps):
            return "Top level reached."
        need = steps[self.tier]
        return f"{need - self.value:,} more for {TIER_NAMES[self.tier + 1]} ({need:,})."


@dataclass(frozen=True)
class YearMark:
    """One finished season on the timeline."""

    year: int
    wins: int
    losses: int
    ties: int
    points: float
    place: int
    teams: int
    seed: int
    playoff_spots: int
    x: float
    y: float

    @property
    def record(self) -> str:
        line = f"{self.wins}-{self.losses}"
        return f"{line}-{self.ties}" if self.ties else line

    @property
    def what(self) -> str:
        if self.place == 1:
            return "Champion"
        if self.place == 2:
            return "Lost the final"
        if self.place == self.teams:
            return "Sacko"
        if self.seed:
            return "Made the playoffs"
        return "Missed the playoffs"


@dataclass(frozen=True)
class Leader:
    person: str
    value: int
    tier: int


@dataclass(frozen=True)
class Shelf:
    """One manager's badges and finish chart."""

    person: str
    badges: tuple[BadgeStatus, ...]
    years: tuple[YearMark, ...]
    era_x: float | None

    @property
    def earned_count(self) -> int:
        return sum(1 for badge in self.badges if badge.earned)


@dataclass(frozen=True)
class BadgeBoard:
    """Every manager, in career-table order with active managers first."""

    people: tuple[str, ...]
    shelves: tuple[Shelf, ...]
    leaders: Mapping[str, tuple[Leader, ...]]
    holders: Mapping[str, tuple[str, ...]]

    def shelf_for(self, person: str) -> Shelf | None:
        for shelf in self.shelves:
            if shelf.person == person:
                return shelf
        return None


def _tier(steps: tuple[int, ...], value: int) -> int:
    return sum(1 for step in steps if value >= step)


def _order(name: str, active: frozenset[str]) -> tuple[int, int, str]:
    try:
        sheet = SHEET_ORDER.index(name)
    except ValueError:
        sheet = len(SHEET_ORDER)
    return (0 if name in active else 1, sheet, name)


def _label(text: str) -> str:
    return text.replace(" (2 weeks)", "")


def _join_years(years: list[int]) -> str:
    return ", ".join(str(year) for year in years)


CHART_W = 320.0
CHART_H = 214.0
CHART_LEFT = 48.0
CHART_TOP = 22.0
CHART_RIGHT = 10.0
CHART_BOTTOM = 24.0


def _chart_y(place: int) -> float:
    plot = CHART_H - CHART_TOP - CHART_BOTTOM
    return CHART_TOP + (place - 1) * plot / 11


def _chart(marks: list[tuple[int, int, int, int, float, int, int, int]]) -> tuple[YearMark, ...]:
    """Place oldest-first. marks are year, wins, losses, ties, points, place, teams, seed."""
    if not marks:
        return ()
    span = max(len(marks) - 1, 1)
    step = (CHART_W - CHART_LEFT - CHART_RIGHT) / span
    built: list[YearMark] = []
    for index, (year, wins, losses, ties, points, place, teams, seed) in enumerate(marks):
        built.append(
            YearMark(
                year,
                wins,
                losses,
                ties,
                points,
                place,
                teams,
                seed,
                rules_for(year).playoff_teams,
                CHART_LEFT + index * step,
                _chart_y(place),
            )
        )
    return tuple(built)


def _chart_step(years: tuple[YearMark, ...]) -> float:
    if len(years) < 2:
        return 28.0
    return years[1].x - years[0].x


def finish_chart(shelf: Shelf) -> str:
    """The finish chart as one SVG. Dots carry data-read for the tap line."""
    years = shelf.years
    if not years:
        return ""
    step = _chart_step(years)
    parts: list[str] = [
        f'<svg class="chart" viewBox="0 0 {CHART_W:.0f} {CHART_H:.0f}" role="img" '
        f'aria-label="Final place each season for {shelf.person}">'
    ]
    for mark in years:
        height = _chart_y(mark.playoff_spots) - _chart_y(1) + 16
        parts.append(
            f'<rect class="chart-band" x="{mark.x - step / 2:.1f}" y="{_chart_y(1) - 8:.1f}" '
            f'width="{step:.1f}" height="{height:.1f}"/>'
        )
    for place in (1, 4, 6, 8, 10, 12):
        y = _chart_y(place)
        parts.append(
            f'<line class="chart-grid" x1="{CHART_LEFT - 2:.0f}" x2="{CHART_W - CHART_RIGHT:.0f}" '
            f'y1="{y:.1f}" y2="{y:.1f}"/>'
            f'<text class="chart-label" x="{CHART_LEFT - 12:.0f}" y="{y + 3:.1f}" text-anchor="end">'
            f'{place_label(place)}</text>'
        )
    if shelf.era_x is not None:
        parts.append(
            f'<line class="chart-era" x1="{shelf.era_x:.1f}" x2="{shelf.era_x:.1f}" '
            f'y1="{CHART_TOP - 2:.0f}" y2="{CHART_H - CHART_BOTTOM:.0f}"/>'
            f'<text class="chart-label" x="{shelf.era_x:.1f}" y="11" text-anchor="middle">12 teams</text>'
        )
    points = " ".join(f"{mark.x:.1f},{mark.y:.1f}" for mark in years)
    parts.append(f'<polyline class="chart-line" points="{points}"/>')
    for mark in years:
        if mark.place == 1:
            kind = "title"
        elif mark.place == mark.teams:
            kind = "last"
        elif mark.seed:
            kind = "playoffs"
        else:
            kind = "missed"
        ink = "light" if kind == "missed" else "on"
        seed = f"{place_label(mark.seed)} seed" if mark.seed else "no seed"
        read = (
            f"{mark.year} · {place_label(mark.place)} of {mark.teams} · {mark.what} · "
            f"{mark.record} · {seed} · {mark.points:,.1f} points"
        )
        parts.append(
            f'<g class="dot" data-read="{read}" tabindex="0" role="button">'
            f'<circle class="dot-{kind}" cx="{mark.x:.1f}" cy="{mark.y:.1f}" r="7"/>'
            f'<text class="dot-num {ink}" x="{mark.x:.1f}" y="{mark.y + 3:.1f}" text-anchor="middle">'
            f"{mark.place}</text>"
            f'<text class="chart-label year" x="{mark.x:.1f}" y="{CHART_H - 6:.0f}" text-anchor="middle">'
            f"'{str(mark.year)[2:]}</text></g>"
        )
    parts.append("</svg>")
    return "".join(parts)


def _era_x(years: tuple[YearMark, ...]) -> float | None:
    for index, mark in enumerate(years):
        if mark.year == 2021 and index:
            return (years[index - 1].x + mark.x) / 2
    return None


def badge_board(records: Mapping[int, SeasonRecord], seasons: tuple[Season, ...]) -> BadgeBoard:
    """Badges for every manager who has a finish or a saved season."""
    place: dict[str, dict[int, int]] = {}
    size: dict[int, int] = {}
    for season in seasons:
        size[season.year] = len(season.places)
        for index, name in enumerate(season.places, start=1):
            if name:
                place.setdefault(name, {})[season.year] = index

    seed: dict[str, dict[int, int]] = {}
    points: dict[str, dict[int, float]] = {}
    rank: dict[str, dict[int, int]] = {}
    line: dict[str, dict[int, tuple[int, int, int]]] = {}
    wins: dict[str, dict[int, int]] = {}
    losses: dict[str, dict[int, int]] = {}
    bracket: dict[str, list[str]] = {}
    giant: dict[str, list[str]] = {}
    heartbreak: dict[str, list[str]] = {}
    highs: dict[str, int] = {}
    lows: dict[str, int] = {}
    half: dict[str, int] = {}
    club200: dict[str, int] = {}
    club250: dict[str, list[str]] = {}
    spotless: dict[str, list[int]] = {}

    for year in sorted(records):
        record = records[year]
        people = {team.team_id: team.person for team in record.teams}
        ranked = sorted(record.teams, key=lambda team: (-team.points_for, team.team_id))
        for index, team in enumerate(ranked, start=1):
            seed.setdefault(team.person, {})[year] = int(team.seed or 0)
            points.setdefault(team.person, {})[year] = team.points_for
            rank.setdefault(team.person, {})[year] = index
            line.setdefault(team.person, {})[year] = (team.wins, team.losses, team.ties)
            size.setdefault(year, len(record.teams))
        for game in record.games:
            home, away = people.get(game.home), people.get(game.away)
            if not home or not away or fifth_place_week(game.label):
                continue
            pairs = (
                (home, away, game.home_score, game.away_score),
                (away, home, game.away_score, game.home_score),
            )
            for person, other, mine, theirs in pairs:
                if game.kind == "regular" and mine > theirs:
                    wins.setdefault(person, {}).setdefault(year, 0)
                    wins[person][year] += 1
                elif game.kind == "regular" and mine < theirs:
                    losses.setdefault(person, {}).setdefault(year, 0)
                    losses[person][year] += 1
                elif game.kind == "winners" and mine > theirs:
                    bracket.setdefault(person, []).append(str(year))
                    if seed.get(other, {}).get(year) == 1:
                        text = f"{year} {_label(game.label)} over {other}"
                        giant.setdefault(person, []).append(text)
                elif game.kind == "winners" and mine < theirs and theirs - mine < 3:
                    text = f"{year} {_label(game.label)}: lost {mine:.1f}-{theirs:.1f} to {other}"
                    heartbreak.setdefault(person, []).append(text)
        week_half: dict[str, int] = {}
        week_count = 0
        for extreme in weekly_extremes(record):
            for name in extreme.high.split(" & "):
                highs[name] = highs.get(name, 0) + 1
            for name in extreme.low.split(" & "):
                lows[name] = lows.get(name, 0) + 1
        for week in record.weeks:
            if not week.scores:
                continue
            week_count += 1
            ordered = sorted((score for _team, score in week.scores), reverse=True)
            cut = ordered[len(ordered) // 2 - 1]
            for team_id, scored in week.scores:
                owner = people.get(team_id)
                if not owner:
                    continue
                if scored >= cut:
                    half[owner] = half.get(owner, 0) + 1
                    week_half[owner] = week_half.get(owner, 0) + 1
                if scored >= 200:
                    club200[owner] = club200.get(owner, 0) + 1
                if scored >= 250:
                    club250.setdefault(owner, []).append(f"{year} Week {week.week} ({scored:.1f})")
        if week_count:
            for person, count in week_half.items():
                if count == week_count:
                    spotless.setdefault(person, []).append(year)

    names = set(place) | set(seed)
    active = frozenset(name for name in (seasons[0].places if seasons else ()) if name)
    ordered_names = tuple(sorted(names, key=lambda name: _order(name, active)))

    values: dict[str, dict[str, int]] = {badge.id: {} for badge in BADGES}
    details: dict[str, dict[str, str]] = {badge.id: {} for badge in BADGES}
    year_rows: dict[str, tuple[YearMark, ...]] = {}

    for person in ordered_names:
        years = sorted(set(place.get(person, {})) | set(seed.get(person, {})))
        titles = [year for year in years if place.get(person, {}).get(year) == 1]
        made = [year for year in years if seed.get(person, {}).get(year)]
        last = [
            year
            for year in years
            if place.get(person, {}).get(year) and place[person][year] == size.get(year)
        ]
        values["rings"][person] = len(titles)
        details["rings"][person] = _join_years(titles)
        values["high"][person] = highs.get(person, 0)
        values["trips"][person] = len(made)
        details["trips"][person] = _join_years(made)
        values["clutch"][person] = len(bracket.get(person, []))
        values["wins"][person] = sum(wins.get(person, {}).values())
        values["half"][person] = half.get(person, 0)
        values["points"][person] = round(sum(points.get(person, {}).values()))
        values["seasons"][person] = len(years)
        if years:
            details["seasons"][person] = f"{years[0]}–{years[-1]}"
        ones = [year for year in years if seed.get(person, {}).get(year) == 1]
        values["topseed"][person] = len(ones)
        details["topseed"][person] = _join_years(ones)
        king = [year for year in years if rank.get(person, {}).get(year) == 1]
        values["king"][person] = len(king)
        details["king"][person] = _join_years(king)
        values["c200"][person] = club200.get(person, 0)
        values["lows"][person] = lows.get(person, 0)

        back = [year for year in titles if year + 1 in titles]
        details["b2b"][person] = ", ".join(f"{year}–{year + 1}" for year in back)
        values["b2b"][person] = len(back)
        wire = [year for year in titles if seed.get(person, {}).get(year) == 1]
        details["wire"][person] = _join_years(wire)
        values["wire"][person] = len(wire)
        cinderella = [
            f"{year} ({seed[person][year]} seed)"
            for year in titles
            if seed.get(person, {}).get(year, 0) >= 4
        ]
        details["cinderella"][person] = ", ".join(cinderella)
        values["cinderella"][person] = len(cinderella)
        redeemed = [
            year
            for year in titles
            if year - 1 in seed.get(person, {}) and not seed[person][year - 1]
        ]
        details["redeem"][person] = ", ".join(f"{year - 1} → {year}" for year in redeemed)
        values["redeem"][person] = len(redeemed)
        details["giant"][person] = "; ".join(giant.get(person, []))
        values["giant"][person] = len(giant.get(person, []))
        improved = [year for year in last if seed.get(person, {}).get(year + 1)]
        details["improved"][person] = ", ".join(f"{year} → {year + 1}" for year in improved)
        values["improved"][person] = len(improved)
        triple = [
            year
            for year in titles
            if seed.get(person, {}).get(year) == 1 and rank.get(person, {}).get(year) == 1
        ]
        details["triple"][person] = _join_years(triple)
        values["triple"][person] = len(triple)
        peats = [year for year in titles if year + 1 in titles and year + 2 in titles]
        details["threepeat"][person] = ", ".join(f"{year}–{year + 2}" for year in peats)
        values["threepeat"][person] = len(peats)
        perfect = [
            year
            for year in years
            if wins.get(person, {}).get(year, 0) > 0 and losses.get(person, {}).get(year, 0) == 0
        ]
        details["perfect"][person] = ", ".join(
            f"{year} ({wins[person][year]}-{losses.get(person, {}).get(year, 0)})" for year in perfect
        )
        values["perfect"][person] = len(perfect)
        big = club250.get(person, [])
        details["c250"][person] = "; ".join(big)
        values["c250"][person] = len(big)
        clean = spotless.get(person, [])
        details["spotless"][person] = _join_years(clean)
        values["spotless"][person] = len(clean)
        details["sacko"][person] = _join_years(last)
        values["sacko"][person] = len(last)
        second = [year for year in years if place.get(person, {}).get(year) == 2]
        details["bridesmaid"][person] = _join_years(second)
        values["bridesmaid"][person] = len(second)
        details["heartbreak"][person] = "; ".join(heartbreak.get(person, []))
        values["heartbreak"][person] = len(heartbreak.get(person, []))
        lucky = [
            year
            for year in years
            if seed.get(person, {}).get(year)
            and rank.get(person, {}).get(year, 0) > len(records[year].teams) // 2
        ]
        details["lucky"][person] = ", ".join(
            f"{year} ({rank[person][year]} in points)" for year in lucky
        )
        values["lucky"][person] = len(lucky)

        marks: list[tuple[int, int, int, int, float, int, int, int]] = []
        for year in years:
            standing = place.get(person, {}).get(year)
            if not standing:
                continue
            wins_n, losses_n, ties_n = line.get(person, {}).get(year, (0, 0, 0))
            marks.append(
                (
                    year,
                    wins_n,
                    losses_n,
                    ties_n,
                    points.get(person, {}).get(year, 0.0),
                    standing,
                    size.get(year, standing),
                    seed.get(person, {}).get(year, 0),
                )
            )
        built = _chart(marks)
        year_rows[person] = built

    leaders: dict[str, tuple[Leader, ...]] = {}
    holders: dict[str, tuple[str, ...]] = {}
    for badge in BADGES:
        if badge.steps:
            ranked_leaders = sorted(
                ordered_names,
                key=lambda name: (-values[badge.id].get(name, 0), _order(name, active)),
            )
            leaders[badge.id] = tuple(
                Leader(name, values[badge.id].get(name, 0), _tier(badge.steps, values[badge.id].get(name, 0)))
                for name in ranked_leaders[:5]
            )
        else:
            holders[badge.id] = tuple(
                name for name in ordered_names if values[badge.id].get(name, 0) > 0
            )

    shelves: list[Shelf] = []
    for person in ordered_names:
        statuses: list[BadgeStatus] = []
        for badge in BADGES:
            value = values[badge.id].get(person, 0)
            tier = _tier(badge.steps, value) if badge.steps else (1 if value else 0)
            statuses.append(BadgeStatus(badge, value, tier, details[badge.id].get(person, "")))
        shelves.append(Shelf(person, tuple(statuses), year_rows[person], _era_x(year_rows[person])))

    return BadgeBoard(ordered_names, tuple(shelves), leaders, holders)


def place_label(place: int) -> str:
    """1st, 2nd, 3rd, for the timeline."""
    return ordinal(place)


def badges_export(records: Mapping[int, SeasonRecord], seasons: tuple[Season, ...]) -> dict[str, Any]:
    """The shelf as plain data for the BYOLLM download."""
    board = badge_board(records, seasons)
    catalog: list[dict[str, Any]] = []
    for badge in BADGES:
        row: dict[str, Any] = {
            "id": badge.id,
            "name": badge.name,
            "group": badge.group,
            "how": badge.how,
            "unit": badge.unit,
            "steps": list(badge.steps),
            "tiers": list(TIER_NAMES[1:]),
        }
        if badge.steps:
            row["leaders"] = [
                {"person": leader.person, "value": leader.value, "tier": TIER_NAMES[leader.tier]}
                for leader in board.leaders[badge.id]
            ]
        else:
            row["holders"] = list(board.holders.get(badge.id, ()))
        catalog.append(row)
    people: list[dict[str, Any]] = []
    for shelf in board.shelves:
        people.append(
            {
                "person": shelf.person,
                "earned": shelf.earned_count,
                "of": len(shelf.badges),
                "badges": [
                    {
                        "id": status.badge.id,
                        "tier": status.tier_name,
                        "value": status.value,
                        "detail": status.detail,
                        "earned": status.earned,
                    }
                    for status in shelf.badges
                ],
                "seasons": [
                    {
                        "year": mark.year,
                        "place": mark.place,
                        "teams": mark.teams,
                        "seed": mark.seed,
                        "wins": mark.wins,
                        "losses": mark.losses,
                        "ties": mark.ties,
                        "points": round(mark.points, 1),
                    }
                    for mark in shelf.years
                ],
            }
        )
    return {"badges": catalog, "people": people}
