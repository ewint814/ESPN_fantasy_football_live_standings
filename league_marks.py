"""What this season did to the league's records.

Regular-season games. A playoff game is its own line. The headline follows the
all-time mark when this season passed or tied it, and the era mark otherwise.
Era names stay in words: since the league went to 12 teams, since the top-half
game, since the playoffs became six teams. The old mark keeps its year.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from league_recap import playoff_results
from league_rules import rules_for
from league_stats import GameRecord, SeasonRecord, TeamRecord, WeekScores
from league_streaks import Streak, _game_steps, _runs, _season_steps, _top_half, _week_steps

TWELVE = "the league went to 12 teams"
TOP_HALF = "the top-half game"
SIX = "the playoffs became six teams"
CLOSE_POINTS = 5.0


@dataclass(frozen=True)
class Mark:
    group: str  # broken, tied, close, open
    name: str
    status: str
    line: str
    since: str
    back: str
    person: str = ""
    week: int = 0

    def face(self, view: str, heading: str = "") -> tuple[str, str]:
        """The number, and the rest of the line for Person or Week."""
        value, rest = _split_line(self.line)
        if view == "person":
            rest = _without_person(rest, heading)
        elif view == "week" and self.week:
            rest = _without_week(rest, self.week)
        else:
            rest = _tidy(rest)
        return value, rest

    @property
    def detail(self) -> tuple[tuple[str, str], ...]:
        """The tap-open lines: (milestone, old mark · who · when · result)."""
        return _detail(self)


_ERA_LABELS = ((TWELVE, "12 teams"), (TOP_HALF, "Top-half game"), (SIX, "6-team playoffs"))
_SINCE_RE = re.compile(r"^Since (.+?), the \w+ was (.+)\.$")
_BACK_WAS_RE = re.compile(r"^Back to 2011, the \w+(?: back to 2011)? was (.+?)\.( This passed that too\.)?$")
_BACK_TIES_RE = re.compile(r"^Back to 2011, this ties (.+)\.$")
_SHORT_RE = re.compile(r"(\d[\d,]*\.\d short|One win short|One short)")
_SPAN_RE = re.compile(r"\b(\d{4}) Wk (\d+) – \1 Wk (\d+)\b")
_OLD_TWIN = "no older twin"


def _compact(text: str) -> str:
    """``106.6, Elisha over Henry, 2023 week 13`` -> ``106.6 · Elisha over Henry · 2023 Wk 13``."""
    text = _SPAN_RE.sub(r"\1 Wk \2–\3", text)
    text = re.sub(r"\b(\d{4}) – (\d{4})\b", r"\1–\2", text)
    text = re.sub(r"\bweek (\d+)\b", r"Wk \1", text)
    parts = [part.strip() for part in text.split(", ") if part.strip()]
    if parts:
        parts[0] = _grouped(parts[0])
    return " · ".join(parts)


def _grouped(number: str) -> str:
    if re.fullmatch(r"\d{4,}\.\d+", number):
        return f"{float(number):,.1f}"
    return number


def _lead(text: str) -> float | None:
    match = re.match(r"[\d,]+(?:\.\d+)?", text)
    return float(match.group(0).replace(",", "")) if match else None


def _detail(mark: Mark) -> tuple[tuple[str, str], ...]:
    era_label, era_text = "", ""
    found = _SINCE_RE.match(mark.since.strip())
    if found:
        phrase, era_text = found.group(1), _compact(found.group(2))
        era_label = next((label for words, label in _ERA_LABELS if words == phrase), phrase)
    back = mark.back.strip()
    back_text, back_result = "", ""
    if (was := _BACK_WAS_RE.match(back)) is not None:
        back_text = _compact(was.group(1))
        back_result = "Passed" if was.group(2) else ""
    elif (ties := _BACK_TIES_RE.match(back)) is not None:
        back_text, back_result = _compact(ties.group(1)), "Tied"
    elif back == "This passed the best back to 2011.":
        back_result = "Passed"
    elif back == "That is also the best back to 2011.":
        back_text = "this is the best"
    era_result = ""
    if mark.group == "broken":
        era_result = "Passed"
    elif mark.group == "tied":
        same_value = back_result != "Tied" or _lead(era_text) == _lead(back_text)
        era_result = "Tied" if same_value else "Passed"
    elif mark.group == "close" and (short := _SHORT_RE.search(mark.line)) is not None:
        era_result = short.group(1)
    lines: list[tuple[str, str]] = []
    if era_text:
        lines.append((era_label, " · ".join(part for part in (era_text, era_result) if part)))
    if back_text and back_text == era_text:
        lines.append(("Since 2011", "same"))
    elif back_text or back_result:
        lines.append(("Since 2011", " · ".join(part for part in (back_text, back_result) if part)))
    elif _OLD_TWIN in back:
        lines.append(("Before 2023", "one game a week, no match"))
    return tuple(lines)


_LINE_VALUE = re.compile(r"^(\d+(?:,\d{3})*(?:\.\d+)?(?:-\d+)?)(?:,\s*(.*))?$")


def _split_line(line: str) -> tuple[str, str]:
    match = _LINE_VALUE.match(line.strip())
    if match is None:
        return "", line.strip()
    return match.group(1), (match.group(2) or "").strip()


def _tidy(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip(" ,")
    if text.startswith("."):
        text = text[1:].strip()
    if text.endswith("."):
        text = text[:-1].rstrip()
    return text


def _without_person(rest: str, person: str) -> str:
    if not person:
        return _tidy(rest)
    if rest.startswith(f"{person} over "):
        rest = rest[len(person) + 1 :]
    elif rest.startswith(f"{person} and "):
        rest = rest[len(person) + 5 :]
    elif f" and {person}" in rest:
        rest = rest.replace(f" and {person}", "", 1)
    elif rest.startswith(f"{person}, "):
        rest = rest[len(person) + 2 :]
    elif rest.startswith(f"{person}."):
        rest = rest[len(person) + 1 :]
    elif rest == person:
        rest = ""
    return _tidy(rest)


def _without_week(rest: str, week: int) -> str:
    """Drop a score line's ``week 5``. A streak span keeps its ``Wk 5``."""
    return _tidy(re.sub(rf",?\s*\bweek {week}\b", "", rest, count=1))


