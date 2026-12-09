"""Timer simulator: plays generated races into the app over HTTP, like real timers.

Each round invents a race with failures (simulator/scenario.py), sends every
event to POST /events in shuffled order with duplicates, retrying on errors
and timeouts like a real sender, then asks for the results and logs whether
they match the truth.

    APP_URL=http://localhost:8000 python -m simulator.run           # forever
    APP_URL=http://localhost:8000 python -m simulator.run --once    # one race, exit 1 on mismatch
"""
from __future__ import annotations

import argparse
import json
import os
import random
import time
from datetime import datetime, timedelta, timezone

import httpx

from simulator.scenario import generate


def send(client: httpx.Client, event: dict, attempts: int = 30) -> None:
    """Deliver one event; 2xx means accepted, anything else is retried."""
    for attempt in range(attempts):
        try:
            r = client.post("/events", json=event)
            if r.is_success:
                return
            if r.status_code == 422:
                raise RuntimeError(f"app rejected a valid event: {r.text}")
        except httpx.TransportError:
            pass
        time.sleep(min(0.2 * 2 ** attempt, 5))
    raise RuntimeError(f"could not deliver {event}")


def play_race(client: httpx.Client, seed: int) -> bool:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    race_id = f"sim-{now:%Y%m%d%H%M%S}-{seed}"
    s = generate(seed, race_id=race_id, start=now - timedelta(hours=6))
    for event in s.events:
        send(client, event)
    got = client.get(f"/races/{race_id}/results").json()
    ok = got == s.expected
    print(json.dumps({
        "race_id": race_id, "events_sent": len(s.events), "finishers": len(got),
        "injected": len(s.notes), "match": ok,
    }), flush=True)
    if not ok:
        print(json.dumps({"expected": s.expected, "got": got, "notes": s.notes}), flush=True)
    return ok


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--seed", type=int)
    args = parser.parse_args()
    url = os.environ.get("APP_URL", "http://localhost:8000")
    interval = float(os.environ.get("SIM_INTERVAL_SECONDS", "20"))
    rng = random.Random(args.seed)
    with httpx.Client(base_url=url, timeout=10) as client:
        while True:
            ok = play_race(client, rng.randrange(1_000_000))
            if args.once:
                raise SystemExit(0 if ok else 1)
            time.sleep(interval)


if __name__ == "__main__":
    main()
