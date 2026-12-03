"""Records on `sensor.records` (spec 5.2). Slice 1 has only `actuation`."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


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
