"""Weekly recap: headline cards and a short write-up built from one week's box scores.

The write-up is a template filled with the week's numbers; nothing is generated
outside the app. The bench blunder only counts a bench player who could legally
have filled that starter's slot.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from constants import NON_STARTER_SLOTS
from league_moves import best_assignment
from league_players import FIRST_WEEKLY_YEAR, _eligible
from league_rules import (
    fifth_place_week,
    playoff_game_week,
    playoff_round_name,
    regular_weeks_for,
    rules_for,
)

_BLUNDER_LINE = re.compile(
    r"^(?P<bench>.+) \((?P<bench_pos>[^)]+)\) scored (?P<bench_points>\d+(?:\.\d+)?) "
    r"on the bench while (?P<starter>.+) \((?P<starter_pos>[^)]+)\) started and scored "
    r"(?P<starter_points>\d+(?:\.\d+)?)$"
)


@dataclass(frozen=True)
class RecapCard:
    label: str
    big: str
    small: str
    wide: bool = False

    def parsed_moves(self) -> tuple[RecapMove, ...]:
        """The saved sentence, split into the two players and the points they scored.

        A week that was saved before the move list existed still has this sentence.
        A line that does not match stays on the card as text.
        """
        if self.label != "Bench blunder":
            return ()
        found: list[RecapMove] = []
        for raw in self.small.splitlines():
            line = raw.strip()
            if not line:
                continue
            match = _BLUNDER_LINE.match(line)
            if match is None:
                return ()
            found.append(
                RecapMove(
                    match.group("bench"),
                    match.group("bench_pos"),
                    float(match.group("bench_points")),
                    match.group("starter"),
                    match.group("starter_pos"),
                    float(match.group("starter_points")),
                )
            )
        return tuple(found)


@dataclass(frozen=True)
class RecapMove:
    bench: str
    bench_pos: str
    bench_points: float
    starter: str
    starter_pos: str
    starter_points: float

    def line(self) -> str:
        return (
            f"{self.bench} ({self.bench_pos}) scored {_one(self.bench_points)} on the bench "
            f"while {self.starter} ({self.starter_pos}) started and scored "
            f"{_one(self.starter_points)}"
        )


@dataclass(frozen=True)
class RecapBlunder:
    person: str
    left: float
    moves: tuple[RecapMove, ...]


@dataclass(frozen=True)
class RecapScore:
    person: str
    score: float


@dataclass(frozen=True)
class RecapGame:
    win: str
    lose: str
    win_score: float
    lose_score: float


@dataclass(frozen=True)
class Recap:
    week: int
    summary: str
    cards: tuple[RecapCard, ...]
    blunders: tuple[RecapBlunder, ...] = ()
    scores: tuple[RecapScore, ...] = ()
    games: tuple[RecapGame, ...] = ()


def _move_row(move: RecapMove) -> dict[str, Any]:
    return {
        "bench": move.bench,
        "bench_points": move.bench_points,
        "bench_pos": move.bench_pos,
        "starter": move.starter,
        "starter_points": move.starter_points,
        "starter_pos": move.starter_pos,
    }


def dump_recaps(recaps: dict[tuple[int, int], Recap]) -> str:
    """Finished weeks, keyed by year then week. A finished week is safe to keep."""
    years: dict[str, dict[str, Any]] = {}
    for (year, week), recap in sorted(recaps.items()):
        row: dict[str, Any] = {
            "week": recap.week,
            "summary": recap.summary,
            "cards": [
                {"label": card.label, "big": card.big, "small": card.small, "wide": card.wide}
                for card in recap.cards
            ],
        }
        if recap.blunders:
            row["blunders"] = [
                {
                    "left": item.left,
                    "moves": [_move_row(move) for move in item.moves],
                    "person": item.person,
                }
                for item in recap.blunders
            ]
        if recap.scores:
            row["scores"] = [
                {"person": item.person, "score": item.score} for item in recap.scores
            ]
        if recap.games:
            row["games"] = [
                {
                    "lose": game.lose,
                    "lose_score": game.lose_score,
                    "win": game.win,
                    "win_score": game.win_score,
                }
                for game in recap.games
            ]
        years.setdefault(str(year), {})[str(week)] = row
    return json.dumps(years, indent=2, sort_keys=True) + "\n"


def load_recaps(text: str) -> dict[tuple[int, int], Recap]:
    loaded: dict[tuple[int, int], Recap] = {}
    raw = json.loads(text)
    if not isinstance(raw, dict):
        return loaded
    for year_text, weeks in raw.items():
        if not isinstance(weeks, dict):
            continue
        year = int(year_text)
        for week_text, data in weeks.items():
            if not isinstance(data, dict):
                continue
            cards = tuple(
                RecapCard(
                    label=str(card["label"]),
                    big=str(card["big"]),
                    small=str(card["small"]),
                    wide=bool(card.get("wide", False)),
                )
                for card in data.get("cards", [])
                if isinstance(card, dict)
            )
            week = int(data.get("week", week_text))
            loaded[(year, week)] = Recap(
                week,
                str(data.get("summary", "")),
                cards,
                _loaded_blunders(data.get("blunders")),
                _loaded_scores(data.get("scores")),
                _loaded_games(data.get("games")),
            )
    return loaded


def _loaded_blunders(raw: Any) -> tuple[RecapBlunder, ...]:
    if not isinstance(raw, list):
        return ()
    found: list[RecapBlunder] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        moves: list[RecapMove] = []
        for move in item.get("moves") or ():
            if not isinstance(move, dict):
                continue
            moves.append(
                RecapMove(
                    str(move.get("bench", "")),
                    str(move.get("bench_pos", "")),
                    float(move.get("bench_points", 0) or 0),
                    str(move.get("starter", "")),
                    str(move.get("starter_pos", "")),
                    float(move.get("starter_points", 0) or 0),
                )
            )
        found.append(
            RecapBlunder(str(item.get("person", "")), float(item.get("left", 0) or 0), tuple(moves))
        )
    return tuple(found)


def _loaded_scores(raw: Any) -> tuple[RecapScore, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(
        RecapScore(str(item.get("person", "")), float(item.get("score", 0) or 0))
        for item in raw
        if isinstance(item, dict)
    )


def _loaded_games(raw: Any) -> tuple[RecapGame, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(
        RecapGame(
            str(item.get("win", "")),
            str(item.get("lose", "")),
            float(item.get("win_score", 0) or 0),
            float(item.get("lose_score", 0) or 0),
        )
        for item in raw
        if isinstance(item, dict)
    )


@dataclass(frozen=True)
class _Side:
    person: str
    score: float
    projected: float
    lineup: tuple[Any, ...]


@dataclass(frozen=True)
class _Game:
    win: _Side
    lose: _Side

    @property
    def margin(self) -> float:
        return self.win.score - self.lose.score


def _one(value: float) -> str:
    return f"{value:.1f}"


def _points(player: Any) -> float:
    return float(getattr(player, "points", 0) or 0)


def _starters(lineup: tuple[Any, ...]) -> list[Any]:
    return [player for player in lineup if player.slot_position not in NON_STARTER_SLOTS]


def _side(team: Any, score: float, lineup: list[Any], weekly_score: bool, people: Any) -> _Side:
    starters = _starters(tuple(lineup))
    if not weekly_score:
        score = sum(_points(player) for player in starters)
    projected = sum(float(getattr(player, "projected_points", 0) or 0) for player in starters)
    return _Side(people(team), round(score, 2), round(projected, 2), tuple(lineup))


def playing_boxes(boxes: list[Any], sitting: frozenset[int] | set[int] | None = None) -> list[Any]:
    """Boxes for teams who have a real game. Playoff byes are left out."""
    if not sitting:
        return boxes
    kept: list[Any] = []
    for box in boxes:
        home = getattr(getattr(box, "home_team", None), "team_id", None)
        away = getattr(getattr(box, "away_team", None), "team_id", None)
        if home in sitting or away in sitting:
            continue
        kept.append(box)
    return kept


def week_complete(boxes: list[Any], sitting: frozenset[int] | set[int] | None = None) -> bool:
    """Every started player's game is over (players on bye don't count)."""
    for box in playing_boxes(boxes, sitting):
        for lineup in (box.home_lineup, box.away_lineup):
            for player in _starters(tuple(lineup)):
                if getattr(player, "on_bye_week", False):
                    continue
                if int(getattr(player, "game_played", 100) or 0) < 100:
                    return False
    return True


@dataclass(frozen=True)
class _Spot:
    name: str
    position: str
    slot: str
    points: float
    eligible: tuple[str, ...]


def _same_position(bench: _Spot, starter: _Spot) -> bool:
    return bool(bench.position) and bench.position == starter.position


def _share_slot(bench: _Spot, starter: _Spot) -> bool:
    skip = set(NON_STARTER_SLOTS) | {""}
    return bool((set(bench.eligible) - skip) & (set(starter.eligible) - skip))


def _pair_switches(
    incoming: list[_Spot], outgoing: list[_Spot]
) -> list[tuple[_Spot, _Spot]]:
    """Pair each bench player with the starter he replaces.

    Same position first, so a running back replaces a running back. A slide that
    only frees a slot is what is left, and that line names the starter who sits.
    """
    waiting = list(incoming)
    sitting = list(outgoing)
    pairs: list[tuple[_Spot, _Spot]] = []

    def pull(matches: Callable[[_Spot, _Spot], bool]) -> None:
        still: list[_Spot] = []
        for bench in waiting:
            options = [row for row in sitting if matches(bench, row)]
            if not options:
                still.append(bench)
                continue
            found = min(options, key=lambda row: (row.points, row.name))
            sitting.remove(found)
            pairs.append((bench, found))
        waiting[:] = still

    pull(_same_position)
    pull(_share_slot)
    pull(lambda _bench, _starter: True)
    return pairs


def _lineup_moves(rows: list[_Spot]) -> tuple[float, tuple[RecapMove, ...]] | None:
    """Points the best legal lineup adds, and each bench player it brings in.

    Each line is one switch. The gaps add up to the headline, including a slide
    that frees a slot.
    """
    starters = [row for row in rows if row.slot and row.slot not in NON_STARTER_SLOTS]
    if not starters:
        return None
    slots = dict(Counter(row.slot for row in starters))
    usable = [row for row in rows if row.slot not in ("IR", "IR+")]
    chosen = [
        usable[index]
        for index in best_assignment([(row.eligible, row.points) for row in usable], slots)
    ]
    left = round(sum(row.points for row in chosen) - sum(row.points for row in starters), 2)
    if left <= 0:
        return None
    starter_ids = {id(row) for row in starters}
    chosen_ids = {id(row) for row in chosen}
    incoming = sorted(
        (row for row in chosen if id(row) not in starter_ids),
        key=lambda row: -row.points,
    )
    outgoing = [row for row in starters if id(row) not in chosen_ids]
    moves = [
        RecapMove(
            bench.name,
            bench.position,
            bench.points,
            starter.name,
            starter.position,
            starter.points,
        )
        for bench, starter in _pair_switches(incoming, outgoing)
    ]
    moves = [
        move for move in moves if round(move.bench_points - move.starter_points, 2) != 0
    ]
    if not moves:
        return None
    moves.sort(key=lambda move: -(move.bench_points - move.starter_points))
    return left, tuple(moves)


def _blunder_card(person: str, left: float, moves: tuple[RecapMove, ...]) -> RecapCard:
    return RecapCard(
        "Bench blunder",
        f"{person} left {_one(left)} on the bench",
        "\n".join(move.line() for move in moves),
        wide=True,
    )


def _bench_blunder(side: _Side) -> tuple[float, tuple[RecapMove, ...]] | None:
    spots = [
        _Spot(
            str(getattr(player, "name", "") or ""),
            str(getattr(player, "position", "") or ""),
            str(getattr(player, "slot_position", "") or ""),
            _points(player),
            tuple(getattr(player, "eligibleSlots", ()) or ()),
        )
        for player in side.lineup
    ]
    return _lineup_moves(spots)


def week_recap(
    boxes: list[Any],
    week: int,
    year: int,
    regular_season_weeks: int,
    weekly_score: bool,
    people: Any,
    sitting: frozenset[int] | set[int] | None = None,
) -> Recap | None:
    """weekly_score: ESPN's matchup score is this week's alone (not a two-week total).

    people: team -> display name.
    sitting: teams on a playoff bye. Their ESPN pairing is not a game.
    """
    games: list[_Game] = []
    sides: list[_Side] = []
    for box in playing_boxes(boxes, sitting):
        if not box.home_team or not box.away_team:
            continue
        home = _side(box.home_team, box.home_score, box.home_lineup, weekly_score, people)
        away = _side(box.away_team, box.away_score, box.away_lineup, weekly_score, people)
        sides += [home, away]
        games.append(_Game(home, away) if home.score >= away.score else _Game(away, home))
    if not games:
        return None

    top = max(sides, key=lambda side: side.score)
    low = min(sides, key=lambda side: side.score)
    blowout = max(games, key=lambda game: game.margin)
    close = min(games, key=lambda game: game.margin)
    players = [
        (player, side) for side in sides for player in _starters(side.lineup)
    ]
    star, star_side = max(players, key=lambda item: _points(item[0]))
    found: list[RecapBlunder] = []
    for side in sides:
        got = _bench_blunder(side)
        if got is None:
            continue
        left, moves = got
        found.append(RecapBlunder(side.person, left, moves))

    cards = [
        RecapCard("Top score", f"{top.person} {_one(top.score)}", "Highest of the week"),
        RecapCard("Low score", f"{low.person} {_one(low.score)}", "Lowest of the week"),
        RecapCard(
            "Blowout",
            f"{blowout.win.person} by {_one(blowout.margin)}",
            f"{_one(blowout.win.score)}–{_one(blowout.lose.score)} over {blowout.lose.person}",
        ),
        RecapCard(
            "Nail-biter",
            f"{close.win.person} by {_one(close.margin)}",
            f"{_one(close.win.score)}–{_one(close.lose.score)} over {close.lose.person}",
        ),
        RecapCard(
            "Player of the week",
            f"{star.name} {_one(_points(star))}",
            f"{star.position} · {star_side.person}",
        ),
    ]
    if found:
        worst = max(found, key=lambda item: item.left)
        cards.append(_blunder_card(worst.person, worst.left, worst.moves))

    beat = top.score - top.projected
    parts = [
        f"{top.person} put up the week's best score at {_one(top.score)}"
        + (f", beating ESPN's projection by {_one(beat)}." if beat > 0 else ".")
    ]
    if blowout is close:
        parts.append(
            f"{blowout.win.person} beat {blowout.lose.person} by {_one(blowout.margin)}."
        )
    else:
        parts.append(
            f"{blowout.win.person} ran away from {blowout.lose.person} by "
            f"{_one(blowout.margin)}, while {close.win.person} edged {close.lose.person} by "
            f"{_one(close.margin)}."
        )
    parts.append(f"{low.person} bottomed out at {_one(low.score)}.")
    if rules_for(year).top_half_game and week <= regular_season_weeks and len(sides) >= 2:
        ordered = sorted((side.score for side in sides), reverse=True)
        parts.append(f"You needed {_one(ordered[len(ordered) // 2 - 1])} for the top-half win.")
    return Recap(
        week,
        " ".join(parts),
        tuple(cards),
        tuple(sorted(found, key=lambda item: -item.left)),
        tuple(RecapScore(side.person, side.score) for side in sides),
        tuple(
            RecapGame(game.win.person, game.lose.person, game.win.score, game.lose.score)
            for game in games
        ),
    )


_SCORE_RE = re.compile(r"^(?P<name>.*) (?P<value>\d+\.\d+)$")
_BY_RE = re.compile(r"^(?P<name>.*) by (?P<value>\d+\.\d+)$")
_LEFT_RE = re.compile(r"^(?P<name>.*) left (?P<value>\d+\.\d+) on the bench$")


def _named(text: str, pattern: re.Pattern[str]) -> tuple[str, float] | None:
    match = pattern.match(text.strip())
    if match is None:
        return None
    return match.group("name"), float(match.group("value"))


@dataclass(frozen=True)
class PotwScore:
    week: int
    points: float
    manager: str


@dataclass(frozen=True)
class ManagerLine:
    person: str
    top: int
    low: int
    blowout: int
    closest: int
    potw: int
    blunders: int
    blunder_points: float


@dataclass(frozen=True)
class PlayerLine:
    player: str
    times: int
    scores: tuple[PotwScore, ...]


@dataclass(frozen=True)
class WeekHigh:
    week: int
    person: str
    points: float


@dataclass(frozen=True)
class SeasonCounts:
    managers: tuple[ManagerLine, ...]
    players: tuple[PlayerLine, ...]
    highs: tuple[WeekHigh, ...]
    lows: tuple[WeekHigh, ...]


def season_counts(recaps: list[Recap], regular: int = 0) -> SeasonCounts:
    """How often each weekly recap result happened.

    Blowout counts the winner of that week's largest margin. Closest counts the
    winner of that week's closest game. Blunders count every manager who left
    points on the bench that week, and blunder points add those gaps. A week
    saved with only the one card still counts that card.
    Highs are each week's top score, highest first. Lows are each week's lowest
    score, lowest first. Playoff weeks stay out when regular is set: high score,
    low score, and player of the week are regular-season stats.
    """
    if regular:
        recaps = [recap for recap in recaps if recap.week <= regular]
    top: Counter[str] = Counter()
    low: Counter[str] = Counter()
    blowout: Counter[str] = Counter()
    closest: Counter[str] = Counter()
    potw: Counter[str] = Counter()
    blunders: Counter[str] = Counter()
    blunder_points: dict[str, float] = defaultdict(float)
    player_scores: dict[str, list[PotwScore]] = defaultdict(list)
    highs: list[WeekHigh] = []
    lows: list[WeekHigh] = []

    for recap in sorted(recaps, key=lambda item: item.week):
        cards = {card.label: card for card in recap.cards}
        counted = _named(cards["Top score"].big, _SCORE_RE) if "Top score" in cards else None
        if counted is not None:
            top[counted[0]] += 1
            highs.append(WeekHigh(recap.week, counted[0], counted[1]))
        counted = _named(cards["Low score"].big, _SCORE_RE) if "Low score" in cards else None
        if counted is not None:
            low[counted[0]] += 1
            lows.append(WeekHigh(recap.week, counted[0], counted[1]))
        counted = _named(cards["Blowout"].big, _BY_RE) if "Blowout" in cards else None
        if counted is not None:
            blowout[counted[0]] += 1
        counted = _named(cards["Nail-biter"].big, _BY_RE) if "Nail-biter" in cards else None
        if counted is not None:
            closest[counted[0]] += 1
        if "Player of the week" in cards:
            card = cards["Player of the week"]
            counted = _named(card.big, _SCORE_RE)
            if counted is not None:
                manager = card.small.split("·")[-1].strip()
                potw[manager] += 1
                player_scores[counted[0]].append(PotwScore(recap.week, counted[1], manager))
        if recap.blunders:
            for item in recap.blunders:
                blunders[item.person] += 1
                blunder_points[item.person] += item.left
        elif "Bench blunder" in cards:
            counted = _named(cards["Bench blunder"].big, _LEFT_RE)
            if counted is not None:
                blunders[counted[0]] += 1
                blunder_points[counted[0]] += counted[1]

    names = set(top) | set(low) | set(blowout) | set(closest) | set(potw) | set(blunders)
    managers = tuple(
        sorted(
            (
                ManagerLine(
                    person,
                    top[person],
                    low[person],
                    blowout[person],
                    closest[person],
                    potw[person],
                    blunders[person],
                    round(blunder_points[person], 1),
                )
                for person in names
            ),
            key=lambda row: (-row.top, row.person),
        )
    )
    players = tuple(
        sorted(
            (
                PlayerLine(
                    player,
                    len(scores),
                    tuple(sorted(scores, key=lambda score: score.week)),
                )
                for player, scores in player_scores.items()
            ),
            key=lambda row: (-row.times, row.player),
        )
    )
    ranked = tuple(sorted(highs, key=lambda row: (-row.points, row.week)))
    floor = tuple(sorted(lows, key=lambda row: (row.points, row.week)))
    return SeasonCounts(managers, players, ranked, floor)


@dataclass(frozen=True)
class _SavedPlayer:
    name: str
    position: str
    slot: str
    points: float


def _saved_blunder(
    rows: list[_SavedPlayer], slot_counts: dict[str, int]
) -> tuple[float, tuple[RecapMove, ...]] | None:
    """The live blunder, from a saved lineup. Position stands in for ESPN's eligible slots."""
    starters = [row for row in rows if row.slot and row.slot not in NON_STARTER_SLOTS]
    slots = dict(Counter(row.slot for row in starters))
    spots: list[_Spot] = []
    for row in rows:
        eligible = _eligible(row.position, slot_counts)
        if not eligible and row.slot in slots:
            eligible = (row.slot,)
        spots.append(_Spot(row.name, row.position, row.slot, row.points, eligible))
    return _lineup_moves(spots)


