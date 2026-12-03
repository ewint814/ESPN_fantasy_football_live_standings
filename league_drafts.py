"""Draft grades: every pick from the league sheet's draft boards (2019 on), graded by what the
player returned against what that draft slot usually returns.

draft_snapshot.json holds the boards (matched to ESPN player ids) and each year's ADP from
Fantasy Football Calculator. `build_draft_snapshot` makes it from league_sheet.xlsx; that needs
openpyxl, which is a build-time dependency only. Grades use ESPN season points from the
players snapshot, and this season's live points.
"""

from __future__ import annotations

import difflib
import json
import math
import re
import statistics
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from league_players import PlayerSeason

FIRST_DRAFT_YEAR = 2019
SKILL = ("QB", "RB", "WR", "TE")
LETTER_CUTS = (
    (1.5, "A+"), (1.0, "A"), (0.6, "A-"), (0.3, "B+"), (0.0, "B"),
    (-0.3, "B-"), (-0.6, "C+"), (-1.0, "C"), (-1.5, "D"),
)
SLOT_BANDWIDTH = 5.0
MIN_GAMES = 4
HIT_LIST = 20
ADP_FORMATS = ("ppr", "half-ppr", "standard")
ADP_URL = "https://fantasyfootballcalculator.com/api/v1/adp/{fmt}?teams=12&year={year}"
SHEET_FILE = "league_sheet.xlsx"