@dataclass(frozen=True)
class RecordGroup:
    label: str
    marks: tuple[Mark, ...]


@dataclass(frozen=True)
class WeekNote:
    week: int
    status: str
    line: str


_RECORD_GROUPS = frozenset({"broken", "tied"})
_CLOSE_GROUPS = frozenset({"close", "open"})


def _bands(marks: tuple[Mark, ...]) -> tuple[tuple[str, tuple[Mark, ...]], ...]:
    """Records first, then the ones that came close. A tie is the record. A chase still open sits with Close."""
    records = tuple(mark for mark in marks if mark.group in _RECORD_GROUPS)
    close = tuple(mark for mark in marks if mark.group in _CLOSE_GROUPS)
    bands: list[tuple[str, tuple[Mark, ...]]] = []
    if records:
        bands.append(("Records", records))
    if close:
        bands.append(("Close", close))
    return tuple(bands)


@dataclass(frozen=True)
class Marks:
    marks: tuple[Mark, ...]
    weeks: tuple[WeekNote, ...]

    @property
    def by_person(self) -> tuple[RecordGroup, ...]:
        return people_groups(self.marks)

    @property
    def by_week(self) -> tuple[RecordGroup, ...]:
        return week_groups(self.marks)

    def person_bands(self) -> tuple[tuple[str, tuple[RecordGroup, ...]], ...]:
        return tuple((title, people_groups(found)) for title, found in _bands(self.marks))

    def week_bands(self) -> tuple[tuple[str, tuple[RecordGroup, ...]], ...]:
        return tuple((title, week_groups(found)) for title, found in _bands(self.marks))


@dataclass(frozen=True)
class _Hit:
    value: float
    who: str
    year: int
    week: int


def season_marks(
    records: dict[int, SeasonRecord],
    year: int,
    regular_weeks: int,
    players: dict[int, Any] | None = None,
) -> Marks:
    """Records this season broke, tied, came close to, or can still catch."""
    current = records.get(year)
    if current is None:
        return Marks((), ())
    rules = rules_for(year)
    played = max((week.week for week in current.weeks), default=0)
    weeks_left = max(0, regular_weeks - played)
    games_left = weeks_left * (2 if rules.top_half_game else 1)
    finished = weeks_left == 0 and played > 0
    # A run still going at the last week stays live. It carries into the next season.
    live = frozenset(team.person for team in current.teams)
    ordered = [records[item] for item in sorted(records)]
    marks: list[Mark] = []
    notes: list[WeekNote] = []

    marks += _margin_mark(ordered, year)
    marks += _score_mark(ordered, year, high=True)
    marks += _score_mark(ordered, year, high=False)
    marks += _high_count_mark(ordered, year, weeks_left)
    marks += _week_streak(
        ordered, year, live, weeks_left,
        "High score weeks in a row",
        lambda score, ordered_scores: bool(ordered_scores) and score >= ordered_scores[0],
        TWELVE,
    )
    marks += _week_streak(
        ordered, year, live, weeks_left,
        "Weeks without the low score",
        lambda score, ordered_scores: bool(ordered_scores) and score > ordered_scores[-1],
        TWELVE,
    )
    if rules.top_half_game:
        marks += _week_streak(
            ordered, year, live, weeks_left,
            "Top-half weeks in a row",
            _top_half,
            TOP_HALF,
        )
        marks += _loss_streak(ordered, year, live, weeks_left)
        marks += _record_mark(ordered, year, games_left, finished)
    marks += _winning_seasons(ordered, year, games_left, finished)
    marks += _playoff_trips(ordered, year, finished)
    marks += _playoff_misses(ordered, year, finished)
    marks += _points_mark(ordered, year, played, weeks_left)
    notes += _week_notes(ordered, year, live)
    notes += _playoff_week_notes(ordered, year, players or {})
    order = {"broken": 0, "tied": 1, "close": 2, "open": 3}
    marks.sort(key=lambda mark: order[mark.group])
    notes.sort(key=lambda note: note.week)
    return Marks(tuple(marks), tuple(notes))


def _owner(who: str) -> str:
    """The person a result belongs to. A win's line names both sides."""
    return who.split(" over ", 1)[0].strip()


def _as_mark(
    group: str,
    name: str,
    status: str,
    line: str,
    since: str,
    back: str,
    person: str = "",
    week: int = 0,
) -> Mark:
    return Mark(group, name, status, line, since, back, _owner(person), week)


def _end_week(end: str, year: int) -> int:
    """The week a run ended, when that end is a regular-season week this year."""
    prefix = f"{year} Wk "
    if not end.startswith(prefix):
        return 0
    piece = end[len(prefix):].split(" ", 1)[0]
    return int(piece) if piece.isdigit() else 0


def _people_of(mark: Mark) -> tuple[str, ...]:
    if not mark.person:
        return ("Season",)
    names = tuple(part.strip() for part in mark.person.split(" and ") if part.strip())
    return names or ("Season",)


def people_groups(marks: tuple[Mark, ...]) -> tuple[RecordGroup, ...]:
    """One block per person, in the order the records are already sorted."""
    order: list[str] = []
    buckets: dict[str, list[Mark]] = {}
    for mark in marks:
        for person in _people_of(mark):
            if person not in buckets:
                order.append(person)
                buckets[person] = []
            buckets[person].append(mark)
    return tuple(RecordGroup(person, tuple(buckets[person])) for person in order)