def recaps_from_record(record: Any, players: Any | None = None) -> list[Recap]:
    """Score cards from a saved season. Player of the week from 2018, when lineups start.

    From 2018 the saved slot and position rebuild the bench blunder. Before that, the
    lineup is not saved. Projected points are the actual score, so the write-up doesn't
    invent a projection.
    """
    people = {int(team.team_id): str(team.person) for team in record.teams}
    names = {
        int(player_id): (str(name), str(position))
        for player_id, name, position in getattr(players, "players", ()) or ()
    }
    slot_counts = {
        str(slot): int(count) for slot, count in getattr(players, "slots", ()) or ()
    }
    roster_by_week: dict[int, dict[int, list[_SavedPlayer]]] = {}
    starters_by_week: dict[int, list[tuple[int, int, float]]] = {}
    if int(record.year) >= FIRST_WEEKLY_YEAR:
        for week, team_id, player_id, slot, points in getattr(players, "weeks", ()) or ():
            name, position = names.get(int(player_id), ("", ""))
            row = _SavedPlayer(name, position, str(slot), float(points))
            roster_by_week.setdefault(int(week), {}).setdefault(int(team_id), []).append(row)
            if str(slot) not in NON_STARTER_SLOTS:
                starters_by_week.setdefault(int(week), []).append(
                    (int(team_id), int(player_id), float(points))
                )
    games_by_week: dict[int, list[Any]] = {}
    for game in record.games:
        if game.kind != "regular" or not str(game.label).startswith("Week "):
            continue
        try:
            number = int(str(game.label).split()[-1])
        except ValueError:
            continue
        games_by_week.setdefault(number, []).append(game)
    regular = max((int(week.week) for week in record.weeks), default=0)
    recaps: list[Recap] = []
    for week in sorted(record.weeks, key=lambda item: int(item.week)):
        sides = [
            (people[int(team)], float(score))
            for team, score in week.scores
            if int(team) in people
        ]
        margins: list[tuple[str, str, float, float, float]] = []
        for game in games_by_week.get(int(week.week), []):
            home = people.get(int(game.home))
            away = people.get(int(game.away))
            if home is None or away is None:
                continue
            home_score = float(game.home_score)
            away_score = float(game.away_score)
            if home_score >= away_score:
                margins.append((home, away, home_score, away_score, home_score - away_score))
            else:
                margins.append((away, home, away_score, home_score, away_score - home_score))
        if len(sides) < 2 or not margins:
            continue
        top = max(sides, key=lambda item: item[1])
        low = min(sides, key=lambda item: item[1])
        blowout = max(margins, key=lambda item: item[4])
        close = min(margins, key=lambda item: item[4])
        cards = [
            RecapCard("Top score", f"{top[0]} {_one(top[1])}", "Highest of the week"),
            RecapCard("Low score", f"{low[0]} {_one(low[1])}", "Lowest of the week"),
            RecapCard(
                "Blowout",
                f"{blowout[0]} by {_one(blowout[4])}",
                f"{_one(blowout[2])}–{_one(blowout[3])} over {blowout[1]}",
            ),
            RecapCard(
                "Nail-biter",
                f"{close[0]} by {_one(close[4])}",
                f"{_one(close[2])}–{_one(close[3])} over {close[1]}",
            ),
        ]
        starters = starters_by_week.get(int(week.week), [])
        if starters:
            team_id, player_id, points = max(starters, key=lambda item: item[2])
            name, position = names.get(player_id, ("Player", ""))
            person = people.get(team_id, "")
            cards.append(
                RecapCard(
                    "Player of the week",
                    f"{name} {_one(points)}",
                    f"{position} · {person}".strip(" ·"),
                )
            )
        week_blunders: list[RecapBlunder] = []
        for team_id, roster in roster_by_week.get(int(week.week), {}).items():
            blunder = _saved_blunder(roster, slot_counts)
            person_name = people.get(team_id, "")
            if blunder is None or not person_name:
                continue
            left, moves = blunder
            week_blunders.append(RecapBlunder(person_name, left, moves))
        if week_blunders:
            worst = max(week_blunders, key=lambda item: item.left)
            cards.append(_blunder_card(worst.person, worst.left, worst.moves))
        same = blowout[0] == close[0] and blowout[1] == close[1] and blowout[4] == close[4]
        parts = [f"{top[0]} put up the week's best score at {_one(top[1])}."]
        if same:
            parts.append(f"{blowout[0]} beat {blowout[1]} by {_one(blowout[4])}.")
        else:
            parts.append(
                f"{blowout[0]} ran away from {blowout[1]} by {_one(blowout[4])}, while "
                f"{close[0]} edged {close[1]} by {_one(close[4])}."
            )
        parts.append(f"{low[0]} bottomed out at {_one(low[1])}.")
        if rules_for(int(record.year)).top_half_game and int(week.week) <= regular and len(sides) >= 2:
            ordered = sorted((score for _person, score in sides), reverse=True)
            parts.append(f"You needed {_one(ordered[len(ordered) // 2 - 1])} for the top-half win.")
        recaps.append(
            Recap(
                int(week.week),
                " ".join(parts),
                tuple(cards),
                tuple(sorted(week_blunders, key=lambda item: -item.left)),
                tuple(RecapScore(person, score) for person, score in sides),
                tuple(
                    RecapGame(win, lose, win_score, lose_score)
                    for win, lose, win_score, lose_score, _margin in margins
                ),
            )
        )
    recaps.extend(
        _playoff_recaps(
            record,
            players,
            people,
            names,
            slot_counts,
            roster_by_week,
            starters_by_week,
        )
    )
    return recaps


