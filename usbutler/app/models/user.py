"""User model."""

import enum
from datetime import datetime
from typing import TYPE_CHECKING, List, Optional
from sqlalchemy import Boolean, String, Enum, false
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base

if TYPE_CHECKING:
    from app.models.identifier import Identifier
    from app.models.jingle import Jingle


class UserStatus(str, enum.Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    status: Mapped[UserStatus] = mapped_column(
        Enum(UserStatus), default=UserStatus.ACTIVE
    )
    api_token_hash: Mapped[Optional[str]] = mapped_column(
        String(64), nullable=True, default=None
    )
    api_allowed_sources: Mapped[Optional[str]] = mapped_column(
        String(500), nullable=True, default=None
    )
    mifare_rotation_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false()
    )
    jingle_cooldown_until: Mapped[datetime | None] = mapped_column()
    identifiers: Mapped[List["Identifier"]] = relationship(
        "Identifier", back_populates="user", cascade="all, delete-orphan"
    )
    jingles: Mapped[list["Jingle"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