def week_groups(marks: tuple[Mark, ...]) -> tuple[RecordGroup, ...]:
    """One block per week. A season-long record is last, under Season."""
    buckets: dict[int, list[Mark]] = {}
    for mark in marks:
        buckets.setdefault(mark.week, []).append(mark)
    ordered = sorted(buckets, key=lambda week: (week == 0, week))
    return tuple(
        RecordGroup("Season" if week == 0 else f"Week {week}", tuple(buckets[week]))
        for week in ordered
    )


def _era(record: SeasonRecord, name: str) -> bool:
    rules = rules_for(record.year)
    if name == "twelve":
        return rules.teams >= 12
    if name == "top":
        return rules.top_half_game
    if name == "six":
        return rules.playoff_teams >= 6
    return True


def _people(record: SeasonRecord) -> dict[int, str]:
    return {team.team_id: team.person for team in record.teams}


def _week_number(game: GameRecord) -> int:
    parts = game.label.split()
    return int(parts[-1]) if parts and parts[-1].isdigit() else 0


def _num(value: float) -> str:
    return f"{value:.1f}"


def _ordinal(rank: int) -> str:
    teen = rank % 100
    if teen in (11, 12, 13):
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(rank % 10, "th")
    return f"{rank}{suffix}"


def _margins(record: SeasonRecord) -> list[_Hit]:
    people = _people(record)
    found: list[_Hit] = []
    for game in record.games:
        if game.kind != "regular":
            continue
        margin = round(abs(game.home_score - game.away_score), 2)
        if margin == 0:
            continue
        home_won = game.home_score > game.away_score
        winner = game.home if home_won else game.away
        loser = game.away if home_won else game.home
        who = f"{people.get(winner, '?')} over {people.get(loser, '?')}"
        found.append(_Hit(margin, who, record.year, _week_number(game)))
    return found


def _scores(record: SeasonRecord) -> list[_Hit]:
    people = _people(record)
    found: list[_Hit] = []
    for week in record.weeks:
        for team_id, score in week.scores:
            person = people.get(team_id)
            if person:
                found.append(_Hit(round(score, 2), person, record.year, week.week))
    return found


def _best(hits: list[_Hit], high: bool) -> _Hit | None:
    if not hits:
        return None
    return max(hits, key=lambda hit: hit.value if high else -hit.value)


def _pool(records: list[SeasonRecord], year: int, era: str, before: bool) -> list[SeasonRecord]:
    return [
        record
        for record in records
        if _era(record, era) and (record.year < year if before else record.year <= year)
    ]


def _phrase(hit: _Hit, margin: bool) -> str:
    when = f"{hit.year} week {hit.week}" if hit.week else str(hit.year)
    return f"{_num(hit.value)}, {hit.who}, {when}" if margin or hit.week else f"{_num(hit.value)}, {hit.who}, {hit.year}"


def _back_line(current: _Hit, all_time: _Hit | None, high: bool, margin: bool) -> str:
    if all_time is None:
        return ""
    same = abs(current.value - all_time.value) < 0.01 and current.who == all_time.who and current.year == all_time.year
    if same:
        return "That is also the best back to 2011."
    beaten = current.value > all_time.value if high else current.value < all_time.value
    tied = abs(current.value - all_time.value) < 0.01
    best = f"the best back to 2011 was {_phrase(all_time, margin)}"
    if beaten:
        return f"Back to 2011, {best}. This passed that too."
    if tied:
        return f"Back to 2011, this ties {_phrase(all_time, margin)}."
    return f"Back to 2011, {best}."


def _score_status(
    current: _Hit,
    era_best: _Hit | None,
    all_time: _Hit | None,
    high: bool,
    rank: int,
) -> tuple[str, str] | None:
    """(group, status) against the era record, then the all-time record."""
    if era_best is None and all_time is None:
        return None
    def beats(other: _Hit | None) -> bool:
        if other is None:
            return False
        return current.value > other.value if high else current.value < other.value

    def ties(other: _Hit | None) -> bool:
        return other is not None and abs(current.value - other.value) < 0.01

    if beats(all_time) or (all_time is None and beats(era_best)):
        return "broken", "Record broken"
    if ties(all_time):
        return "tied", "Tied the record"
    if beats(era_best):
        return "broken", "Record broken"
    if ties(era_best):
        return "tied", "Tied the record"
    if era_best is None:
        return None
    gap = (era_best.value - current.value) if high else (current.value - era_best.value)
    if gap <= CLOSE_POINTS or rank <= 3:
        return "close", "Close"
    return None


def _rank(value: float, hits: list[_Hit], high: bool) -> int:
    better = [
        hit for hit in hits if (hit.value > value if high else hit.value < value)
    ]
    return len({hit.value for hit in better}) + 1


def _margin_mark(records: list[SeasonRecord], year: int) -> list[Mark]:
    current = records[-1] if records and records[-1].year == year else None
    # records is sorted, but current may not be last if the dict order differs. Find it.
    current = next((record for record in records if record.year == year), None)
    if current is None:
        return []
    best = _best(_margins(current), high=True)
    if best is None:
        return []
    era_hits = [hit for record in _pool(records, year, "twelve", True) for hit in _margins(record)]
    all_hits = [hit for record in _pool(records, year, "all", True) for hit in _margins(record)]
    era_best = _best(era_hits, high=True)
    all_best = _best(all_hits, high=True)
    ranked = [hit for record in _pool(records, year, "twelve", False) for hit in _margins(record)]
    judged = _score_status(best, era_best, all_best, True, _rank(best.value, ranked, True))
    if judged is None or era_best is None and all_best is None:
        return []
    group, status = judged
    gap = (era_best.value - best.value) if era_best else 0
    line = f"{_num(best.value)}, {best.who}, week {best.week}."
    if group == "close" and era_best is not None and gap <= CLOSE_POINTS:
        line = f"{line[:-1]}, {gap:.1f} short."
    since = ""
    if era_best is not None:
        since = f"Since {TWELVE}, the best was {_phrase(era_best, True)}."
    return [_as_mark(
        group, "Biggest win", status, line, since, _back_line(best, all_best, True, True),
        best.who, best.week,
    )]