# Sheet nicknames -> people.
SHEET_PEOPLE = {
    "wex": "Wechs", "wechs": "Wechs", "avi": "Wechs", "yos": "Yossi", "yossi": "Yossi",
    "winton": "Eli", "galler": "Elisha", "jake": "Bergel", "goldstein": "Josh", "jah": "Joe",
    "yk44": "Yoni", "noam": "Noam", "eli": "Eli", "yoni": "Yoni", "henry": "Henry",
    "harry": "Harry", "joe": "Joe", "bergel": "Bergel", "noach": "Noach", "josh": "Josh",
    "elisha": "Elisha",
}
# Sheet spellings of D/ST picks -> ESPN team names.
SHEET_TEAMS = {
    "ravens": "Ravens", "baltimore": "Ravens", "jags": "Jaguars", "vikings": "Vikings",
    "cowboys": "Cowboys", "steelers": "Steelers", "pittsburgh": "Steelers", "pats": "Patriots",
    "patriots": "Patriots", "broncos": "Broncos", "tampa": "Buccaneers", "bucs": "Buccaneers",
    "wft": "Washington", "rams": "Rams", "indy": "Colts", "colts": "Colts", "giants": "Giants",
    "bills": "Bills", "buffalo": "Bills", "saints": "Saints", "greenbay": "Packers",
    "packers": "Packers", "niners": "49ers", "49ers": "49ers", "miami": "Dolphins",
    "dolphins": "Dolphins", "jets": "Jets", "eagles": "Eagles", "iggles": "Eagles",
    "texans": "Texans", "seahawks": "Seahawks", "browns": "Browns", "bears": "Bears",
    "chiefs": "Chiefs", "lions": "Lions", "chargers": "Chargers", "titans": "Titans",
    "bengals": "Bengals", "raiders": "Raiders", "falcons": "Falcons", "cardinals": "Cardinals",
    "panthers": "Panthers", "commanders": "Commanders", "washington": "Commanders",
}
# Sheet nicknames and misspellings -> ESPN names.
SHEET_ALIASES = {
    "ab": "Antonio Brown", "albert o": "Albert Okwuegbunam", "allgeir": "Tyler Allgeier",
    "allgier": "Tyler Allgeier", "amon ra": "Amon-Ra St. Brown", "amonra": "Amon-Ra St. Brown",
    "andrew luck": "Andrew Luck", "ap": "Adrian Peterson", "baker": "Baker Mayfield",
    "big ben": "Ben Roethlisberger", "bijan": "Bijan Robinson", "bill": "Jacory Croskey-Merritt",
    "bill croskey merritt": "Jacory Croskey-Merritt", "breece": "Breece Hall",
    "btj": "Brian Thomas Jr.", "cd": "CeeDee Lamb", "ceedee": "CeeDee Lamb",
    "ceh": "Clyde Edwards-Helaire", "chase mcuaflin": "Chase McLaughlin",
    "cheifs d": "Chiefs D/ST", "chicago d": "Bears D/ST", "chig okonkwu": "Chig Okonkwo|Chigoziem Okonkwo",
    "chuba": "Chuba Hubbard", "cj 2k": "C.J. Anderson", "cmc": "Christian McCaffrey",
    "d montgomery": "David Montgomery", "dak": "Dak Prescott", "dalvin": "Dalvin Cook",
    "deebo": "Deebo Samuel Sr.", "derel hensdrons": "Darrell Henderson Jr.",
    "dicker the kicker": "Cameron Dicker", "dpj": "Donovan Peoples-Jones",
    "etn": "Travis Etienne Jr.", "flash gordon": "Josh Gordon", "frieurmuth": "Pat Freiermuth",
    "fuller": "Will Fuller V|William Fuller V", "gio": "Giovani Bernard", "greg leg": "Greg Zuerlein",
    "gronk": "Rob Gronkowski", "hashem mitchel": "Adonai Mitchell", "jakobi": "Jakobi Meyers",
    "jakobi myers": "Jakobi Meyers", "james whiiteeeeeeee": "James White",
    "jerry jewwwwdy": "Jerry Jeudy", "jj": "Justin Jefferson", "jsn": "Jaxon Smith-Njigba",
    "jt": "Jonathan Taylor", "juju": "JuJu Smith-Schuster", "k allen": "Keenan Allen",
    "khunt": "Kareem Hunt", "kyler": "Kyler Murray", "kyren": "Kyren Williams",
    "ladd": "Ladd McConkey", "lamar": "Lamar Jackson", "lar d": "Rams D/ST",
    "lindsey": "Phillip Lindsay", "luther": "Luther Burden III", "m thomas": "Michael Thomas",
    "maddison": "Alexander Mattison", "mahhhhvin jones": "Marvin Jones Jr.",
    "marquise brown": "Marquise Brown|Hollywood Brown", "mccaffery": "Christian McCaffrey",
    "mccafrey": "Christian McCaffrey", "melvin": "Melvin Gordon III", "mhj": "Marvin Harrison Jr.",
    "mikeachl thoams": "Michael Thomas", "min dst": "Vikings D/ST", "moncreif": "Donte Moncrief",
    "mondre": "Rhamondre Stevenson", "monty": "David Montgomery",
    "mvs": "Marquez Valdes-Scantling", "ne dst": "Patriots D/ST", "niners": "49ers D/ST",
    "obj": "Odell Beckham Jr.", "odell": "Odell Beckham Jr.", "pop": "DeMario Douglas",
    "puka": "Puka Nacua", "quads": "Saquon Barkley", "r anderson": "Robby Anderson|Robbie Anderson|Robbie Chosen",
    "ray davis": "Ray Davis", "rhamondre": "Rhamondre Stevenson",
    "robby anderson": "Robby Anderson|Robbie Anderson|Robbie Chosen", "saquon": "Saquon Barkley",
    "scantling": "Marquez Valdes-Scantling", "sexy wexy burkhead": "Rex Burkhead",
    "shultz": "Dalton Schultz", "skateboo": "Cam Skattebo", "tb12": "Tom Brady",
    "tet": "Tetairoa McMillan", "theilen": "Adam Thielen", "thicc boi mevis": "Harrison Mevis",
    "tiereek": "Tyreek Hill", "treveyon": "TreVeyon Henderson", "tua": "Tua Tagovailoa",
    "tyler allgerierererer": "Tyler Allgeier", "tyreek": "Tyreek Hill",
    "valzed sacatling": "Marquez Valdes-Scantling", "vinateri": "Adam Vinatieri",
    "wandale": "Wan'Dale Robinson", "wft dst": "Commanders D/ST", "zeke": "Ezekiel Elliott",
    "zuerlin": "Greg Zuerlein",
}
# ADP list spellings -> ESPN spellings (both squashed by `_adp_key`).
ADP_ALIASES = {
    "robbyanderson": "robbiechosen",
    "marquisebrown": "hollywoodbrown",
    "williamfuller": "willfuller",
    "chigoziemokonkwo": "chigokonkwo",
}