def _label_week(year: int, label: str) -> int:
    """NFL week for a one-week playoff game, when the label or the round says it."""
    return playoff_game_week(year, label)


def _two_week_span(year: int, label: str) -> tuple[int, int] | None:
    """The two NFL weeks inside a 2012–2020 two-week round. The total itself stays out."""
    if "(2 weeks)" not in label or year >= 2021 or year < 2012:
        return None
    regular = regular_weeks_for(year)
    if label.startswith("Semifinal"):
        return regular + 1, regular + 2
    return regular + 3, regular + 4


def _week_sums(players: Any, week: int) -> dict[int, float]:
    sums: dict[int, float] = defaultdict(float)
    for row_week, team_id, _player_id, slot, points in getattr(players, "weeks", ()) or ():
        if int(row_week) != week or str(slot) in NON_STARTER_SLOTS:
            continue
        sums[int(team_id)] += float(points)
    return dict(sums)


def _fifth_place_people(record: Any, week: int) -> set[str]:
    """Managers in that week's 5th-place game. Those scores stay off the record boards."""
    people = {int(team.team_id): str(team.person) for team in record.teams}
    year = int(record.year)
    found: set[str] = set()
    for game in record.games:
        label = str(game.label)
        if not fifth_place_week(label) or playoff_game_week(year, label) != week:
            continue
        home = people.get(int(game.home))
        away = people.get(int(game.away))
        if home:
            found.add(home)
        if away:
            found.add(away)
    return found