def _score_mark(records: list[SeasonRecord], year: int, high: bool) -> list[Mark]:
    current = next((record for record in records if record.year == year), None)
    if current is None:
        return []
    best = _best(_scores(current), high=high)
    if best is None:
        return []
    era_name = "twelve"
    era_hits = [hit for record in _pool(records, year, era_name, True) for hit in _scores(record)]
    all_hits = [hit for record in _pool(records, year, "all", True) for hit in _scores(record)]
    era_best = _best(era_hits, high=high)
    all_best = _best(all_hits, high=high)
    ranked = [hit for record in _pool(records, year, era_name, False) for hit in _scores(record)]
    judged = _score_status(best, era_best, all_best, high, _rank(best.value, ranked, high))
    if judged is None:
        return []
    group, status = judged
    name = "Highest week" if high else "Lowest week"
    gap = ((era_best.value - best.value) if high else (best.value - era_best.value)) if era_best else 0
    if group == "close" and era_best is not None and 0 < gap <= CLOSE_POINTS:
        line = f"{_num(best.value)}, {best.who}, week {best.week}. {gap:.1f} short."
    elif group == "close":
        line = (
            f"{_num(best.value)}, {best.who}, week {best.week}. "
            f"{_ordinal(_rank(best.value, ranked, high))} since {TWELVE}."
        )
    else:
        line = f"{_num(best.value)}, {best.who}, week {best.week}."
    word = "best" if high else "lowest"
    since = f"Since {TWELVE}, the {word} was {_phrase(era_best, False)}." if era_best else ""
    back = _back_line(best, all_best, high, False).replace("the best back to 2011", f"the {word} back to 2011")
    return [_as_mark(group, name, status, line, since, back, best.who, best.week)]


def _counts(record: SeasonRecord) -> dict[str, int]:
    people = _people(record)
    totals: dict[str, int] = {}
    for week in record.weeks:
        if not week.scores:
            continue
        high = max(score for _team, score in week.scores)
        for team_id, score in week.scores:
            person = people.get(team_id)
            if person and score == high:
                totals[person] = totals.get(person, 0) + 1
    return totals


def _high_count_mark(records: list[SeasonRecord], year: int, weeks_left: int) -> list[Mark]:
    current = next((record for record in records if record.year == year), None)
    if current is None:
        return []
    now = _counts(current)
    if not now:
        return []
    count = max(now.values())
    people = sorted(person for person, total in now.items() if total == count)
    who = " and ".join(people)

    def best_in(era: str) -> tuple[int, str, int] | None:
        found: tuple[int, str, int] | None = None
        for record in _pool(records, year, era, True):
            for person, total in _counts(record).items():
                if found is None or total > found[0]:
                    found = (total, person, record.year)
        return found

    era_best = best_in("twelve")
    all_best = best_in("all")
    era_n = era_best[0] if era_best else 0
    all_n = all_best[0] if all_best else 0
    line = f"{count}, {who}."
    if weeks_left:
        word = "week" if weeks_left == 1 else "weeks"
        line = f"{count}, {who}. {weeks_left} {word} left."
    since = ""
    if era_best:
        since = f"Since {TWELVE}, the most was {era_best[0]}, {era_best[1]}, {era_best[2]}."
    if count > all_n and all_best:
        back = f"Back to 2011, the most was {all_best[0]}, {all_best[1]}, {all_best[2]}. This passed that too."
        group, status = "broken", "Record broken"
    elif count == all_n and all_best and count:
        back = f"Back to 2011, this ties {all_best[0]}, {all_best[1]}, {all_best[2]}."
        group, status = "tied", "Tied the record"
    elif count > era_n and era_best:
        back = f"Back to 2011, the most was {all_n}, {all_best[1]}, {all_best[2]}." if all_best else ""
        group, status = "broken", "Record broken"
    elif count == era_n and era_best and count:
        back = f"Back to 2011, the most was {all_n}, {all_best[1]}, {all_best[2]}." if all_best else ""
        group, status = "tied", "Tied the record"
    elif weeks_left and count + weeks_left > era_n and era_best:
        need = era_n - count + 1
        word = "more" if need != 1 else "more"
        line = f"{line[:-1]} {need} {word} would pass it."
        back = f"Back to 2011, the most was {all_n}, {all_best[1]}, {all_best[2]}." if all_best else ""
        group, status = "open", "Record watch"
    elif weeks_left == 0 and era_best and count == era_n - 1:
        line = f"{count}, {who}. One short."
        back = f"Back to 2011, the most was {all_n}, {all_best[1]}, {all_best[2]}." if all_best else ""
        group, status = "close", "Close"
    else:
        return []
    return [_as_mark(group, "Weeks with the high score", status, line, since, back, who)]


def _length_before(runs: list[Streak], year: int) -> tuple[int, str]:
    earlier = [run for run in runs if int(run.end[:4]) < year]
    if not earlier:
        return 0, ""
    best = max(earlier, key=lambda run: run.length)
    return best.length, f"{best.length}, {best.person}, {best.span}"


def _this_run(runs: list[Streak], year: int) -> Streak | None:
    chosen = [run for run in runs if run.end.startswith(f"{year} ")]
    if not chosen:
        return None
    return max(chosen, key=lambda run: (run.length, run.live))