def letter(z: float) -> str:
    for cut, grade in LETTER_CUTS:
        if z >= cut:
            return grade
    return "F"


def nfl_weeks(year: int) -> int:
    return 17 if year <= 2020 else 18


# --- building the snapshot -------------------------------------------------


def _sheet_key(text: str) -> str:
    text = text.lower().replace("’", "'")
    text = re.sub(r"\b(jr|sr|ii|iii|iv)\b\.?", "", text)
    return re.sub(r"[^a-z0-9 ]", "", text).strip()


def _owner_tag(raw: str) -> tuple[str, str | None]:
    """'Name (Josh)' or "Josh's pick Name" -> (Name, Josh): a pick traded to someone else."""
    text = raw.strip()
    match = re.match(r"^(\w+)'s?\s+pick\s+(.*)$", text, re.I)
    if match and match.group(1).lower() in SHEET_PEOPLE:
        return match.group(2), SHEET_PEOPLE[match.group(1).lower()]
    match = re.search(r"\(\s*(\w+)(?:'s pick)?\s*\)", text, re.I)
    if match and match.group(1).lower() in SHEET_PEOPLE:
        return re.sub(r"\(.*?\)", "", text).strip(), SHEET_PEOPLE[match.group(1).lower()]
    return re.sub(r"\(.*?\)", "", text).strip(), None


def read_boards(path: str, years: range) -> dict[int, dict[str, Any]]:
    """Each year's '<year> Draft' tab: a column per person, a row per round, snake order."""
    import openpyxl  # type: ignore[import-untyped]

    book = openpyxl.load_workbook(path, read_only=True)
    boards = {}
    for year in years:
        if f"{year} Draft" not in book.sheetnames:
            continue
        rows = [list(row) for row in book[f"{year} Draft"].iter_rows(values_only=True)]
        people = [SHEET_PEOPLE[str(c).strip().lower()] for c in rows[0][1:] if c not in (None, "")]
        size = len(people)
        picks = []
        draft_round = 0
        for row in rows[1:]:
            first = row[0]
            if not (
                isinstance(first, (int, float))
                or (isinstance(first, str) and first.startswith("=A"))
            ):
                continue
            draft_round += 1
            for column in range(size):
                cell = row[1 + column] if 1 + column < len(row) else None
                if cell is None or not str(cell).strip():
                    continue
                name, owner = _owner_tag(str(cell))
                slot = column if draft_round % 2 == 1 else size - 1 - column
                picks.append(
                    {
                        "round": draft_round,
                        "overall": (draft_round - 1) * size + slot + 1,
                        "owner": owner or people[column],
                        "traded": owner is not None and owner != people[column],
                        "raw": str(cell).strip(),
                        "name": name,
                    }
                )
        boards[year] = {"people": people, "picks": picks}
    return boards


