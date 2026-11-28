"""Jingle metadata for API clients."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class JingleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    slot: int
    uploaded_at: datetime
    duration_seconds: float


class JingleVolumeUpdate(BaseModel):
    volume: int = Field(ge=0, le=100, strict=True)