def _streak_mark(
    name: str,
    era_phrase: str,
    era_runs: list[Streak],
    all_runs: list[Streak],
    year: int,
    remaining: int,
    ended_word: str,
) -> Mark | None:
    era_best, era_text = _length_before(era_runs, year)
    all_best, all_text = _length_before(all_runs, year)
    run = _this_run(era_runs, year) or _this_run(all_runs, year)
    if run is None or (era_best == 0 and all_best == 0):
        return None
    length = run.length
    line = f"{length}, {run.person}, {run.span}."
    since = f"Since {era_phrase}, the longest was {era_text}." if era_text else ""
    back = f"Back to 2011, the longest was {all_text}." if all_text else ""
    week = _end_week(run.end, year)

    def placed(group: str, status: str, text: str, back_line: str) -> Mark:
        return _as_mark(group, name, status, text, since, back_line, run.person, week)

    if length > all_best and all_best:
        back = f"{back} This passed that too." if back else "This passed the best back to 2011."
        return placed("broken", "Record broken", line, back)
    if all_best and length == all_best:
        back = f"Back to 2011, this ties {all_text}."
        return placed("tied", "Tied the record", line, back)
    if length > era_best and era_best:
        return placed("broken", "Record broken", line, back)
    if era_best and length == era_best:
        return placed("tied", "Tied the record", line, back)
    # No weeks left this season still leaves next season's first week for a live run.
    ahead = remaining or (1 if run.live else 0)
    if run.live and ahead and era_best and length + ahead >= era_best:
        need = era_best - length
        if need <= 0:
            return None
        more = "One more would pass it." if need == 1 else f"{need} more would pass it."
        return placed("open", "Record watch", f"{line[:-1]} {more}", back)
    if not run.live and era_best and length == era_best - 1:
        text = f"{length}, {run.person}. One short. {ended_word}"
        return placed("close", "Close", text, back)
    return None


def _week_streak(
    records: list[SeasonRecord],
    year: int,
    live: frozenset[str],
    weeks_left: int,
    name: str,
    counts: Callable[[float, list[float]], bool],
    era_phrase: str,
) -> list[Mark]:
    era = "top" if era_phrase == TOP_HALF else "twelve"

    def steps(chosen: list[SeasonRecord]) -> dict[str, list[tuple[str, bool]]]:
        return _week_steps(chosen, counts)

    era_runs = _runs(steps([record for record in records if _era(record, era) and record.year <= year]), live)
    all_runs = _runs(steps([record for record in records if record.year <= year]), live)
    mark = _streak_mark(name, era_phrase, era_runs, all_runs, year, weeks_left, "It ended.")
    return [mark] if mark else []


def _loss_streak(
    records: list[SeasonRecord], year: int, live: frozenset[str], weeks_left: int
) -> list[Mark]:
    def steps(chosen: list[SeasonRecord]) -> dict[str, list[tuple[str, bool]]]:
        return _game_steps(chosen, ("regular",), False)

    era_runs = _runs(steps([record for record in records if _era(record, "top") and record.year <= year]), live)
    all_runs = _runs(steps([record for record in records if record.year <= year]), live)
    mark = _streak_mark(
        "Losses in a row", TOP_HALF, era_runs, all_runs, year, weeks_left, "It ended."
    )
    return [mark] if mark else []


def _winning_seasons(
    records: list[SeasonRecord], year: int, games_left: int, finished: bool
) -> list[Mark]:
    def winning(team: TeamRecord) -> bool:
        return team.wins > team.losses

    def decided(team: TeamRecord) -> bool | None:
        wins = team.wins
        losses = team.losses
        if wins > losses + games_left:
            return True
        if finished or wins + games_left <= losses:
            return wins > losses
        return None

    mark = _season_run(
        records, year, not finished, "Winning seasons in a row", TWELVE, "twelve", winning, decided
    )
    return [mark] if mark else []


def _playoff_trips(records: list[SeasonRecord], year: int, finished: bool) -> list[Mark]:
    def made(team: TeamRecord) -> bool:
        return bool(team.seed)

    def decided(team: TeamRecord) -> bool | None:
        if team.seed:
            return True
        if finished:
            return False
        return None

    mark = _season_run(
        records, year, not finished, "Playoff trips in a row", SIX, "six", made, decided
    )
    return [mark] if mark else []


def _playoff_misses(records: list[SeasonRecord], year: int, finished: bool) -> list[Mark]:
    """One line, for the longest active drought that a miss this year would lead."""

    def missed(team: TeamRecord) -> bool:
        return not bool(team.seed)

    past = [record for record in records if record.year < year]
    era_past = [record for record in past if _era(record, "twelve")]
    people = frozenset(team.person for record in past for team in record.teams)
    era_prior = _runs(_season_steps(era_past, missed), people)
    all_prior = _runs(_season_steps(past, missed), people)
    era_best, era_text = _length_before(era_prior, year + 1)
    all_best, all_text = _length_before(all_prior, year + 1)
    if not era_best:
        return []
    current = next(record for record in records if record.year == year)
    best: Mark | None = None
    best_base = -1
    for team in current.teams:
        runs = [run for run in era_prior if run.person == team.person and run.live]
        base = max((run.length for run in runs), default=0)
        if team.seed or base + 1 < era_best:
            continue
        if finished:
            length = base + 1
            group = _season_group(length, era_best, all_best)
            if group is None:
                continue
            status = "Record broken" if group == "broken" else "Tied the record"
            line = f"{length}, {team.person}."
            candidate = _season_result(
                group, status, "Playoff misses in a row", line, TWELVE, era_text, all_text, all_best, length,
                team.person,
            )
        else:
            line = f"{team.person}, if he misses. That would be {base + 1}."
            candidate = _season_result(
                "open", "Record watch", "Playoff misses in a row", line, TWELVE, era_text, all_text,
                all_best, base + 1, team.person,
            )
        if base > best_base:
            best, best_base = candidate, base
    return [best] if best else []


