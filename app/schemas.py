"""Event schemas (protocol from the brief, A1). Extra fields are ignored."""
from typing import Annotated, Literal, Union

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, PositiveFloat, TypeAdapter

NonEmpty = Annotated[str, Field(min_length=1, max_length=200)]


class _Event(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Entry(_Event):
    ring: NonEmpty
    loft_id: NonEmpty


class Race(_Event):
    type: Literal["race"]
    race_id: NonEmpty
    release_at: AwareDatetime
    entries: Annotated[list[Entry], Field(max_length=100_000)]
    distances_m: dict[NonEmpty, PositiveFloat]


class Arrival(_Event):
    type: Literal["arrival"]
    timer_id: NonEmpty
    seq: int
    race_id: NonEmpty
    ring: NonEmpty
    clock: AwareDatetime


class PowerOn(_Event):
    type: Literal["power_on"]
    timer_id: NonEmpty
    seq: int
    clock: AwareDatetime


class ClockCheck(_Event):
    type: Literal["clock_check"]
    timer_id: NonEmpty
    seq: int
    clock: AwareDatetime
    true_time: AwareDatetime


class RingReplaced(_Event):
    type: Literal["ring_replaced"]
    old_ring: NonEmpty
    new_ring: NonEmpty


Event = Annotated[Union[Race, Arrival, PowerOn, ClockCheck, RingReplaced], Field(discriminator="type")]
EventAdapter = TypeAdapter(Event)
