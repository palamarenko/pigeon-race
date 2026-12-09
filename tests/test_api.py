"""HTTP contract from the brief, against the in-memory store."""
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.store import MemoryStore
from tests.test_domain import BASIC, arrival, check, power_on, race


@pytest.fixture
def client():
    return TestClient(create_app(MemoryStore()))


def post_all(client, events):
    for event in events:
        assert client.post("/events", json=event).status_code == 202


def test_results_shape(client):
    post_all(client, BASIC)
    response = client.get("/races/R1/results")
    assert response.status_code == 200
    assert response.json() == [
        {"ring": "UA-2", "speed_m_per_min": 1500.0},
        {"ring": "UA-1", "speed_m_per_min": 1000.0},
    ]


def test_retry_is_accepted_and_idempotent(client):  # A3
    post_all(client, BASIC)
    again = client.post("/events", json=BASIC[1])
    assert again.status_code == 202 and again.json()["duplicate"] is True
    assert len(client.get("/races/R1/results").json()) == 2


def test_time_format_variants_are_the_same_event(client):  # A3
    post_all(client, BASIC)
    same = dict(BASIC[1], clock="2026-06-01T08:00:00+00:00")
    assert client.post("/events", json=same).json()["duplicate"] is True
    report = client.get("/races/R1/report").json()
    assert not any(l["suspicious"] for l in report["lofts"])


def test_unknown_race_404(client):  # A4
    assert client.get("/races/none/results").status_code == 404


def test_event_for_unknown_race_is_accepted(client):  # A2
    assert client.post("/events", json=arrival("L1", 1, "UA-1", "2026-06-01T08:00:00Z", "R9")).status_code == 202


@pytest.mark.parametrize("bad", [
    {"type": "arrival", "timer_id": "L1"},                       # missing fields
    {"type": "teleport"},                                         # unknown type
    {"type": "power_on", "timer_id": "L1", "seq": 1, "clock": "2026-06-01T08:00:00"},  # no timezone
])
def test_malformed_event_rejected(client, bad):  # A2
    assert client.post("/events", json=bad).status_code == 422


def test_not_json_rejected(client):
    assert client.post("/events", content=b"{oops").status_code == 422


def test_report_flags_power_cut_and_conflict(client):
    post_all(client, [
        race(),
        power_on("L1", 1, "2000-01-01T00:00:00Z"),
        arrival("L1", 2, "UA-1", "2000-01-01T00:30:00Z"),
        check("L1", 3, "2000-01-01T02:00:00Z", "2026-06-01T09:30:00Z"),
        arrival("L2", 1, "UA-2", "2026-06-01T08:00:00Z"),
    ])
    client.post("/events", json=arrival("L2", 1, "UA-2", "2026-06-01T07:20:00Z"))  # forged retry
    report = client.get("/races/R1/report").json()
    flags = {l["loft_id"]: [f["kind"] for f in l["flags"]] for l in report["lofts"]}
    assert flags == {"L1": ["power_cut_before_arrivals"], "L2": ["conflicting_duplicate"]}
    assert {b["ring"]: b["status"] for b in report["birds"]} == {"UA-1": "finished", "UA-2": "finished"}