def _season_run(
    records: list[SeasonRecord],
    year: int,
    still_going: bool,
    name: str,
    era_phrase: str,
    era: str,
    past_counts: Callable[[TeamRecord], bool],
    decided: Callable[[TeamRecord], bool | None],
) -> Mark | None:
    """A season-by-season run. This year counts only once it is decided."""
    past = [record for record in records if record.year < year]
    era_past = [record for record in past if _era(record, era)]
    people = frozenset(team.person for record in past for team in record.teams)
    era_prior = _runs(_season_steps(era_past, past_counts), people)
    all_prior = _runs(_season_steps(past, past_counts), people)
    era_best, era_text = _length_before(era_prior, year + 1)
    all_best, all_text = _length_before(all_prior, year + 1)
    current = next(record for record in records if record.year == year)
    best_mark: Mark | None = None
    best_length = -1
    for team in current.teams:
        runs = [run for run in era_prior if run.person == team.person and run.live]
        base = max((run.length for run in runs), default=0)
        outcome = decided(team)
        if outcome is True:
            length = base + 1
            group = _season_group(length, era_best, all_best)
            if group not in ("broken", "tied"):
                continue
            status = {"broken": "Record broken", "tied": "Tied the record"}[group]
            extra = " Already locked." if still_going else ""
            line = f"{length}, {team.person}.{extra}"
            candidate = _season_result(
                group, status, name, line, era_phrase, era_text, all_text, all_best, length, team.person,
            )
            if length > best_length:
                best_mark, best_length = candidate, length
        elif outcome is None and still_going and era_best and base < era_best and base + 1 >= era_best:
            line = f"{base}, {team.person}. One more would pass it."
            candidate = _season_result(
                "open", "Record watch", name, line, era_phrase, era_text, all_text, all_best, base,
                team.person,
            )
            if base > best_length:
                best_mark, best_length = candidate, base
        elif outcome is False and era_best and base == era_best - 1:
            line = f"{base}, {team.person}. One short. It ended."
            return _season_result(
                "close", "Close", name, line, era_phrase, era_text, all_text, all_best, base, team.person,
            )
    return best_mark


def _leading_number(mark: Mark) -> int:
    piece = mark.line.split(",", 1)[0]
    return int(piece) if piece.isdigit() else 0


def _season_group(length: int, era_best: int, all_best: int) -> str | None:
    if all_best and length > all_best:
        return "broken"
    if all_best and length == all_best:
        return "tied"
    if era_best and length > era_best:
        return "broken"
    if era_best and length == era_best:
        return "tied"
    if era_best and length == era_best - 1:
        return "close"
    return None


def _season_result(
    group: str,
    status: str,
    name: str,
    line: str,
    era_phrase: str,
    era_text: str,
    all_text: str,
    all_best: int,
    length: int,
    person: str = "",
) -> Mark:
    since = f"Since {era_phrase}, the longest was {era_text}." if era_text else ""
    if all_text and length > all_best:
        back = f"Back to 2011, the longest was {all_text}. This passed that too."
    elif all_text and length == all_best:
        back = f"Back to 2011, this ties {all_text}."
    elif all_text:
        back = f"Back to 2011, the longest was {all_text}."
    else:
        back = ""
    return _as_mark(group, name, status, line, since, back, person)


def _record_mark(
    records: list[SeasonRecord], year: int, games_left: int, finished: bool
) -> list[Mark]:
    current = next(record for record in records if record.year == year)
    if not current.teams:
        return []
    leader = max(current.teams, key=lambda team: (team.wins, team.points_for))
    possible = leader.wins + games_left

    def best_wins(era: str, before: bool) -> tuple[int, str, int, int] | None:
        found: tuple[int, str, int, int] | None = None
        for record in _pool(records, year, era, before):
            if not _era(record, "top"):
                continue
            for team in record.teams:
                if found is None or team.wins > found[0]:
                    found = (team.wins, team.person, record.year, team.losses)
        return found

    era_best = best_wins("top", True)
    if era_best is None:
        return []
    line_record = f"{era_best[0]}-{era_best[3]}, {era_best[1]}, {era_best[2]}"
    since = f"Since {TOP_HALF}, the best was {line_record}."
    back = "Before that extra game, a season was one win a week, so this record has no older twin."
    record_wins = era_best[0]
    if leader.wins > record_wins:
        group, status = "broken", "Record broken"
        line = f"{leader.wins}-{leader.losses}, {leader.person}."
    elif finished and leader.wins == record_wins:
        group, status = "tied", "Tied the record"
        line = f"{leader.wins}-{leader.losses}, {leader.person}."
    elif not finished and possible > record_wins:
        group, status = "open", "Record watch"
        line = (
            f"{leader.wins}-{leader.losses}, {leader.person}. {games_left} games left. "
            f"A win-out would pass {line_record}."
        )
    elif not finished and possible == record_wins:
        group, status = "open", "Record watch"
        line = (
            f"{leader.wins}-{leader.losses}, {leader.person}. {games_left} games left. "
            f"A win-out would tie {line_record}."
        )
    elif finished and leader.wins == record_wins - 1:
        group, status = "close", "Close"
        line = f"{leader.wins}-{leader.losses}, {leader.person}. One win short."
    else:
        return []
    return [_as_mark(group, "Best record", status, line, since, back, leader.person)]


