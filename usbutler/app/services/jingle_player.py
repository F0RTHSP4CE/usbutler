"""Best-effort background playback through the Pi's default output."""

import logging
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from datetime import date, datetime
from threading import Lock
from typing import Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.jingle_audio import apply_volume, parse_pcm_wav
from app.models.jingle import Jingle
from app.models.user import User
from app.services.jingle_service import JingleService

logger = logging.getLogger(__name__)


class JinglePlayer:
    def __init__(self, session_factory: Callable[[], AbstractContextManager[Session]]):
        self._session_factory = session_factory
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="jingle")
        self._busy = Lock()
        try:
            self._timezone = ZoneInfo(settings.JINGLE_TIMEZONE)
        except (ZoneInfoNotFoundError, ValueError):
            logger.warning("Invalid JINGLE_TIMEZONE. Using UTC for jingles")
            self._timezone = ZoneInfo("UTC")

    def queue(self, user_id: int | None, username: str | None) -> None:
        if user_id is None and not username:
            return
        if not self._busy.acquire(blocking=False):
            return
        try:
            day = datetime.now(self._timezone).date()
            self._executor.submit(self._play_for_user, user_id, username, day)
        except RuntimeError:
            self._busy.release()
            logger.warning("Could not queue jingle playback")

    def _play_for_user(
        self, user_id: int | None, username: str | None, day: date
    ) -> None:
        try:
            with self._session_factory() as db:
                volume = JingleService(db).get_volume()
            if volume == 0:
                return
            wav = self._claim_clip(user_id, username, day)
            if wav is not None:
                play_wav(wav, volume=volume)
        except Exception:
            logger.exception("Jingle playback failed")
        finally:
            self._busy.release()

    def _claim_clip(
        self, user_id: int | None, username: str | None, day: date
    ) -> bytes | None:
        with self._session_factory() as db:
            eligible = or_(User.last_jingle_day.is_(None), User.last_jingle_day < day)
            identity = User.username == username if username else User.id == user_id
            clip = db.execute(
                select(Jingle.user_id, Jingle.wav)
                .join(User)
                .where(identity, eligible)
                .order_by(func.random())
                .limit(1)
            ).first()
            if clip is None:
                return None
            claim = db.execute(
                update(User)
                .where(User.id == clip.user_id, eligible)
                .values(last_jingle_day=day)
            )
            if claim.rowcount != 1:
                return None
            db.commit()
            return clip.wav


def play_wav(wav: bytes, *, volume: int = 100) -> None:
    pcm = parse_pcm_wav(wav)
    if settings.JINGLE_AUDIO_BACKEND == "pipewire":
        command = [
            "pw-play",
            "--raw",
            "--rate",
            str(pcm.sample_rate),
            "--channels",
            str(pcm.channels),
            "--format",
            ("u8", "s16", "s24", "s32")[pcm.sample_width - 1],
            "--volume",
            str(volume / 100),
            "-",
        ]
        audio = wav[pcm.data_start : pcm.data_end]
    elif settings.JINGLE_AUDIO_BACKEND == "alsa":
        command = ["aplay", "-q", "-D", "default", "--start-delay=1", "-t", "wav", "-"]
        audio = apply_volume(wav, pcm, volume)
    else:
        raise ValueError(
            f"Unknown JINGLE_AUDIO_BACKEND: {settings.JINGLE_AUDIO_BACKEND}"
        )

    subprocess.run(command, input=audio, check=True, timeout=pcm.duration + 4)
