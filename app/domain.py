"""Race results as a pure function of the raw event log.

No database, network or wall clock here: the same events in any order,
with any duplicates, give the same answer. Assumption ids (A1..) refer to
ASSUMPTIONS.md.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable

TIMER_TYPES = ("arrival", "power_on", "clock_check")
CLOCK_CHECK_TOLERANCE = timedelta(seconds=2)


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def dedup_key(event: dict) -> tuple | None:
    """Idempotency key of an event (A3)."""
    kind = event.get("type")
    if kind in TIMER_TYPES:
        return ("timer", str(event["timer_id"]), int(event["seq"]))
    if kind == "race":
        return ("race", str(event["race_id"]))
    if kind == "ring_replaced":
        return ("ring", str(event["old_ring"]), str(event["new_ring"]))
    return None


def dedup(events: Iterable[dict]) -> tuple[list[dict], list[tuple]]:
    """First copy wins; a repeat with a different body is a conflict (A3)."""
    seen: dict[tuple, dict] = {}
    conflicts: list[tuple] = []
    for event in events:
        key = dedup_key(event)
        if key is None:
            continue
        if key in seen:
            if seen[key] != event:
                conflicts.append(key)
            continue
        seen[key] = event
    return list(seen.values()), conflicts


# --- clocks -----------------------------------------------------------------

@dataclass
class TimerClock:
    """True time of each event of one timer, by seq (A9-A13)."""
    timer_id: str
    times: dict[int, datetime | None] = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)  # sorted by seq
    anomalies: list[dict] = field(default_factory=list)
    segment_of: dict[int, int] = field(default_factory=dict)
    offsets: dict[int, timedelta | None] = field(default_factory=dict)

    def true_time(self, seq: int) -> datetime | None:
        return self.times.get(seq)

    def surely_before(self, seq: int, moment: datetime) -> bool:
        """A later event (by seq) with a known time <= moment proves it (A11)."""
        return any(
            s > seq and t is not None and t <= moment for s, t in self.times.items()
        )


def build_clock(timer_id: str, events: list[dict]) -> TimerClock:
    clock = TimerClock(timer_id)
    clock.events = sorted(events, key=lambda e: int(e["seq"]))
    # Pass 1: segment of every event and the offset of every segment.
    segment_of: dict[int, int] = {}
    offsets: dict[int, timedelta | None] = {0: timedelta(0)}  # correct until 1st cut
    segment = 0
    for event in clock.events:
        seq = int(event["seq"])
        if event["type"] == "power_on":
            segment += 1
            offsets[segment] = None
        segment_of[seq] = segment
        if event["type"] == "clock_check":
            offset = parse_time(event["true_time"]) - parse_time(event["clock"])
            known = offsets[segment]
            if known is None:
                offsets[segment] = offset
            elif abs(offset - known) > CLOCK_CHECK_TOLERANCE:
                clock.anomalies.append({
                    "kind": "clock_mismatch" if segment == 0 else "inconsistent_checks",
                    "timer_id": timer_id,
                    "seq": seq,
                    "off_by_seconds": (offset - known).total_seconds(),
                })
    # Pass 2: true times.
    for event in clock.events:
        seq = int(event["seq"])
        if event["type"] == "clock_check":
            clock.times[seq] = parse_time(event["true_time"])
            continue
        offset = offsets[segment_of[seq]]
        clock.times[seq] = None if offset is None else parse_time(event["clock"]) + offset
    clock.segment_of = segment_of
    clock.offsets = offsets
    return clock


# --- rings ------------------------------------------------------------------

def ring_owners(entry_rings: Iterable[str], replacements: list[dict]) -> tuple[dict[str, str], set[str]]:
    """Map every ring a registered bird may wear to its registered ring (A14, A15)."""
    forward: dict[str, set[str]] = defaultdict(set)
    for event in replacements:
        forward[str(event["old_ring"])].add(str(event["new_ring"]))
    claims: dict[str, set[str]] = defaultdict(set)
    for entry_ring in entry_rings:
        stack, seen = [entry_ring], {entry_ring}
        while stack:
            ring = stack.pop()
            claims[ring].add(entry_ring)
            for nxt in forward.get(ring, ()):
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
    owners = {ring: next(iter(o)) for ring, o in claims.items() if len(o) == 1}
    conflicted = {ring for ring, o in claims.items() if len(o) > 1}
    return owners, conflicted


# --- results ----------------------------------------------------------------

@dataclass
class BirdOutcome:
    ring: str
    loft_id: str
    status: str  # finished | pending | not_arrived | no_distance
    arrived_at: datetime | None = None
    speed_m_per_min: Decimal | None = None


@dataclass
class RaceOutcome:
    race_id: str
    release_at: datetime
    birds: list[BirdOutcome]
    timer_loft: dict[str, str]
    clocks: dict[str, TimerClock]
    conflicts: list[tuple]
    ring_conflicts: set[str]

    def results(self) -> list[dict]:
        finished = [b for b in self.birds if b.status == "finished"]
        finished.sort(key=lambda b: (-b.speed_m_per_min, b.ring))  # A5
        return [
            {"ring": b.ring, "speed_m_per_min": float(b.speed_m_per_min)}
            for b in finished
        ]


def speed(distance_m: float, flight: timedelta) -> Decimal:
    seconds = Decimal(flight.days * 86400 + flight.seconds) + Decimal(flight.microseconds) / Decimal(10**6)
    value = Decimal(str(distance_m)) * Decimal(60) / seconds
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)  # A5


def map_timers(loft_ids: set[str], arrivals: list[dict], owners: dict[str, str],
               entry_loft: dict[str, str]) -> dict[str, str]:
    """Which loft each timer belongs to (A6)."""
    votes: dict[str, Counter] = defaultdict(Counter)
    timers = set()
    for event in arrivals:
        timer_id = str(event["timer_id"])
        timers.add(timer_id)
        owner = owners.get(str(event["ring"]))
        if owner is not None:
            votes[timer_id][entry_loft[owner]] += 1
    mapping = {t: t for t in timers if t in loft_ids}
    taken = set(mapping.values())
    # One timer per loft: assign the strongest (timer, loft) pairs first, so a
    # timer with few visits cannot claim a loft that its own timer clearly owns.
    pairs = sorted(
        ((n, t, l) for t in timers - mapping.keys() for l, n in votes[t].items()),
        key=lambda p: (-p[0], p[1], p[2]),
    )
    blocked: set[str] = set()
    for i, (n, timer_id, loft_id) in enumerate(pairs):
        if timer_id in mapping or timer_id in blocked or loft_id in taken or loft_id in blocked:
            continue
        rivals = [p for p in pairs[i + 1:] if p[0] == n and p[1] not in mapping
                  and p[2] not in taken and (p[1] == timer_id or p[2] == loft_id)]
        if rivals:  # a tie we cannot break: leave both unmapped
            blocked |= {timer_id, loft_id}
            continue
        mapping[timer_id] = loft_id
        taken.add(loft_id)
    return mapping


def compute_race(events: Iterable[dict], race_id: str) -> RaceOutcome | None:
    events, conflicts = dedup(events)
    race = next((e for e in events if e["type"] == "race" and str(e["race_id"]) == race_id), None)
    if race is None:
        return None  # A4
    release_at = parse_time(race["release_at"])
    entry_loft = {str(e["ring"]): str(e["loft_id"]) for e in race["entries"]}
    distances = {str(k): v for k, v in race["distances_m"].items()}
    owners, ring_conflicts = ring_owners(
        entry_loft, [e for e in events if e["type"] == "ring_replaced"])

    arrivals = [e for e in events if e["type"] == "arrival" and str(e["race_id"]) == race_id]  # A16
    timer_loft = map_timers(set(entry_loft.values()), arrivals, owners, entry_loft)

    by_timer: dict[str, list[dict]] = defaultdict(list)
    for event in events:
        if event["type"] in TIMER_TYPES:
            by_timer[str(event["timer_id"])].append(event)
    clocks = {t: build_clock(t, evs) for t, evs in by_timer.items() if t in timer_loft}

    # Arrivals of each registered bird into its own loft (A7, A8, A15).
    mine: dict[str, list[dict]] = defaultdict(list)
    for event in arrivals:
        owner = owners.get(str(event["ring"]))
        timer_id = str(event["timer_id"])
        if owner is None or timer_loft.get(timer_id) != entry_loft[owner]:
            continue
        mine[owner].append(event)

    birds = []
    for ring, loft_id in entry_loft.items():
        status, arrived_at = first_after_release(mine.get(ring, []), clocks, release_at)
        bird = BirdOutcome(ring, loft_id, status, arrived_at)
        if status == "finished":
            if loft_id not in distances:
                bird.status = "no_distance"
            else:
                bird.speed_m_per_min = speed(distances[loft_id], arrived_at - release_at)
        birds.append(bird)
    return RaceOutcome(race_id, release_at, birds, timer_loft, clocks, conflicts, ring_conflicts)


def first_after_release(arrivals: list[dict], clocks: dict[str, TimerClock],
                        release_at: datetime) -> tuple[str, datetime | None]:
    """First entry after release, judged by seq within each timer (A10-A12)."""
    best: datetime | None = None
    uncertain = False
    per_timer: dict[str, list[dict]] = defaultdict(list)
    for event in arrivals:
        per_timer[str(event["timer_id"])].append(event)
    for timer_id, evs in per_timer.items():
        clock = clocks[timer_id]
        for event in sorted(evs, key=lambda e: int(e["seq"])):
            seq = int(event["seq"])
            moment = clock.true_time(seq)
            if moment is None:
                if clock.surely_before(seq, release_at):
                    continue
                uncertain = True  # might be the real first entry
                break
            if moment <= release_at:
                continue
            if best is None or moment < best:
                best = moment
            break
    if uncertain:
        return "pending", None
    if best is None:
        return "not_arrived", None
    return "finished", best
