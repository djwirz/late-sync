"""Records on `sensor.records` (spec 5.2): `actuation` (a puff) and `sync`."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter


class Actuation(BaseModel):
    """One puff, as the sensor recorded it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    type: Literal["actuation"] = "actuation"
    sensor_id: str = Field(min_length=1)
    seq: int = Field(ge=1)
    sensor_time: AwareDatetime

    def to_json(self) -> bytes:
        return self.model_dump_json().encode()

    @classmethod
    def from_json(cls, raw: bytes) -> "Actuation":
        return cls.model_validate_json(raw)


class Sync(BaseModel):
    """At `phone_time` the sensor had recorded exactly the puffs up to `last_seq` (ADR 0004)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    type: Literal["sync"] = "sync"
    sensor_id: str = Field(min_length=1)
    sync_id: str = Field(min_length=1)
    last_seq: int = Field(ge=0)
    sensor_time_at_sync: AwareDatetime
    phone_time: AwareDatetime

    def to_json(self) -> bytes:
        return self.model_dump_json().encode()


Record = Annotated[Actuation | Sync, Field(discriminator="type")]
_ADAPTER: TypeAdapter[Actuation | Sync] = TypeAdapter(Record)


def parse_record(raw: bytes) -> Actuation | Sync:
    """Raises `pydantic.ValidationError` (a `ValueError`) for anything that is not a good record."""
    return _ADAPTER.validate_json(raw)
