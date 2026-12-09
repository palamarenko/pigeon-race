"""Race scenarios with every timer failure from the brief, plus the true answer.

The expected results come from the ground truth the generator invents
(real flight times), not from app.domain, so they check it independently.

    python -m simulator.scenario --seed 7          # compare app.domain with the truth
    python -m simulator.scenario --seed 7 --dump   # also print the events
"""
from __future__ import annotations

import argparse
import json
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

RESET_EPOCH = datetime(2000, 1, 1, tzinfo=timezone.utc)  # what a timer shows after a cut


def iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Scenario:
    race_id: str
    events: list[dict]          # in delivery order: shuffled, with retries
    expected: list[dict]        # GET /races/{race_id}/results
    notes: list[str]            # which failures were injected


def true_speed(distance_m: int, flight: timedelta) -> float:
    value = Decimal(distance_m) * 60 / Decimal(int(flight.total_seconds()))
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def generate(seed: int, race_id: str | None = None, start: datetime | None = None) -> Scenario:
    rng = random.Random(seed)
    race_id = race_id or f"sim-{seed}"
    release = start or datetime(2026, 6, 1, 7, 0, tzinfo=timezone.utc) + timedelta(days=seed % 300)
    notes: list[str] = []
    n_lofts = rng.randint(3, 6)
    lofts = [f"{race_id}-L{i}" for i in range(1, n_lofts + 1)]
    # A6: sometimes timers have their own ids, so the app must infer the loft.
    own_timer_ids = rng.random() < 0.3
    timer_of = {l: (f"{race_id}-T{i}" if own_timer_ids else l) for i, l in enumerate(lofts, 1)}
    if own_timer_ids:
        notes.append("timer ids differ from loft ids")
    distances = {l: rng.randint(40_000, 250_000) for l in lofts}

    # Ground truth per timer: (true time, kind, payload) happenings.
    happenings: dict[str, list[tuple[datetime, str, dict]]] = {timer_of[l]: [] for l in lofts}
    entries, expected, ring_events = [], [], []
    bird_no = 0
    for loft in lofts:
        timer = timer_of[loft]
        for _ in range(rng.randint(2, 5)):
            bird_no += 1
            registered = f"{race_id}-UA-{bird_no:04d}"
            entries.append({"ring": registered, "loft_id": loft})
            worn = registered
            ring_known = True
            if rng.random() < 0.15:  # lost its ring before the race
                worn = registered + "-N"
                if rng.random() < 0.7:
                    ring_events.append({"type": "ring_replaced", "old_ring": registered, "new_ring": worn})
                    notes.append(f"{registered}: ring replaced, reported (maybe late)")
                else:
                    ring_known = False
                    notes.append(f"{registered}: ring replaced, never reported")
            for _ in range(rng.randint(0, 2)):  # home before the release
                happenings[timer].append((release - timedelta(minutes=rng.randint(30, 300)), "arrival", {"ring": worn}))
            if rng.random() < 0.1:
                notes.append(f"{registered}: lost, never returns")
                continue
            flight = timedelta(seconds=rng.randint(30 * 60, 240 * 60))
            arrived = release + flight
            if rng.random() < 0.15:  # stops at a neighbour's loft on the way
                other = timer_of[rng.choice([l for l in lofts if l != loft])]
                happenings[other].append((arrived - timedelta(minutes=rng.randint(1, 20)), "arrival", {"ring": worn}))
            happenings[timer].append((arrived, "arrival", {"ring": worn, "first_of": registered, "flight": flight, "loft": loft}))
            for _ in range(rng.randint(0, 2)):  # goes out and back in again
                happenings[timer].append((arrived + timedelta(minutes=rng.randint(1, 60)), "arrival", {"ring": worn}))
        if rng.random() < 0.2:  # a bird not entered in the race
            happenings[timer].append((release + timedelta(minutes=rng.randint(10, 200)), "arrival", {"ring": f"{race_id}-STRAY"}))

    # Power cuts: checked (time recoverable) or never checked (A10).
    unchecked_after: dict[str, datetime] = {}
    for loft in lofts:
        timer = timer_of[loft]
        roll = rng.random()
        if roll < 0.35:
            cut = release + timedelta(minutes=rng.randint(-120, 200))
            happenings[timer].append((cut, "power_on", {}))
            happenings[timer].append((cut + timedelta(minutes=rng.randint(30, 600)), "clock_check", {}))
            notes.append(f"{timer}: power cut at {iso(cut)}, checked later")
        elif roll < 0.45:
            cut = release + timedelta(minutes=rng.randint(10, 200))
            happenings[timer].append((cut, "power_on", {}))
            unchecked_after[timer] = cut
            notes.append(f"{timer}: power cut at {iso(cut)}, never checked")

    # Turn the truth into timer events: seq order = time order, clock per segment.
    events: list[dict] = []
    for timer, items in happenings.items():
        items.sort(key=lambda h: (h[0], h[1] != "power_on"))
        clock_base: tuple[datetime, datetime] | None = None  # (true time of cut, reset value)
        for seq, (moment, kind, payload) in enumerate(items, 1):
            if kind == "power_on":
                clock_base = (moment, RESET_EPOCH + timedelta(hours=rng.randint(0, 5)))
            shown = moment if clock_base is None else clock_base[1] + (moment - clock_base[0])
            event = {"type": kind, "timer_id": timer, "seq": seq, "clock": iso(shown)}
            if kind == "arrival":
                event.update(race_id=race_id, ring=payload["ring"])
            if kind == "clock_check":
                event["true_time"] = iso(moment)
            events.append(event)
            if "first_of" in payload:
                registered = payload["first_of"]
                ring_ok = payload["ring"] == registered or any(
                    r["old_ring"] == registered for r in ring_events)
                hidden = timer in unchecked_after and moment >= unchecked_after[timer]
                if ring_ok and not hidden:
                    expected.append({"ring": registered,
                                     "speed_m_per_min": true_speed(distances[payload["loft"]], payload["flight"])})

    race = {"type": "race", "race_id": race_id, "release_at": iso(release),
            "entries": entries, "distances_m": distances}
    events = [race] + events + ring_events
    expected.sort(key=lambda r: (-r["speed_m_per_min"], r["ring"]))

    # Delivery: any order, retries (duplicates), timers dumping late.
    delivered = events + [e for e in events if rng.random() < 0.25]
    rng.shuffle(delivered)
    return Scenario(race_id, delivered, expected, notes)


def main() -> None:
    from app.domain import compute_race

    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--dump", action="store_true")
    args = parser.parse_args()
    s = generate(args.seed)
    if args.dump:
        print(json.dumps(s.events, indent=1))
    print("\n".join(s.notes))
    got = compute_race(s.events, s.race_id).results()
    print("expected:", json.dumps(s.expected))
    print("got:     ", json.dumps(got))
    print("MATCH" if got == s.expected else "MISMATCH")
    raise SystemExit(0 if got == s.expected else 1)


if __name__ == "__main__":
    main()