def _matcher(players: list[tuple[int, str, str, float]]) -> Any:
    """Sheet text -> (id, ESPN name, position), most points first when names collide."""
    full: dict[str, list[tuple[int, str, str, float]]] = defaultdict(list)
    for player in players:
        full[_sheet_key(player[1])].append(player)
    names = list(full)
    by_last: dict[str, list[str]] = defaultdict(list)
    for key in names:
        if key.split():
            by_last[key.split()[-1]].append(key)

    def best(keys: list[str]) -> tuple[int, str, str, float]:
        return max((p for key in keys for p in full[key]), key=lambda p: p[3])

    def find(raw: str) -> tuple[int, str, str, float] | None:
        key = _sheet_key(raw)
        if key in SHEET_ALIASES:
            targets = [_sheet_key(name) for name in SHEET_ALIASES[key].split("|")]
            key = next((target for target in targets if target in full), targets[0])
        words = key.split()
        dst = words and (words[-1] in ("d", "dst", "def", "defense") or "dst" in key)
        if words and (dst or len(words) == 1) and words[0] in SHEET_TEAMS:
            team = _sheet_key(f"{SHEET_TEAMS[words[0]]} D/ST")
            if team in full:
                return best([team])
        if key in full:
            return best([key])
        if len(words) == 1 and by_last.get(words[0]):
            return best(sorted(by_last[words[0]], key=lambda k: -max(p[3] for p in full[k]))[:1])
        if len(words) >= 2 and words[-1] in by_last:
            same = [k for k in by_last[words[-1]] if k[0] == words[0][0]]
            if len(same) == 1:
                return best(same)
        close = difflib.get_close_matches(key, names, n=1, cutoff=0.82)
        return best(close) if close else None

    return find


def fetch_adp(year: int) -> list[list[Any]]:
    """PPR ADP, with half-PPR then standard filling in players the PPR list lacks."""
    import requests  # type: ignore[import-untyped]

    listed: dict[str, list[Any]] = {}
    for fmt in ADP_FORMATS:
        data = requests.get(ADP_URL.format(fmt=fmt, year=year), timeout=30).json()
        for player in data.get("players", []):
            key = _adp_key(player["name"])
            if key not in listed:
                listed[key] = [player["name"], player["position"], float(player["adp"])]
    return sorted(listed.values(), key=lambda row: row[2])


def build_draft_snapshot(
    sheet_path: str, seasons: dict[int, PlayerSeason], adp: dict[int, list[list[Any]]]
) -> dict[str, Any]:
    years: dict[str, Any] = {}
    for year, board in read_boards(sheet_path, range(FIRST_DRAFT_YEAR, max(seasons) + 1)).items():
        season = seasons[year]
        names = {pid: (name, pos) for pid, name, pos in season.players}
        players = [
            (pid, names.get(pid, ("", ""))[0], names.get(pid, ("", ""))[1], pts)
            for pid, pts, _games in season.totals
            if pid in names
        ]
        find = _matcher(players)
        picks = []
        for pick in board["picks"]:
            hit = find(pick["name"])
            picks.append(
                [pick["round"], pick["overall"], pick["owner"], int(pick["traded"]), pick["raw"],
                 hit[0] if hit else None, hit[1] if hit else pick["name"], hit[2] if hit else ""]
            )
        years[str(year)] = {"people": board["people"], "picks": picks, "adp": adp.get(year, [])}
    return {"years": years}


# --- grading ---------------------------------------------------------------


def _adp_key(name: str) -> str:
    text = name.lower().replace("'", "").replace(".", "")
    text = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b", "", text)
    return re.sub(r"[^a-z]", "", text)


def _group(position: str) -> str:
    return "skill" if position in SKILL else "kdst"


@dataclass
class _Pick:
    year: int
    size: int
    round: int
    overall: int
    owner: str
    traded: bool
    player_id: int | None
    player: str
    position: str
    points: float
    games: int
    par: float
    expected: float = 0.0
    adp: float | None = None
    listed: bool = False
    day: float | None = None
    market: float | None = None
    per_game: float | None = None

    @property
    def value(self) -> float:
        return self.par - self.expected


