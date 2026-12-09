"""One test per failure the club's timers can produce. Ids refer to ASSUMPTIONS.md."""
import random

from app.domain import compute_race

RELEASE = "2026-06-01T07:00:00Z"


def race(race_id="R1", entries=None, distances=None, release=RELEASE):
    entries = entries or [("UA-1", "L1"), ("UA-2", "L2")]
    return {
        "type": "race", "race_id": race_id, "release_at": release,
        "entries": [{"ring": r, "loft_id": l} for r, l in entries],
        "distances_m": distances or {"L1": 60000, "L2": 90000},
    }


def arrival(timer, seq, ring, clock, race_id="R1"):
    return {"type": "arrival", "timer_id": timer, "seq": seq, "race_id": race_id,
            "ring": ring, "clock": clock}


def power_on(timer, seq, clock):
    return {"type": "power_on", "timer_id": timer, "seq": seq, "clock": clock}


def check(timer, seq, clock, true_time):
    return {"type": "clock_check", "timer_id": timer, "seq": seq, "clock": clock,
            "true_time": true_time}


def replaced(old, new):
    return {"type": "ring_replaced", "old_ring": old, "new_ring": new}


def results(events, race_id="R1"):
    outcome = compute_race(events, race_id)
    return None if outcome is None else outcome.results()


def statuses(events, race_id="R1"):
    return {b.ring: b.status for b in compute_race(events, race_id).birds}


BASIC = [
    race(),
    arrival("L1", 1, "UA-1", "2026-06-01T08:00:00Z"),  # 60 km in 60 min -> 1000
    arrival("L2", 1, "UA-2", "2026-06-01T08:00:00Z"),  # 90 km in 60 min -> 1500
]


def test_speed_and_order():
    assert results(BASIC) == [
        {"ring": "UA-2", "speed_m_per_min": 1500.0},
        {"ring": "UA-1", "speed_m_per_min": 1000.0},
    ]


def test_rounding_half_up():  # A5
    events = [race(distances={"L1": 1000.25, "L2": 1}),
              arrival("L1", 1, "UA-1", "2026-06-01T07:01:00Z")]
    assert results(events) == [{"ring": "UA-1", "speed_m_per_min": 1000.25}]
    events = [race(distances={"L1": 1000.005, "L2": 1}),
              arrival("L1", 1, "UA-1", "2026-06-01T07:01:00Z")]
    assert results(events) == [{"ring": "UA-1", "speed_m_per_min": 1000.01}]


def test_tie_sorted_by_ring():  # A5
    events = [race(distances={"L1": 60000, "L2": 60000}),
              arrival("L2", 1, "UA-2", "2026-06-01T08:00:00Z"),
              arrival("L1", 1, "UA-1", "2026-06-01T08:00:00Z")]
    assert [r["ring"] for r in results(events)] == ["UA-1", "UA-2"]


def test_unknown_race():  # A4
    assert results(BASIC, "nope") is None


def test_no_finishers_is_empty_list():  # A4
    assert results([race()]) == []


def test_duplicates_do_not_change_anything():  # A3
    assert results(BASIC + BASIC + BASIC[::-1]) == results(BASIC)


def test_conflicting_duplicate_keeps_first():  # A3
    forged = arrival("L1", 1, "UA-1", "2026-06-01T07:30:00Z")
    outcome = compute_race(BASIC + [forged], "R1")
    assert outcome.results() == results(BASIC)
    assert outcome.conflicts == [("timer", "L1", 1)]


def test_any_order_gives_same_result():
    events = BASIC + [
        power_on("L1", 2, "2000-01-01T00:00:00Z"),
        check("L1", 3, "2000-01-01T01:00:00Z", "2026-06-01T09:00:00Z"),
    ]
    expected = results(events)
    rng = random.Random(1)
    for _ in range(50):
        shuffled = events[:]
        rng.shuffle(shuffled)
        assert results(shuffled) == expected


def test_race_event_after_arrivals():
    assert results(BASIC[1:] + BASIC[:1]) == results(BASIC)


