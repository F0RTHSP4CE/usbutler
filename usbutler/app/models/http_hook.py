"""Persistent HTTP hook configuration."""

from enum import StrEnum

from sqlalchemy import JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class HookTrigger(StrEnum):
    USER = "user"
    BUTTON = "button"
    BOTH = "both"


class HttpHook(Base):
    __tablename__ = "http_hooks"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    enabled: Mapped[bool]
    trigger: Mapped[str] = mapped_column(String(100))
    method: Mapped[str] = mapped_column(String(10))
    url_template: Mapped[str] = mapped_column(Text)
    headers: Mapped[dict[str, str]] = mapped_column(JSON)
    body_template: Mapped[str | None] = mapped_column(Text)
