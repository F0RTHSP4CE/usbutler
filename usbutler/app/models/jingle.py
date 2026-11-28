"""A user's WAV door jingle in one of three slots."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, LargeBinary
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.user import User


class Jingle(Base):
    __tablename__ = "jingles"
    __table_args__ = (CheckConstraint("slot BETWEEN 1 AND 3", name="ck_jingles_slot"),)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    slot: Mapped[int] = mapped_column(primary_key=True)
    uploaded_at: Mapped[datetime] = mapped_column()
    duration_seconds: Mapped[float] = mapped_column()
    wav: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    user: Mapped["User"] = relationship(back_populates="jingles")


class JingleSettings(Base):
    __tablename__ = "jingle_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_jingle_settings_singleton"),
        CheckConstraint("volume BETWEEN 0 AND 100", name="ck_jingle_settings_volume"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    volume: Mapped[int] = mapped_column(server_default="100")