def _points_mark(
    records: list[SeasonRecord], year: int, played: int, weeks_left: int
) -> list[Mark]:
    current = next((record for record in records if record.year == year), None)
    if current is None or not current.teams or played <= 0:
        return []
    leader = max(current.teams, key=lambda team: team.points_for)
    highs = [hit.value for record in records if record.year <= year for hit in _scores(record)]
    ceiling = (max(highs) if highs else 0) * weeks_left

    def best_points(era: str) -> tuple[float, str, int] | None:
        found: tuple[float, str, int] | None = None
        for record in _pool(records, year, era, True):
            for team in record.teams:
                if found is None or team.points_for > found[0]:
                    found = (round(team.points_for, 2), team.person, record.year)
        return found

    era_best = best_points("twelve")
    all_best = best_points("all")
    target = era_best[0] if era_best else (all_best[0] if all_best else 0)
    if not target:
        return []
    need = round(target - leader.points_for, 1)
    since = ""
    if era_best:
        since = f"Since {TWELVE}, the most was {_num(era_best[0])}, {era_best[1]}, {era_best[2]}."
    if all_best and leader.points_for > all_best[0]:
        back = f"Back to 2011, the most was {_num(all_best[0])}, {all_best[1]}, {all_best[2]}. This passed that too."
        group, status = "broken", "Record broken"
    elif all_best and abs(leader.points_for - all_best[0]) < 0.05:
        back = f"Back to 2011, this ties {_num(all_best[0])}, {all_best[1]}, {all_best[2]}."
        group, status = "tied", "Tied the record"
    elif era_best and leader.points_for > era_best[0]:
        back = f"Back to 2011, the most was {_num(all_best[0])}, {all_best[1]}, {all_best[2]}." if all_best else ""
        group, status = "broken", "Record broken"
    elif weeks_left and leader.points_for + ceiling >= target:
        pace = leader.points_for / played * (played + weeks_left)
        back = f"Back to 2011, the most was {_num(all_best[0])}, {all_best[1]}, {all_best[2]}." if all_best else ""
        group, status = "open", "Record watch"
        line = (
            f"{leader.points_for:,.1f}, {leader.person}, through week {played}. "
            f"Needs {need:,.1f} more. On pace for {pace:,.0f}."
        )
        return [_as_mark(group, "Most points", status, line, since, back, leader.person)]
    elif weeks_left == 0 and era_best and 0 < need <= CLOSE_POINTS * 10:
        back = f"Back to 2011, the most was {_num(all_best[0])}, {all_best[1]}, {all_best[2]}." if all_best else ""
        line = f"{leader.points_for:,.1f}, {leader.person}. {need:,.1f} short."
        return [_as_mark("close", "Most points", "Close", line, since, back, leader.person)]
    else:
        return []
    line = f"{leader.points_for:,.1f}, {leader.person}."
    return [_as_mark(group, "Most points", status, line, since, back, leader.person)]


def _week_notes(records: list[SeasonRecord], year: int, live: frozenset[str]) -> list[WeekNote]:
    current = next((record for record in records if record.year == year), None)
    if current is None:
        return []
    notes: list[WeekNote] = []
    era_margin = [hit for record in _pool(records, year, "twelve", True) for hit in _margins(record)]
    all_margin = [hit for record in _pool(records, year, "all", True) for hit in _margins(record)]
    era_scores = [hit for record in _pool(records, year, "twelve", True) for hit in _scores(record)]
    for week in sorted(current.weeks, key=lambda item: item.week):
        best_margin = _best(
            [hit for hit in _margins(current) if hit.week == week.week], True
        )
        scores = _scores_in(current, week)
        if best_margin is not None:
            prior = _best(era_margin, True)
            if prior is not None and best_margin.value > prior.value:
                all_prior = _best(all_margin, True)
                extra = ""
                if all_prior is not None and best_margin.value > all_prior.value:
                    extra = f" Back to 2011, the best had been {_phrase(all_prior, True)}."
                notes.append(WeekNote(
                    week.week,
                    "Record broken",
                    f"{_num(best_margin.value)}, {best_margin.who}. Since {TWELVE}, the best had been {_phrase(prior, True)}.{extra}",
                ))
            elif prior is not None and 0 < prior.value - best_margin.value <= CLOSE_POINTS:
                notes.append(WeekNote(
                    week.week,
                    "Close",
                    f"{_num(best_margin.value)}, {best_margin.who}, {prior.value - best_margin.value:.1f} short of {_phrase(prior, True)}.",
                ))
            era_margin.append(best_margin)
            all_margin.append(best_margin)
        if scores:
            high = max(scores, key=lambda hit: hit.value)
            low = min(scores, key=lambda hit: hit.value)
            prior_high = _best(era_scores, True)
            prior_low = _best(era_scores, False)
            if prior_high is not None and high.value > prior_high.value:
                notes.append(WeekNote(
                    week.week,
                    "Record broken",
                    f"{_num(high.value)}, {high.who}. Since {TWELVE}, the best week had been {_phrase(prior_high, False)}.",
                ))
            elif prior_high is not None and 0 < prior_high.value - high.value <= CLOSE_POINTS:
                notes.append(WeekNote(
                    week.week,
                    "Close",
                    f"{_num(high.value)}, {high.who}, {prior_high.value - high.value:.1f} short of {_phrase(prior_high, False)}, the best week since {TWELVE}.",
                ))
            if prior_low is not None and low.value < prior_low.value:
                notes.append(WeekNote(
                    week.week,
                    "Record broken",
                    f"{_num(low.value)}, {low.who}. Since {TWELVE}, the lowest week had been {_phrase(prior_low, False)}.",
                ))
            era_scores.extend(scores)
    notes += _count_notes(records, year)
    notes += _streak_end_notes(records, year, live)
    return notes


def _scores_in(record: SeasonRecord, week: WeekScores) -> list[_Hit]:
    people = _people(record)
    return [
        _Hit(round(score, 2), people[team_id], record.year, week.week)
        for team_id, score in week.scores
        if team_id in people
    ]


def _count_notes(records: list[SeasonRecord], year: int) -> list[WeekNote]:
    current = next(record for record in records if record.year == year)
    prior = 0
    who = ""
    when = 0
    for record in _pool(records, year, "twelve", True):
        for person, total in _counts(record).items():
            if total > prior:
                prior, who, when = total, person, record.year
    if not prior:
        return []
    running: dict[str, int] = {}
    notes: list[WeekNote] = []
    people = _people(current)
    water = prior
    for week in sorted(current.weeks, key=lambda item: item.week):
        if not week.scores:
            continue
        high = max(score for _team, score in week.scores)
        for team_id, score in week.scores:
            name = people.get(team_id)
            if name and score == high:
                running[name] = running.get(name, 0) + 1
                if running[name] > water:
                    notes.append(WeekNote(
                        week.week,
                        "Record broken",
                        f"{name} had the high score for the {_ordinal(running[name])} time. "
                        f"Since {TWELVE}, the most had been {prior}, {who}, {when}.",
                    ))
                    water = running[name]
    return notes


