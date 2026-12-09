"""HTTP API: POST /events, GET /races/{race_id}/results, GET /races/{race_id}/report."""
from __future__ import annotations

import os

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.domain import compute_race
from app.schemas import EventAdapter
from app.store import MemoryStore, PostgresStore

MAX_BODY_BYTES = 1_000_000


def create_app(store=None) -> FastAPI:
    app = FastAPI(title="Pigeon race results")
    if store is None:
        url = os.environ.get("DATABASE_URL")
        store = PostgresStore(url) if url else MemoryStore()
    app.state.store = store

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.post("/events", status_code=202)
    async def post_event(request: Request):
        raw = await request.body()
        if len(raw) > MAX_BODY_BYTES:
            raise HTTPException(413, "event too large")
        try:
            event = EventAdapter.validate_json(raw)
        except ValidationError as exc:
            # Malformed: a retry cannot fix it, so tell the sender (A2).
            return JSONResponse(status_code=422, content={"errors": exc.errors(include_url=False, include_input=False)})
        # Store the normalised form: one time format, int seq (A3 compares bodies).
        stored = app.state.store.add(event.model_dump(mode="json"))
        return {"accepted": True, "duplicate": not stored}

    def outcome_or_404(race_id: str):
        outcome = compute_race(app.state.store.race_events(race_id), race_id)
        if outcome is None:
            raise HTTPException(404, "unknown race")  # A4
        return outcome

    @app.get("/races/{race_id}/results")
    def results(race_id: str):
        return outcome_or_404(race_id).results()

    @app.get("/races/{race_id}/report")
    def report(race_id: str):
        """Every bird's status and the 'who cheats on time' evidence per loft."""
        outcome = outcome_or_404(race_id)
        return build_report(outcome, app.state.store.conflicts())

    return app


def build_report(outcome, stored_conflicts: list[str]) -> dict:
    import json

    birds = [
        {
            "ring": b.ring,
            "loft_id": b.loft_id,
            "status": b.status,
            "arrived_at": b.arrived_at.isoformat().replace("+00:00", "Z") if b.arrived_at else None,
            "speed_m_per_min": float(b.speed_m_per_min) if b.speed_m_per_min is not None else None,
        }
        for b in sorted(outcome.birds, key=lambda b: b.ring)
    ]
    conflicts = {tuple(json.loads(k)) for k in stored_conflicts} | set(outcome.conflicts)
    lofts: dict[str, dict] = {}
    for timer_id, loft_id in sorted(outcome.timer_loft.items()):
        loft = lofts.setdefault(loft_id, {"loft_id": loft_id, "timers": [], "flags": []})
        loft["timers"].append(timer_id)
        clock = outcome.clocks.get(timer_id)
        if clock is None:
            continue
        loft["flags"].extend(clock.anomalies)
        loft["flags"].extend(cuts_during_race(clock, outcome))
        loft["flags"].extend(
            {"kind": "conflicting_duplicate", "timer_id": timer_id, "seq": key[2]}
            for key in sorted(conflicts) if key[0] == "timer" and key[1] == timer_id
        )
    for loft in lofts.values():
        loft["suspicious"] = bool(loft["flags"])
    return {
        "race_id": outcome.race_id,
        "release_at": outcome.release_at.isoformat().replace("+00:00", "Z"),
        "birds": birds,
        "lofts": sorted(lofts.values(), key=lambda l: (not l["suspicious"], l["loft_id"])),
        "ring_conflicts": sorted(outcome.ring_conflicts),
    }


def cuts_during_race(clock, outcome) -> list[dict]:
    """A power cut between release and this loft's arrivals hides the real clock."""
    flags = []
    for event in clock.events:
        if event["type"] != "power_on":
            continue
        seq = int(event["seq"])
        later_arrivals = [
            e for e in clock.events
            if e["type"] == "arrival" and int(e["seq"]) > seq and e.get("race_id") == outcome.race_id
            and clock.segment_of[int(e["seq"])] == clock.segment_of[seq]
        ]
        if not later_arrivals:
            continue
        checked = clock.offsets[clock.segment_of[seq]] is not None
        flags.append({
            "kind": "power_cut_before_arrivals",
            "timer_id": clock.timer_id,
            "seq": seq,
            "arrivals_affected": len(later_arrivals),
            "clock_checked": checked,
        })
    return flags