def _replacement(season: PlayerSeason, size: int) -> dict[str, float]:
    """Points of the best player left at each position once every team fills its lineup."""
    positions = {pid: pos for pid, _name, pos in season.players}
    by_pos: dict[str, list[float]] = defaultdict(list)
    for pid, pts, _games in sorted(season.totals, key=lambda row: -row[1]):
        by_pos[positions.get(pid, "")].append(pts)
    need = {"QB": size, "RB": 2 * size, "WR": 2 * size, "TE": size, "K": size, "D/ST": size}
    flex = ("RB", "WR") if season.year <= 2021 else ("RB", "WR", "TE")
    pool = sorted(
        ((pts, pos) for pos in flex for pts in by_pos[pos][need[pos]:]), reverse=True
    )[:size]
    for _pts, pos in pool:
        need[pos] += 1
    return {
        pos: (by_pos[pos][need[pos]] if len(by_pos[pos]) > need[pos] else 0.0) for pos in need
    }


def _kernel(points: list[tuple[float, float]], x: float, width: float) -> float:
    weights = [(math.exp(-(((at - x) / width) ** 2) / 2), value) for at, value in points]
    total = sum(w for w, _v in weights)
    return sum(w * v for w, v in weights) / total if total else 0.0


def _season_weeks(year: int, season: PlayerSeason, current: int) -> int:
    if year < current:
        return nfl_weeks(year)
    played = [week for _pid, weeks in season.points for week, _pts in weeks]
    return max(played) if played else 1


def draft_view(
    snapshot: dict[str, Any],
    seasons: dict[int, PlayerSeason],
    records: dict[int, Any],
    current_year: int,
) -> dict[str, Any]:
    """Grades for every drafted team and pick, plus the career table, hit lists and scatter."""
    picks: list[_Pick] = []
    weeks_of: dict[int, int] = {}
    reps: dict[int, dict[str, float]] = {}
    adp_lists: dict[int, list[list[Any]]] = {}
    for year_text, board in snapshot.get("years", {}).items():
        year = int(year_text)
        season = seasons.get(year)
        if season is None:
            continue
        size = len(board["people"])
        weeks = _season_weeks(year, season, current_year)
        weeks_of[year] = weeks
        reps[year] = _replacement(season, size)
        adp_lists[year] = board.get("adp", [])
        totals = {pid: (pts, games) for pid, pts, games in season.totals}
        for draft_round, overall, owner, traded, _raw, pid, name, pos in board["picks"]:
            if pos not in reps[year]:
                continue
            pts, games = totals.get(pid, (0.0, 0)) if pid is not None else (0.0, 0)
            picks.append(
                _Pick(year, size, draft_round, overall, owner, bool(traded), pid, name, pos,
                      pts, games, (pts - reps[year][pos]) / weeks)
            )

    done = [p for p in picks if p.year < current_year]
    curves = {
        group: [(float(p.overall), p.par) for p in done if _group(p.position) == group]
        for group in ("skill", "kdst")
    }
    for pick in picks:
        pick.expected = _kernel(curves[_group(pick.position)], pick.overall, SLOT_BANDWIDTH)

    market = _market(done, seasons, reps, adp_lists, weeks_of)
    for year, rows in adp_lists.items():
        listed: dict[tuple[str, str], float] = {}
        for name, pos, at in rows:
            listed.setdefault((_adp_key(name), pos), at)
        past_end = max((row[2] for row in rows), default=200.0) + 1
        for pick in (p for p in picks if p.year == year and p.position in SKILL):
            key = _adp_key(pick.player)
            found = listed.get((key, pick.position))
            if found is None:
                found = listed.get((ADP_ALIASES.get(key, ""), pick.position))
            pick.listed = found is not None
            adp = found if found is not None else past_end
            pick.adp = adp
            predicted = _kernel(market[pick.position], adp, 6 + adp / 10)
            pick.day = predicted - pick.expected
            pick.market = pick.par - predicted
            if pick.games >= MIN_GAMES:
                weeks = weeks_of[year]
                games_in_season = weeks - 1
                par_game = pick.points / pick.games - reps[year][pick.position] / games_in_season
                pick.per_game = par_game - pick.expected * weeks / games_in_season

    teams = _teams(picks, records, current_year)
    return {
        "years": _years(picks, teams),
        "career": _career(teams, current_year),
        "lists": _hit_lists(done),
        "scatter": [
            [round(t["score"], 1), round(t["pfw_vs"], 1)]
            for t in teams.values()
            if t["year"] < current_year and t.get("pfw_vs") is not None
        ],
        "r_pf": round(_within_year_corr(teams, "pfw_vs", current_year), 2),
        "r_win": round(_within_year_corr(teams, "win_pct", current_year), 2),
        "current": current_year,
        "weeks": weeks_of.get(current_year, 0),
    }


