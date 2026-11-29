"""Store WAV jingles and manage a user's three upload slots."""

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.jingle import Jingle, JingleSettings
from app.schemas.jingle import JingleResponse
from app.services.user_service import lock_user
from app.utils.time import utcnow

SLOTS = (1, 2, 3)


class JingleService:
    def __init__(self, db: Session):
        self.db = db

    def get_volume(self) -> int:
        return self.db.execute(select(JingleSettings.volume)).scalar_one()

    def set_volume(self, volume: int) -> None:
        self.db.execute(update(JingleSettings).values(volume=volume))
        self.db.commit()

    def list_clips(self, user_id: int) -> list[Jingle]:
        return list(
            self.db.scalars(
                select(Jingle).where(Jingle.user_id == user_id).order_by(Jingle.slot)
            )
        )

    def list_clips_by_user(self) -> dict[int, list[Jingle]]:
        clips_by_user: dict[int, list[Jingle]] = {}
        for clip in self.db.scalars(select(Jingle).order_by(Jingle.user_id, Jingle.slot)):
            clips_by_user.setdefault(clip.user_id, []).append(clip)
        return clips_by_user

    def get(self, user_id: int, slot: int) -> Jingle | None:
        return self.db.get(Jingle, (user_id, slot))

    def save(
        self, user_id: int, slot: int | None, wav: bytes, duration_seconds: float
    ) -> JingleResponse | None:
        if not lock_user(self.db, user_id):
            return None
        clips = {clip.slot: clip for clip in self.list_clips(user_id)}
        if slot is None:
            slot = next((position for position in SLOTS if position not in clips), None)
            if slot is None:
                slot = min(
                    clips.values(), key=lambda clip: (clip.uploaded_at, clip.slot)
                ).slot

        clip = clips.get(slot)
        if clip is None:
            clip = Jingle(user_id=user_id, slot=slot)
            self.db.add(clip)
        clip.uploaded_at = utcnow()
        clip.wav = wav
        clip.duration_seconds = duration_seconds
        result = JingleResponse.model_validate(clip)
        self.db.commit()
        return result

    def delete(self, user_id: int, slot: int) -> bool:
        if not lock_user(self.db, user_id):
            return False
        clip = self.get(user_id, slot)
        if clip is None:
            return False
        self.db.delete(clip)
        self.db.commit()
        return True