def _without_fifth_place(
    record: Any,
    week: int,
    scores: list[tuple[str, float]],
    games: list[tuple[str, str, float, float]],
) -> tuple[list[tuple[str, float]], list[tuple[str, str, float, float]]]:
    sitting = _fifth_place_people(record, week)
    if not sitting:
        return scores, games
    kept_scores = [row for row in scores if row[0] not in sitting]
    kept_games = [game for game in games if game[0] not in sitting and game[1] not in sitting]
    return kept_scores, kept_games


def playoff_results(
    record: Any, players: Any | None
) -> dict[int, tuple[list[tuple[str, float]], list[tuple[str, str, float, float]]]]:
    """Playoff weeks for records. The 5th-place weeks stay on the week card only."""
    lined = playoff_weeks(record, players)
    if lined:
        kept: dict[int, tuple[list[tuple[str, float]], list[tuple[str, str, float, float]]]] = {}
        for week, (scores, games) in lined.items():
            scores, games = _without_fifth_place(record, week, scores, games)
            if len(scores) >= 2 and games:
                kept[week] = (scores, games)
        return kept
    people = {int(team.team_id): str(team.person) for team in record.teams}
    year = int(record.year)
    grouped: dict[int, tuple[list[tuple[str, float]], list[tuple[str, str, float, float]]]] = {}
    for game in record.games:
        if str(game.kind) == "regular" or _two_week_playoff(year, game):
            continue
        week = _label_week(year, str(game.label))
        home = people.get(int(game.home))
        away = people.get(int(game.away))
        if not week or home is None or away is None:
            continue
        scores, games = grouped.setdefault(week, ([], []))
        scores.append((home, float(game.home_score)))
        scores.append((away, float(game.away_score)))
        games.append((home, away, float(game.home_score), float(game.away_score)))
    kept = {}
    for week, (scores, games) in grouped.items():
        scores, games = _without_fifth_place(record, week, scores, games)
        if len(scores) >= 2 and games:
            kept[week] = (scores, games)
    return kept


def playoff_weeks(
    record: Any, players: Any | None
) -> dict[int, tuple[list[tuple[str, float]], list[tuple[str, str, float, float]]]]:
    """Each playoff week's scores and games. A two-week total is split into that week's own scores.

    From 2018 the saved lineups give every team that played. Before that, only a
    one-week game has a score for that week, so the week is left out of the recap.
    """
    if players is None or int(record.year) < FIRST_WEEKLY_YEAR:
        return {}
    people = {int(team.team_id): str(team.person) for team in record.teams}
    year = int(record.year)
    regular = regular_weeks_for(year)
    last = rules_for(year).last_nfl_week
    found: dict[int, tuple[list[tuple[str, float]], list[tuple[str, str, float, float]]]] = {}
    for week in range(regular + 1, last + 1):
        sums = _week_sums(players, week)
        games: list[tuple[str, str, float, float]] = []
        played: set[int] = set()
        for game in record.games:
            if str(game.kind) == "regular" or rules_for(year).two_week_rounds:
                continue
            label = str(game.label)
            home_id = int(game.home)
            away_id = int(game.away)
            span = _two_week_span(year, label)
            if span is not None:
                if week not in span or home_id not in sums or away_id not in sums:
                    continue
                home_score = sums[home_id]
                away_score = sums[away_id]
            elif "(2 weeks)" in label:
                continue
            elif _label_week(year, label) != week:
                continue
            else:
                home_score = float(game.home_score)
                away_score = float(game.away_score)
            home = people.get(home_id)
            away = people.get(away_id)
            if home is None or away is None:
                continue
            played.add(home_id)
            played.add(away_id)
            games.append((home, away, home_score, away_score))
        scores = [
            (people[team_id], round(sums[team_id], 2))
            for team_id in sorted(played)
            if team_id in people and team_id in sums and sums[team_id] > 0
        ]
        if len(scores) >= 2 and games and len(scores) == len(played):
            found[week] = (scores, games)
    return found


