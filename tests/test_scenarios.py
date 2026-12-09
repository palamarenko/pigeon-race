"""Many generated races with all failures at once, checked against the generator's truth."""
import pytest

from app.domain import compute_race
from simulator.scenario import generate


@pytest.mark.parametrize("seed", range(300))
def test_generated_race_matches_truth(seed):
    s = generate(seed)
    assert compute_race(s.events, s.race_id).results() == s.expected, "\n".join(s.notes)