def _market(
    done: list[_Pick],
    seasons: dict[int, PlayerSeason],
    reps: dict[int, dict[str, float]],
    adp_lists: dict[int, list[list[Any]]],
    weeks_of: dict[int, int],
) -> dict[str, list[tuple[float, float]]]:
    """(ADP, points/week above replacement) for every listed player in finished seasons."""
    years = sorted({p.year for p in done})
    points: dict[str, list[tuple[float, float]]] = {pos: [] for pos in SKILL}
    for year in years:
        season = seasons[year]
        names = {pid: (name, pos) for pid, name, pos in season.players}
        espn: dict[tuple[str, str], float] = {}
        for pid, pts, _games in season.totals:
            name, pos = names.get(pid, ("", ""))
            espn.setdefault((_adp_key(name), pos), pts)
        for name, pos, adp in adp_lists.get(year, []):
            if pos not in SKILL:
                continue
            key = _adp_key(name)
            scored = espn.get((key, pos), espn.get((ADP_ALIASES.get(key, ""), pos)))
            if scored is not None:
                points[pos].append((adp, (scored - reps[year][pos]) / weeks_of[year]))
    return points


def _teams(picks: list[_Pick], records: dict[int, Any], current: int) -> dict[tuple[int, str], Any]:
    teams: dict[tuple[int, str], dict[str, Any]] = {}
    for pick in picks:
        team = teams.setdefault(
            (pick.year, pick.owner),
            {"year": pick.year, "person": pick.owner, "score": 0.0, "day": 0.0},
        )
        team["score"] += pick.value
        team["day"] += pick.day or 0.0
    for year in {t["year"] for t in teams.values()}:
        group = [t for t in teams.values() if t["year"] == year]
        for key in ("score", "day"):
            mean = statistics.mean(t[key] for t in group)
            for team in group:
                team[key] -= mean
    past = [t for t in teams.values() if t["year"] < current]
    sd = statistics.pstdev([t["score"] for t in past]) if len(past) > 1 else 1.0
    sd_day = statistics.pstdev([t["day"] for t in past]) if len(past) > 1 else 1.0
    now = [t for t in teams.values() if t["year"] == current]
    sd_now = statistics.pstdev([t["score"] for t in now]) if len(now) > 1 else sd
    for team in teams.values():
        team["z"] = team["score"] / ((sd_now if team["year"] == current else sd) or 1.0)
        team["grade"] = letter(team["z"])
        team["day_z"] = team["day"] / (sd_day or 1.0)
        team["day_grade"] = letter(team["day_z"])
        record = records.get(team["year"])
        found = next(
            (t for t in getattr(record, "teams", ()) if t.person == team["person"]), None
        )
        if record is not None and found is not None and team["year"] < current and record.weeks:
            weeks = len(record.weeks)
            average = statistics.mean(t.points_for for t in record.teams) / weeks
            team["wins"], team["losses"] = found.wins, found.losses
            team["pfw_vs"] = found.points_for / weeks - average
            games = found.wins + found.losses + found.ties
            team["win_pct"] = found.wins / games if games else 0.0
    return teams