def _playoff_recaps(
    record: Any,
    players: Any | None,
    people: dict[int, str],
    names: dict[int, tuple[str, str]],
    slot_counts: dict[str, int],
    roster_by_week: dict[int, dict[int, list[_SavedPlayer]]],
    starters_by_week: dict[int, list[tuple[int, int, float]]],
) -> list[Recap]:
    """Weekly recaps for playoff weeks. The season counts leave these weeks out."""
    recaps: list[Recap] = []
    year = int(record.year)
    for week, (sides, raw_games) in sorted(playoff_weeks(record, players).items()):
        margins: list[tuple[str, str, float, float, float]] = []
        for home, away, home_score, away_score in raw_games:
            if home_score >= away_score:
                margins.append((home, away, home_score, away_score, home_score - away_score))
            else:
                margins.append((away, home, away_score, home_score, away_score - home_score))
        top = max(sides, key=lambda item: item[1])
        low = min(sides, key=lambda item: item[1])
        blowout = max(margins, key=lambda item: item[4])
        close = min(margins, key=lambda item: item[4])
        cards = [
            RecapCard("Top score", f"{top[0]} {_one(top[1])}", "Highest of the week"),
            RecapCard("Low score", f"{low[0]} {_one(low[1])}", "Lowest of the week"),
            RecapCard(
                "Blowout",
                f"{blowout[0]} by {_one(blowout[4])}",
                f"{_one(blowout[2])}–{_one(blowout[3])} over {blowout[1]}",
            ),
            RecapCard(
                "Nail-biter",
                f"{close[0]} by {_one(close[4])}",
                f"{_one(close[2])}–{_one(close[3])} over {close[1]}",
            ),
        ]
        playing = {person for person, _score in sides}
        starters = [
            row for row in starters_by_week.get(week, []) if people.get(row[0], "") in playing
        ]
        if starters:
            team_id, player_id, points = max(starters, key=lambda item: item[2])
            name, position = names.get(player_id, ("Player", ""))
            person = people.get(team_id, "")
            cards.append(
                RecapCard(
                    "Player of the week",
                    f"{name} {_one(points)}",
                    f"{position} · {person}".strip(" ·"),
                )
            )
        week_blunders: list[RecapBlunder] = []
        for team_id, roster in roster_by_week.get(week, {}).items():
            person_name = people.get(team_id, "")
            if person_name not in playing:
                continue
            blunder = _saved_blunder(roster, slot_counts)
            if blunder is None or not person_name:
                continue
            left, moves = blunder
            week_blunders.append(RecapBlunder(person_name, left, moves))
        if week_blunders:
            worst = max(week_blunders, key=lambda item: item.left)
            cards.append(_blunder_card(worst.person, worst.left, worst.moves))
        same = blowout[0] == close[0] and blowout[1] == close[1] and blowout[4] == close[4]
        parts = [f"{top[0]} put up the week's best score at {_one(top[1])}."]
        if same:
            parts.append(f"{blowout[0]} beat {blowout[1]} by {_one(blowout[4])}.")
        else:
            parts.append(
                f"{blowout[0]} ran away from {blowout[1]} by {_one(blowout[4])}, while "
                f"{close[0]} edged {close[1]} by {_one(close[4])}."
            )
        parts.append(f"{low[0]} bottomed out at {_one(low[1])}.")
        round_name = playoff_round_name(year, week)
        if round_name:
            parts.insert(0, f"This was the {round_name}.")
        recaps.append(
            Recap(
                week,
                " ".join(parts),
                tuple(cards),
                tuple(sorted(week_blunders, key=lambda item: -item.left)),
                tuple(RecapScore(person, score) for person, score in sides),
                tuple(
                    RecapGame(win, lose, win_score, lose_score)
                    for win, lose, win_score, lose_score, _margin in margins
                ),
            )
        )
    return recaps


# Corner rank on a week card. Since 2011 is every regular-season week. Since 2018
# is the lineup era. All time adds a single-week playoff game. A two-week playoff
# round is never one score. Every score ranks the card against each game, not
# each week's winner. The bench blunder has no rank.
_RANKED = (
    ("Top score", "high", "Highest score each week", "Every team score", True),
    ("Low score", "low", "Lowest score each week", "Every team score", False),
    ("Blowout", "blowout", "Biggest blowout each week", "Every margin", True),
    ("Nail-biter", "closest", "Closest game each week", "Every margin", False),
    ("Player of the week", "player", "Player of the week", "Every starter", True),
)


@dataclass(frozen=True)
class RankSpot:
    kind: str
    all_text: str
    since_text: str
    every_text: str = ""
    every_since_text: str = ""
    playoff_text: str = ""
    playoff_since_text: str = ""
    playoff_every_text: str = ""
    playoff_every_since_text: str = ""
    who: str = ""
    value: float = 0.0
    post_text: str = ""
    post_since_text: str = ""
    post_every_text: str = ""
    post_every_since_text: str = ""


@dataclass(frozen=True)
class RecapRanks:
    spots: dict[str, RankSpot]
    boards: dict[str, Any]

    def spot(self, year: int, week: int, label: str) -> RankSpot | None:
        return self.spots.get(f"{int(year)}-{int(week)}-{label}")


@dataclass(frozen=True)
class _Raw:
    year: int
    week: int
    value: float
    who: str
    key: str = ""
    when: str = ""


def _week_number(label: str) -> int | None:
    parts = label.split()
    if len(parts) >= 2 and parts[0] == "Week" and parts[-1].isdigit():
        return int(parts[-1])
    return None


def _ranked(rows: list[_Raw], higher: bool) -> list[dict[str, Any]]:
    ordered = sorted(
        rows,
        key=lambda row: ((-row.value if higher else row.value), row.year, row.week, row.who),
    )
    ranked: list[dict[str, Any]] = []
    place = 1
    for index, row in enumerate(ordered):
        if index == 0 or row.value != ordered[index - 1].value:
            place = index + 1
        ranked.append(
            {
                "place": place,
                "value": row.value,
                "who": row.who,
                "when": row.when or f"{row.year} week {row.week}",
                "key": row.key or f"{row.year}-{row.week}",
            }
        )
    return ranked