def test_entries_before_release_and_repeats():  # A11
    events = [
        race(),
        arrival("L1", 1, "UA-1", "2026-06-01T06:00:00Z"),  # before release
        arrival("L1", 2, "UA-1", "2026-06-01T08:00:00Z"),  # first after release
        arrival("L1", 3, "UA-1", "2026-06-01T08:05:00Z"),  # repeat
    ]
    assert results(events) == [{"ring": "UA-1", "speed_m_per_min": 1000.0}]


def test_entry_exactly_at_release_ignored():  # A12
    events = [race(), arrival("L1", 1, "UA-1", RELEASE),
              arrival("L1", 2, "UA-1", "2026-06-01T08:00:00Z")]
    assert results(events) == [{"ring": "UA-1", "speed_m_per_min": 1000.0}]


def test_unregistered_bird_ignored():  # A8
    events = BASIC + [arrival("L1", 2, "UA-999", "2026-06-01T07:10:00Z")]
    assert results(events) == results(BASIC)


def test_entry_into_foreign_loft_ignored():  # A7
    events = [
        race(),
        arrival("L2", 1, "UA-1", "2026-06-01T07:30:00Z"),  # visits L2 first
        arrival("L1", 1, "UA-1", "2026-06-01T08:00:00Z"),
    ]
    assert results(events) == [{"ring": "UA-1", "speed_m_per_min": 1000.0}]


def test_arrival_of_other_race_ignored():  # A16
    events = [race(), arrival("L1", 1, "UA-1", "2026-06-01T07:10:00Z", race_id="R0"),
              arrival("L1", 2, "UA-1", "2026-06-01T08:00:00Z")]
    assert results(events) == [{"ring": "UA-1", "speed_m_per_min": 1000.0}]


def test_power_cut_corrected_by_later_check():  # A9
    events = [
        race(),
        power_on("L1", 1, "2000-01-01T00:00:00Z"),       # clock reset at 07:30 true
        arrival("L1", 2, "UA-1", "2000-01-01T00:30:00Z"),  # = 08:00 true
        check("L1", 3, "2000-01-01T02:00:00Z", "2026-06-01T09:30:00Z"),
    ]
    assert results(events) == [{"ring": "UA-1", "speed_m_per_min": 1000.0}]


def test_power_cut_without_check_is_pending_until_check_arrives():  # A10
    events = [race(), power_on("L1", 1, "2000-01-01T00:00:00Z"),
              arrival("L1", 2, "UA-1", "2000-01-01T00:30:00Z")]
    assert results(events) == []
    assert statuses(events)["UA-1"] == "pending"
    late = check("L1", 3, "2000-01-01T02:00:00Z", "2026-06-01T09:30:00Z")
    assert results(events + [late]) == [{"ring": "UA-1", "speed_m_per_min": 1000.0}]


def test_unknown_time_entry_proven_before_release():  # A11
    events = [
        race(),
        power_on("L1", 1, "2000-01-01T00:00:00Z"),
        arrival("L1", 2, "UA-1", "2000-01-01T00:10:00Z"),  # segment never checked
        power_on("L1", 3, "2000-01-01T00:00:00Z"),
        check("L1", 4, "2000-01-01T00:05:00Z", "2026-06-01T06:50:00Z"),  # before release
        arrival("L1", 5, "UA-1", "2000-01-01T01:15:00Z"),  # = 08:00 true
    ]
    assert results(events) == [{"ring": "UA-1", "speed_m_per_min": 1000.0}]


def test_unknown_time_entry_that_may_be_first_blocks_result():  # A11
    events = [
        race(),
        power_on("L1", 1, "2000-01-01T00:00:00Z"),
        arrival("L1", 2, "UA-1", "2000-01-01T00:10:00Z"),  # unknown, maybe after release
        power_on("L1", 3, "2000-01-01T00:00:00Z"),
        check("L1", 4, "2000-01-01T00:05:00Z", "2026-06-01T08:50:00Z"),
        arrival("L1", 5, "UA-1", "2000-01-01T00:10:00Z"),
    ]
    assert statuses(events)["UA-1"] == "pending"


