"""Jingle metadata for API clients."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class JingleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    slot: int
    uploaded_at: datetime
    duration_seconds: float