def _team_weeks(record: Any) -> dict[str, dict[tuple[int, int], _Raw]]:
    people = {int(team.team_id): str(team.person) for team in record.teams}
    games: dict[int, list[Any]] = {}
    for game in record.games:
        if game.kind != "regular":
            continue
        number = _week_number(str(game.label))
        if number is not None:
            games.setdefault(number, []).append(game)
    year = int(record.year)
    found: dict[str, dict[tuple[int, int], _Raw]] = {
        "high": {},
        "low": {},
        "blowout": {},
        "closest": {},
    }
    for week in record.weeks:
        number = int(week.week)
        scores = [
            (people[int(team)], float(score))
            for team, score in week.scores
            if int(team) in people
        ]
        if len(scores) < 2 or max(score for _person, score in scores) <= 0:
            continue
        margins: list[tuple[str, float]] = []
        for game in games.get(number, []):
            home = people.get(int(game.home))
            away = people.get(int(game.away))
            if home is None or away is None:
                continue
            home_score = float(game.home_score)
            away_score = float(game.away_score)
            if home_score >= away_score:
                margins.append((home, home_score - away_score))
            else:
                margins.append((away, away_score - home_score))
        if not margins:
            continue
        key = (year, number)
        top = max(scores, key=lambda item: item[1])
        bottom = min(scores, key=lambda item: item[1])
        widest = max(margins, key=lambda item: item[1])
        nearest = min(margins, key=lambda item: item[1])
        found["high"][key] = _Raw(year, number, round(top[1], 2), top[0])
        found["low"][key] = _Raw(year, number, round(bottom[1], 2), bottom[0])
        found["blowout"][key] = _Raw(year, number, round(widest[1], 2), widest[0])
        found["closest"][key] = _Raw(year, number, round(nearest[1], 2), nearest[0])
    return found


def _player_weeks(record: Any, players: Any) -> dict[tuple[int, int], _Raw]:
    if players is None or int(record.year) < FIRST_WEEKLY_YEAR:
        return {}
    names = {
        int(player_id): str(name)
        for player_id, name, _position in getattr(players, "players", ()) or ()
    }
    regular = {int(week.week) for week in record.weeks}
    best: dict[int, tuple[float, str]] = {}
    for week, _team, player_id, slot, points in getattr(players, "weeks", ()) or ():
        name = names.get(int(player_id), "")
        if int(week) not in regular or str(slot) in NON_STARTER_SLOTS or not name:
            continue
        value = float(points)
        current = best.get(int(week))
        if current is None or value > current[0]:
            best[int(week)] = (value, name)
    year = int(record.year)
    return {
        (year, week): _Raw(year, week, round(points, 2), name)
        for week, (points, name) in best.items()
        if points > 0
    }


def _overlay(buckets: dict[str, dict[tuple[int, int], _Raw]], year: int, recap: Recap) -> None:
    cards = {card.label: card for card in recap.cards}
    key = (year, int(recap.week))
    for label, kind, _title, _every_title, _higher in _RANKED:
        card = cards.get(label)
        if card is None:
            continue
        named = _named(card.big, _BY_RE if kind in ("blowout", "closest") else _SCORE_RE)
        if named is not None:
            buckets[kind][key] = _Raw(year, int(recap.week), named[1], named[0])


def _two_week_playoff(year: int, game: Any) -> bool:
    """A playoff round scored as two weeks added together. It is not one score."""
    if str(getattr(game, "kind", "")) == "regular":
        return False
    if "(2 weeks)" in str(getattr(game, "label", "")):
        return True
    return rules_for(int(year)).two_week_rounds