def test_several_power_cuts_each_with_own_offset():  # A9
    events = [
        race(entries=[("UA-1", "L1"), ("UA-3", "L1")], distances={"L1": 60000}),
        power_on("L1", 1, "2000-01-01T00:00:00Z"),
        arrival("L1", 2, "UA-1", "2000-01-01T00:30:00Z"),
        check("L1", 3, "2000-01-01T00:40:00Z", "2026-06-01T08:10:00Z"),  # offset: +07:30
        power_on("L1", 4, "2010-01-01T00:00:00Z"),
        arrival("L1", 5, "UA-3", "2010-01-01T00:20:00Z"),
        check("L1", 6, "2010-01-01T00:30:00Z", "2026-06-01T09:10:00Z"),  # offset: +08:40
    ]
    assert results(events) == [
        {"ring": "UA-1", "speed_m_per_min": 1000.0},  # 08:00
        {"ring": "UA-3", "speed_m_per_min": 500.0},   # 09:00
    ]


def test_clock_check_without_power_cut_is_flagged():  # A13
    events = BASIC + [check("L1", 2, "2026-06-01T08:10:00Z", "2026-06-01T08:00:00Z")]
    outcome = compute_race(events, "R1")
    assert outcome.results() == results(BASIC)
    assert outcome.clocks["L1"].anomalies[0]["kind"] == "clock_mismatch"


def test_ring_replaced_chain_and_late():  # A14
    entry_only = [race(), arrival("L1", 1, "UA-1c", "2026-06-01T08:00:00Z")]
    assert results(entry_only) == []
    events = entry_only + [replaced("UA-1b", "UA-1c"), replaced("UA-1", "UA-1b")]
    assert results(events) == [{"ring": "UA-1", "speed_m_per_min": 1000.0}]


def test_ring_claimed_by_two_birds_counts_for_none():  # A15
    events = [race(entries=[("UA-1", "L1"), ("UA-2", "L1")], distances={"L1": 60000}),
              replaced("UA-1", "UA-X"), replaced("UA-2", "UA-X"),
              arrival("L1", 1, "UA-X", "2026-06-01T08:00:00Z")]
    outcome = compute_race(events, "R1")
    assert outcome.results() == []
    assert outcome.ring_conflicts == {"UA-X"}


def test_timer_ids_that_are_not_loft_ids_are_inferred():  # A6
    events = [
        race(),
        arrival("T-a", 1, "UA-1", "2026-06-01T06:00:00Z"),
        arrival("T-a", 2, "UA-1", "2026-06-01T08:00:00Z"),
        arrival("T-b", 1, "UA-2", "2026-06-01T08:00:00Z"),
        arrival("T-b", 2, "UA-1", "2026-06-01T07:30:00Z"),  # visits L2, outvoted
        arrival("T-b", 3, "UA-2", "2026-06-01T08:05:00Z"),
    ]
    assert results(events) == [
        {"ring": "UA-2", "speed_m_per_min": 1500.0},
        {"ring": "UA-1", "speed_m_per_min": 1000.0},
    ]


def test_timer_with_one_visitor_and_one_own_bird():  # A6: found by the generator, seed 149
    events = [
        race(),
        arrival("T-a", 1, "UA-2", "2026-06-01T07:30:00Z"),  # neighbour visits first
        arrival("T-a", 2, "UA-1", "2026-06-01T08:00:00Z"),  # 1:1 tie inside T-a
        arrival("T-b", 1, "UA-2", "2026-06-01T06:00:00Z"),
        arrival("T-b", 2, "UA-2", "2026-06-01T08:00:00Z"),  # T-b clearly owns L2
    ]
    assert compute_race(events, "R1").timer_loft == {"T-a": "L1", "T-b": "L2"}


def test_unbreakable_tie_leaves_timer_unmapped():  # A6
    events = [race(),
              arrival("T-a", 1, "UA-1", "2026-06-01T08:00:00Z"),
              arrival("T-a", 2, "UA-2", "2026-06-01T08:00:00Z")]
    assert compute_race(events, "R1").timer_loft == {}


def test_missing_distance_is_not_a_result():
    events = [race(distances={"L2": 90000}), arrival("L1", 1, "UA-1", "2026-06-01T08:00:00Z")]
    assert results(events) == []
    assert statuses(events)["UA-1"] == "no_distance"