def _week_stamp(text: str) -> tuple[int, int]:
    """(year, week) from a streak end such as ``2024 Wk 13``."""
    if " Wk " not in text:
        return int(text[:4]), 0
    year_text, week_text = text.split(" Wk ", 1)
    return int(year_text), int(week_text.split()[0])


def _mark_before(runs: list[Streak], run: Streak) -> Streak | None:
    """The longest top-half run that had already ended. This season counts."""
    end = _week_stamp(run.end)
    earlier = [
        other
        for other in runs
        if (other.person, other.start, other.end) != (run.person, run.start, run.end)
        and _week_stamp(other.end) < end
    ]
    if not earlier:
        return None
    return max(
        earlier,
        key=lambda other: (other.length, tuple(-part for part in _week_stamp(other.start))),
    )


def _streak_end_notes(
    records: list[SeasonRecord], year: int, live: frozenset[str]
) -> list[WeekNote]:
    notes: list[WeekNote] = []
    if not any(rules_for(record.year).top_half_game and record.year == year for record in records):
        return notes
    chosen = [record for record in records if _era(record, "top") and record.year <= year]
    runs = _runs(_week_steps(chosen, _top_half), live)
    for run in runs:
        if not run.end.startswith(f"{year} Wk"):
            continue
        held = _mark_before(runs, run)
        if held is None:
            continue
        week = int(run.end.rsplit(" ", 1)[-1])
        mark = f"{held.length}, {held.person}, {held.span}, for top-half weeks in a row"
        if run.live and run.length + 1 == held.length:
            notes.append(WeekNote(
                week,
                "Record watch",
                f"{run.person} has {run.length} top-half weeks in a row. One more would tie {mark}.",
            ))
        elif not run.live and run.length >= held.length:
            notes.append(WeekNote(
                week,
                "Streak ended",
                f"{run.person}'s {run.length} top-half weeks ended. "
                f"{run.length} is the longest since {TOP_HALF}.",
            ))
        elif not run.live and run.length == held.length - 1:
            notes.append(WeekNote(
                week,
                "Close",
                f"{run.person}'s {run.length} top-half weeks ended. One short of {mark}.",
            ))
    return notes


def _playoff_week_notes(
    records: list[SeasonRecord], year: int, players: dict[int, Any]
) -> list[WeekNote]:
    """Record broken or Close on a playoff week, against earlier playoff weeks."""
    notes: list[WeekNote] = []
    highs: list[_Hit] = []
    lows: list[_Hit] = []
    margins: list[_Hit] = []
    era_name = "six" if rules_for(year).playoff_teams >= 6 else "all"
    era_word = SIX if era_name == "six" else "2011"
    for record in records:
        weeks = playoff_results(record, players.get(record.year))
        for week in sorted(weeks):
            scores, games = weeks[week]
            if record.year == year and scores:
                best = max(scores, key=lambda item: item[1])
                worst = min(scores, key=lambda item: item[1])
                prior_high = _best([hit for hit in highs if _era_year(hit.year, era_name)], True)
                prior_low = _best([hit for hit in lows if _era_year(hit.year, era_name)], False)
                if prior_high is not None and best[1] > prior_high.value:
                    notes.append(WeekNote(
                        week,
                        "Record broken",
                        f"{_num(best[1])}, {best[0]}. Since {era_word}, the best playoff "
                        f"week had been {_phrase(prior_high, False)}.",
                    ))
                elif prior_high is not None and 0 < prior_high.value - best[1] <= CLOSE_POINTS:
                    notes.append(WeekNote(
                        week,
                        "Close",
                        f"{_num(best[1])}, {best[0]}, {prior_high.value - best[1]:.1f} short of "
                        f"{_phrase(prior_high, False)}, the best playoff week since {era_word}.",
                    ))
                if prior_low is not None and worst[1] < prior_low.value:
                    notes.append(WeekNote(
                        week,
                        "Record broken",
                        f"{_num(worst[1])}, {worst[0]}. Since {era_word}, the lowest playoff "
                        f"week had been {_phrase(prior_low, False)}.",
                    ))
                blown: tuple[float, str] | None = None
                for home, away, home_score, away_score in games:
                    margin = abs(home_score - away_score)
                    winner, loser = (home, away) if home_score >= away_score else (away, home)
                    if blown is None or margin > blown[0]:
                        blown = (margin, f"{winner} over {loser}")
                prior_margin = _best(
                    [hit for hit in margins if _era_year(hit.year, era_name)], True
                )
                if blown is not None and prior_margin is not None and blown[0] > prior_margin.value:
                    notes.append(WeekNote(
                        week,
                        "Record broken",
                        f"{_num(blown[0])}, {blown[1]}. Since {era_word}, the best playoff "
                        f"win had been {_phrase(prior_margin, True)}.",
                    ))
                elif (
                    blown is not None
                    and prior_margin is not None
                    and 0 < prior_margin.value - blown[0] <= CLOSE_POINTS
                ):
                    notes.append(WeekNote(
                        week,
                        "Close",
                        f"{_num(blown[0])}, {blown[1]}, {prior_margin.value - blown[0]:.1f} "
                        f"short of {_phrase(prior_margin, True)}, the best playoff win "
                        f"since {era_word}.",
                    ))
            for person, score in scores:
                hit = _Hit(round(score, 2), person, record.year, week)
                highs.append(hit)
                lows.append(hit)
            for home, away, home_score, away_score in games:
                margin = round(abs(home_score - away_score), 2)
                if margin == 0:
                    continue
                winner, loser = (home, away) if home_score >= away_score else (away, home)
                margins.append(_Hit(margin, f"{winner} over {loser}", record.year, week))
    return notes


def _era_year(season: int, era: str) -> bool:
    if era == "six":
        return rules_for(season).playoff_teams >= 6
    return True