def _starter_sums(players: Any, regular: set[int]) -> dict[int, dict[int, float]]:
    """Playoff-week starter totals, so a one-week playoff game can find its week."""
    if players is None:
        return {}
    sums: dict[int, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    for week, team_id, _player_id, slot, points in getattr(players, "weeks", ()) or ():
        if int(week) in regular or str(slot) in NON_STARTER_SLOTS:
            continue
        sums[int(week)][int(team_id)] += float(points)
    return {week: dict(teams) for week, teams in sums.items()}


def _playoff_key(year: int, game: Any, sums: dict[int, dict[int, float]]) -> tuple[str, int, str]:
    """(list key, week number or 0, when text). Week 0 keeps the round label."""
    home = int(game.home)
    away = int(game.away)
    best: tuple[float, int] | None = None
    for week, teams in sums.items():
        if home not in teams or away not in teams:
            continue
        err = abs(teams[home] - float(game.home_score)) + abs(teams[away] - float(game.away_score))
        if best is None or err < best[0]:
            best = (err, int(week))
    if best is not None and best[0] <= 0.2:
        return f"{year}-{best[1]}", best[1], ""
    label = str(game.label)
    return f"{year}-{label}", 0, f"{year} {label}"


def _score_rows(
    pairs: list[tuple[str, float]], year: int, week: int, key: str, when: str
) -> list[_Raw]:
    return [_Raw(year, week, round(score, 2), who, key, when) for who, score in pairs]


def _regular_row(row: _Raw) -> bool:
    """Regular season. A playoff row keeps its own list key, so it stays out of that count."""
    return not row.key


def _fill_regular_every(record: Any, players: Any, every: dict[str, list[_Raw]]) -> None:
    """Every regular-season team score, margin, and starter. Same weeks as the corner."""
    people = {int(team.team_id): str(team.person) for team in record.teams}
    games: dict[int, list[Any]] = {}
    for game in record.games:
        if game.kind != "regular":
            continue
        number = _week_number(str(game.label))
        if number is not None:
            games.setdefault(number, []).append(game)
    year = int(record.year)
    for week in record.weeks:
        number = int(week.week)
        scores = [
            (people[int(team)], float(score))
            for team, score in week.scores
            if int(team) in people
        ]
        if len(scores) < 2 or max(score for _person, score in scores) <= 0:
            continue
        margins: list[tuple[str, float]] = []
        for game in games.get(number, []):
            home = people.get(int(game.home))
            away = people.get(int(game.away))
            if home is None or away is None:
                continue
            home_score = float(game.home_score)
            away_score = float(game.away_score)
            if home_score >= away_score:
                margins.append((home, home_score - away_score))
            else:
                margins.append((away, away_score - home_score))
        if not margins:
            continue
        score_rows = _score_rows(scores, year, number, "", "")
        margin_rows = _score_rows(margins, year, number, "", "")
        every["high"].extend(score_rows)
        every["low"].extend(score_rows)
        every["blowout"].extend(margin_rows)
        every["closest"].extend(margin_rows)
    if players is None or year < FIRST_WEEKLY_YEAR:
        return
    names = {
        int(player_id): str(name)
        for player_id, name, _position in getattr(players, "players", ()) or ()
    }
    regular = {int(week.week) for week in record.weeks}
    for row_week, _team, player_id, slot, points in getattr(players, "weeks", ()) or ():
        name = names.get(int(player_id), "")
        if int(row_week) not in regular or str(slot) in NON_STARTER_SLOTS or not name:
            continue
        if float(points) <= 0:
            continue
        every["player"].append(_Raw(year, int(row_week), round(float(points), 2), name))


def _fill_playoffs(
    record: Any,
    players: Any,
    weeks: dict[str, dict[tuple[int, int] | str, _Raw]],
    every: dict[str, list[_Raw]],
) -> None:
    """Single-week playoff games. Two-week rounds stay out."""
    people = {int(team.team_id): str(team.person) for team in record.teams}
    year = int(record.year)
    regular = {int(week.week) for week in record.weeks}
    sums = _starter_sums(players, regular)
    names = {
        int(player_id): str(name)
        for player_id, name, _position in getattr(players, "players", ()) or ()
    }
    groups: dict[str, list[Any]] = defaultdict(list)
    keys: dict[str, tuple[int, str]] = {}
    for game in record.games:
        if str(game.kind) == "regular" or _two_week_playoff(year, game):
            continue
        if fifth_place_week(str(game.label)):
            continue
        key, week, when = _playoff_key(year, game, sums)
        groups[key].append(game)
        keys[key] = (week, when)
    for key, games in groups.items():
        week, when = keys[key]
        scores: list[tuple[str, float]] = []
        margins: list[tuple[str, float]] = []
        played: set[int] = set()
        for game in games:
            home = people.get(int(game.home))
            away = people.get(int(game.away))
            if home is None or away is None:
                continue
            played.add(int(game.home))
            played.add(int(game.away))
            home_score = float(game.home_score)
            away_score = float(game.away_score)
            scores.append((home, home_score))
            scores.append((away, away_score))
            if home_score >= away_score:
                margins.append((home, home_score - away_score))
            else:
                margins.append((away, away_score - home_score))
        if len(scores) < 2 or not margins:
            continue
        score_rows = _score_rows(scores, year, week, key, when)
        margin_rows = _score_rows(margins, year, week, key, when)
        every["high"].extend(score_rows)
        every["low"].extend(score_rows)
        every["blowout"].extend(margin_rows)
        every["closest"].extend(margin_rows)
        top = max(score_rows, key=lambda row: row.value)
        bottom = min(score_rows, key=lambda row: row.value)
        widest = max(margin_rows, key=lambda row: row.value)
        nearest = min(margin_rows, key=lambda row: row.value)
        mark: tuple[int, int] | str = (year, week) if week else key
        weeks["high"][mark] = top
        weeks["low"][mark] = bottom
        weeks["blowout"][mark] = widest
        weeks["closest"][mark] = nearest
        if not week or players is None:
            continue
        starters: list[_Raw] = []
        for row_week, team_id, player_id, slot, points in getattr(players, "weeks", ()) or ():
            if int(row_week) != week or int(team_id) not in played:
                continue
            if str(slot) in NON_STARTER_SLOTS:
                continue
            name = names.get(int(player_id), "")
            if not name or float(points) <= 0:
                continue
            starters.append(_Raw(year, week, round(float(points), 2), name, key, when))
        if not starters:
            continue
        every["player"].extend(starters)
        weeks["player"][mark] = max(starters, key=lambda row: row.value)


def _replace_every(rows: list[_Raw], year: int, week: int, fresh: list[_Raw]) -> list[_Raw]:
    return [row for row in rows if not (row.year == year and row.week == week and not row.key)] + fresh


def _sync_every(rows: list[_Raw], year: int, week: int, who: str, value: float) -> list[_Raw]:
    """The card's number is the one that ranks, including a week saved as a card only."""
    updated: list[_Raw] = []
    found = False
    for row in rows:
        same = row.year == year and row.week == week and row.who == who and not row.when
        if same and not found:
            updated.append(_Raw(year, week, value, who))
            found = True
        elif not same:
            updated.append(row)
    if not found:
        updated.append(_Raw(year, week, value, who))
    return updated


def _apply_saved_scores(
    weeks: dict[str, dict[Any, _Raw]],
    every: dict[str, list[_Raw]],
    year: int,
    recap: Recap,
    record: Any | None = None,
) -> None:
    """A saved week with rows replaces that week. The card still wins the headline."""
    number = int(recap.week)
    if number > regular_weeks_for(year):
        _apply_saved_playoff(weeks, every, year, recap, record)
        return
    if recap.scores:
        pairs = [(item.person, float(item.score)) for item in recap.scores]
        if len(pairs) >= 2:
            rows = _score_rows(pairs, year, number, "", "")
            every["high"] = _replace_every(every["high"], year, number, rows)
            every["low"] = _replace_every(every["low"], year, number, rows)
            weeks["high"][(year, number)] = max(rows, key=lambda row: row.value)
            weeks["low"][(year, number)] = min(rows, key=lambda row: row.value)
    if recap.games:
        margins = [
            (game.win, float(game.win_score) - float(game.lose_score)) for game in recap.games
        ]
        if margins:
            rows = _score_rows(margins, year, number, "", "")
            every["blowout"] = _replace_every(every["blowout"], year, number, rows)
            every["closest"] = _replace_every(every["closest"], year, number, rows)
            weeks["blowout"][(year, number)] = max(rows, key=lambda row: row.value)
            weeks["closest"][(year, number)] = min(rows, key=lambda row: row.value)
    _overlay(weeks, year, recap)
    for _label, kind, _title, _every_title, _higher in _RANKED:
        row = weeks[kind].get((year, number))
        if row is not None and not row.key:
            every[kind] = _sync_every(every[kind], year, number, row.who, row.value)


def _drop_playoff_week(rows: list[_Raw], year: int, week: int) -> list[_Raw]:
    return [row for row in rows if not (row.year == year and row.week == week and row.key)]


def _apply_saved_playoff(
    weeks: dict[str, dict[Any, _Raw]],
    every: dict[str, list[_Raw]],
    year: int,
    recap: Recap,
    record: Any | None = None,
) -> None:
    """A saved playoff week ranks with the postseason, not the regular season."""
    number = int(recap.week)
    key = f"{year}-{number}"
    sitting = _fifth_place_people(record, number) if record is not None else set()
    if recap.scores:
        pairs = [
            (item.person, float(item.score))
            for item in recap.scores
            if item.person not in sitting
        ]
        if len(pairs) >= 2:
            rows = _score_rows(pairs, year, number, key, "")
            every["high"] = _drop_playoff_week(every["high"], year, number) + rows
            every["low"] = _drop_playoff_week(every["low"], year, number) + rows
            weeks["high"][(year, number)] = max(rows, key=lambda row: row.value)
            weeks["low"][(year, number)] = min(rows, key=lambda row: row.value)
    if recap.games:
        margins = [
            (game.win, float(game.win_score) - float(game.lose_score))
            for game in recap.games
            if game.win not in sitting and game.lose not in sitting
        ]
        if margins:
            rows = _score_rows(margins, year, number, key, "")
            every["blowout"] = _drop_playoff_week(every["blowout"], year, number) + rows
            every["closest"] = _drop_playoff_week(every["closest"], year, number) + rows
            weeks["blowout"][(year, number)] = max(rows, key=lambda row: row.value)
            weeks["closest"][(year, number)] = min(rows, key=lambda row: row.value)
    cards = {card.label: card for card in recap.cards}
    for label, kind, _title, _every_title, _higher in _RANKED:
        if kind == "player":
            card = cards.get(label)
            if card is None:
                continue
            named = _named(card.big, _SCORE_RE)
            if named is not None:
                weeks[kind][(year, number)] = _Raw(year, number, named[1], named[0], key, "")
            continue
        card = cards.get(label)
        if card is None or kind not in weeks or (year, number) not in weeks[kind]:
            continue
        named = _named(card.big, _BY_RE if kind in ("blowout", "closest") else _SCORE_RE)
        if named is None:
            continue
        who = named[0]
        if kind in ("blowout", "closest"):
            parts = who.split(" over ")
            if any(part in sitting for part in parts):
                continue
        elif who in sitting:
            continue
        weeks[kind][(year, number)] = _Raw(year, number, named[1], named[0], key, "")


def _board(rows: list[_Raw], higher: bool) -> dict[str, list[dict[str, Any]]]:
    """One ranked list, plus the 2018 cut. The cut is the same list when every row is that new."""
    ranked = _ranked(rows, higher)
    later = [row for row in rows if row.year >= FIRST_WEEKLY_YEAR]
    since = ranked if len(later) == len(rows) else _ranked(later, higher)
    return {"all": ranked, "since": since}


def _places(rows: list[dict[str, Any]]) -> dict[tuple[str, str, float], int]:
    """First place for each row. A scan per card was the slow part of a full rebuild."""
    found: dict[tuple[str, str, float], int] = {}
    for item in rows:
        key = (str(item["key"]), str(item["who"]), float(item["value"]))
        if key not in found:
            found[key] = int(item["place"])
    return found


def _place_text(
    found: dict[tuple[str, str, float], int], total: int, key: str, who: str, value: float
) -> str:
    place = found.get((key, who, float(value)))
    if place is None:
        return ""
    return f"{place}/{total}"


def build_ranks(
    records: dict[int, Any],
    players: dict[int, Any],
    extras: dict[tuple[int, int], Recap],
) -> RecapRanks | None:
    """Where each week card sits. A saved recap replaces that week, so the corner matches the card."""
    weeks: dict[str, dict[Any, _Raw]] = {
        "high": {},
        "low": {},
        "blowout": {},
        "closest": {},
        "player": {},
    }
    every: dict[str, list[_Raw]] = {kind: [] for kind in weeks}
    for year in sorted(records):
        record = records[year]
        for kind, found in _team_weeks(record).items():
            weeks[kind].update(found)
        weeks["player"].update(_player_weeks(record, players.get(int(year))))
        _fill_regular_every(record, players.get(int(year)), every)
        _fill_playoffs(record, players.get(int(year)), weeks, every)
    for (year, _week), recap in sorted(extras.items()):
        if recap is not None:
            _apply_saved_scores(weeks, every, int(year), recap, records.get(int(year)))
    if not any(weeks.values()):
        return None
    spots: dict[str, RankSpot] = {}
    boards: dict[str, Any] = {}
    for label, kind, title, every_title, higher in _RANKED:
        raw = list(weeks[kind].values())
        if not raw:
            continue
        week_board = _board(raw, higher)
        every_board = _board(every[kind], higher)
        regular_week = [row for row in raw if _regular_row(row)]
        regular_every = [row for row in every[kind] if _regular_row(row)]
        regular_week_board = _board(regular_week, higher)
        regular_every_board = _board(regular_every, higher)
        post_week = [row for row in raw if not _regular_row(row)]
        post_every = [row for row in every[kind] if not _regular_row(row)]
        post_week_board = _board(post_week, higher)
        post_every_board = _board(post_every, higher)
        boards[kind] = {
            "title": title,
            "everyTitle": every_title,
            "regular": {"week": regular_week_board, "every": regular_every_board},
            "postseason": {"week": post_week_board, "every": post_every_board},
            "playoffs": {"week": week_board, "every": every_board},
        }
        indexed = {
            "regular-week-all": _places(regular_week_board["all"]),
            "regular-week-since": _places(regular_week_board["since"]),
            "regular-every-all": _places(regular_every_board["all"]),
            "regular-every-since": _places(regular_every_board["since"]),
            "postseason-week-all": _places(post_week_board["all"]),
            "postseason-week-since": _places(post_week_board["since"]),
            "postseason-every-all": _places(post_every_board["all"]),
            "postseason-every-since": _places(post_every_board["since"]),
            "playoffs-week-all": _places(week_board["all"]),
            "playoffs-week-since": _places(week_board["since"]),
            "playoffs-every-all": _places(every_board["all"]),
            "playoffs-every-since": _places(every_board["since"]),
        }
        totals = {name: len(rows) for name, rows in (
            ("regular-week-all", regular_week_board["all"]),
            ("regular-week-since", regular_week_board["since"]),
            ("regular-every-all", regular_every_board["all"]),
            ("regular-every-since", regular_every_board["since"]),
            ("postseason-week-all", post_week_board["all"]),
            ("postseason-week-since", post_week_board["since"]),
            ("postseason-every-all", post_every_board["all"]),
            ("postseason-every-since", post_every_board["since"]),
            ("playoffs-week-all", week_board["all"]),
            ("playoffs-week-since", week_board["since"]),
            ("playoffs-every-all", every_board["all"]),
            ("playoffs-every-since", every_board["since"]),
        )}
        def text(
            name: str,
            card_key: str,
            who: str,
            value: float,
            found: dict[str, dict[tuple[str, str, float], int]] = indexed,
            counts: dict[str, int] = totals,
        ) -> str:
            return _place_text(found[name], counts[name], card_key, who, value)

        for item in regular_week_board["all"]:
            card_key = str(item["key"])
            who = str(item["who"])
            value = float(item["value"])
            spots[f"{card_key}-{label}"] = RankSpot(
                kind,
                text("regular-week-all", card_key, who, value),
                text("regular-week-since", card_key, who, value),
                text("regular-every-all", card_key, who, value),
                text("regular-every-since", card_key, who, value),
                text("playoffs-week-all", card_key, who, value),
                text("playoffs-week-since", card_key, who, value),
                text("playoffs-every-all", card_key, who, value),
                text("playoffs-every-since", card_key, who, value),
                who,
                value,
            )
        for item in post_week_board["all"]:
            card_key = str(item["key"])
            if not card_key[:4].isdigit() or "-" not in card_key:
                continue
            who = str(item["who"])
            value = float(item["value"])
            spots[f"{card_key}-{label}"] = RankSpot(
                kind,
                "",
                "",
                "",
                "",
                text("playoffs-week-all", card_key, who, value),
                text("playoffs-week-since", card_key, who, value),
                text("playoffs-every-all", card_key, who, value),
                text("playoffs-every-since", card_key, who, value),
                who,
                value,
                text("postseason-week-all", card_key, who, value),
                text("postseason-week-since", card_key, who, value),
                text("postseason-every-all", card_key, who, value),
                text("postseason-every-since", card_key, who, value),
            )
    return RecapRanks(spots, boards) if spots else None


def rank_list(
    ranks: RecapRanks, kind: str, scope: str, grain: str, since: bool
) -> dict[str, Any] | None:
    """One list for a corner tap. The page keeps the place; this is the rows behind it."""
    board = ranks.boards.get(kind)
    if scope not in ("regular", "playoffs", "postseason") or grain not in ("week", "every"):
        return None
    if not isinstance(board, dict):
        return None
    node = board.get(scope)
    if not isinstance(node, dict):
        return None
    grain_node = node.get(grain)
    if not isinstance(grain_node, dict):
        return None
    rows = grain_node.get("since" if since else "all")
    if not isinstance(rows, list):
        return None
    title = board["everyTitle"] if grain == "every" else board["title"]
    return {"title": title, "rows": rows}


def recap_table(recap: Recap) -> dict[str, Any]:
    """One week's scores and games. Empty when the week was saved as cards only."""
    if not recap.scores and not recap.games:
        return {"ready": False, "week": recap.week}
    return {
        "ready": True,
        "week": recap.week,
        "scores": [{"who": row.person, "score": row.score} for row in recap.scores],
        "games": [
            _game_row(game.win, game.lose, game.win_score, game.lose_score) for game in recap.games
        ],
    }


def week_table_from_record(record: Any, week: int, players: Any | None = None) -> dict[str, Any]:
    """One past week's scores and games from the saved history. No ESPN call."""
    people = {int(team.team_id): str(team.person) for team in record.teams}
    found = next((item for item in record.weeks if int(item.week) == week), None)
    if found is None:
        playoff = playoff_weeks(record, players).get(week)
        if playoff is None:
            return {"ready": False, "week": week}
        sides, raw_games = playoff
        week_games: list[dict[str, Any]] = []
        for home, away, home_score, away_score in raw_games:
            if home_score >= away_score:
                week_games.append(_game_row(home, away, home_score, away_score))
            else:
                week_games.append(_game_row(away, home, away_score, home_score))
        return {
            "ready": True,
            "week": week,
            "scores": [{"who": person, "score": score} for person, score in sides],
            "games": week_games,
        }
    scores = [
        {"who": people[int(team)], "score": float(score)}
        for team, score in found.scores
        if int(team) in people
    ]
    games: list[dict[str, Any]] = []
    for game in record.games:
        if game.kind != "regular" or str(game.label) != f"Week {week}":
            continue
        home_name = people.get(int(game.home))
        away_name = people.get(int(game.away))
        if home_name is None or away_name is None:
            continue
        home = home_name
        away = away_name
        home_score = float(game.home_score)
        away_score = float(game.away_score)
        if home_score >= away_score:
            games.append(_game_row(home, away, home_score, away_score))
        else:
            games.append(_game_row(away, home, away_score, home_score))
    if len(scores) < 2 or not games:
        return {"ready": False, "week": week}
    return {"ready": True, "week": week, "scores": scores, "games": games}


def _game_row(win: str, lose: str, win_score: float, lose_score: float) -> dict[str, Any]:
    return {
        "win": win,
        "lose": lose,
        "margin": round(win_score - lose_score, 2),
        "line": f"{_one(win_score)}–{_one(lose_score)} over {lose}",
    }