def _within_year_corr(teams: dict[tuple[int, str], Any], key: str, current: int) -> float:
    xs: list[float] = []
    ys: list[float] = []
    for year in sorted({t["year"] for t in teams.values() if t["year"] < current}):
        group = [t for t in teams.values() if t["year"] == year and t.get(key) is not None]
        if len(group) < 2:
            continue
        mx = statistics.mean(t["score"] for t in group)
        my = statistics.mean(t[key] for t in group)
        xs += [t["score"] - mx for t in group]
        ys += [t[key] - my for t in group]
    top = sum(a * b for a, b in zip(xs, ys, strict=True))
    bottom = math.sqrt(sum(a * a for a in xs) * sum(b * b for b in ys))
    return top / bottom if bottom else 0.0


def _rounded(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


def _years(picks: list[_Pick], teams: dict[tuple[int, str], Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for year in sorted({p.year for p in picks}, reverse=True):
        group = sorted(
            (t for t in teams.values() if t["year"] == year), key=lambda t: -t["score"]
        )
        index = {t["person"]: i for i, t in enumerate(group)}
        out[str(year)] = {
            "teams": [
                {
                    "person": t["person"],
                    "grade": t["grade"],
                    "value": round(t["score"], 1),
                    "wins": t.get("wins"),
                    "losses": t.get("losses"),
                    "day_grade": t["day_grade"],
                    "day": round(t["day"], 1),
                }
                for t in group
            ],
            "picks": [
                [
                    index[p.owner], p.round, p.overall, p.player, p.position,
                    round(p.points), round(p.value, 1), int(p.traded),
                    (None if p.position not in SKILL else (int(p.adp or 0) if p.listed else 0)),
                    _rounded(p.day), _rounded(p.market), p.games, _rounded(p.per_game),
                    p.player_id,
                ]
                for p in sorted(picks, key=lambda p: p.overall)
                if p.year == year
            ],
            "size": max(p.size for p in picks if p.year == year),
        }
    return out


def _career(teams: dict[tuple[int, str], Any], current: int) -> list[list[Any]]:
    people: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for team in teams.values():
        if team["year"] < current:
            people[team["person"]].append(team)
    rows = []
    for person, drafts in people.items():
        best = max(drafts, key=lambda t: t["z"])
        rows.append(
            [
                person,
                letter(statistics.mean(t["z"] for t in drafts)),
                letter(statistics.mean(t["day_z"] for t in drafts)),
                len(drafts),
                sum(1 for t in drafts if t["grade"].startswith("A")),
                best["grade"],
                best["year"],
                round(statistics.mean(t["z"] for t in drafts), 2),
            ]
        )
    rows.sort(key=lambda row: -row[-1])
    return rows


def _hit_lists(done: list[_Pick]) -> dict[str, list[list[Any]]]:
    def row(pick: _Pick, value: float | None) -> list[Any]:
        adp = int(pick.adp) if pick.listed and pick.adp is not None else 0
        return [pick.year, pick.owner, pick.round, pick.player, pick.position,
                round(value or 0.0, 1), adp, pick.player_id]

    skill = [p for p in done if p.day is not None]
    lists: dict[str, list[tuple[_Pick, float | None]]] = {
        "steals": [(p, p.value) for p in sorted(done, key=lambda p: -p.value)],
        "busts": [(p, p.value) for p in sorted((p for p in done if p.round <= 3),
                                                key=lambda p: p.value)],
        "values": [(p, p.day) for p in sorted(skill, key=lambda p: -(p.day or 0))],
        "reaches": [(p, p.day) for p in sorted(skill, key=lambda p: p.day or 0)],
    }
    out = {}
    for key, ordered in lists.items():
        out[key] = [row(p, v) for p, v in ordered[:HIT_LIST]]
        out[f"{key}_no_qb"] = [row(p, v) for p, v in ordered if p.position != "QB"][:HIT_LIST]
    return out


def load_draft_snapshot(text: str) -> dict[str, Any]:
    data = json.loads(text)
    return data if isinstance(data, dict) else {"years": {}}
