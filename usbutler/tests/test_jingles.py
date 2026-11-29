"""Jingle uploads, playback, and eligibility through the door entry points."""

import io
import struct
import wave
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import app.dependencies as dependencies
from app.config import settings
from app.database import Base
from app.jingle_audio import MAX_UPLOAD_BYTES
from app.models.door import Door
from app.models.door_event import DoorEvent, DoorEventType
from app.models.jingle import JingleSettings
from app.models.user import User
from app.routers import doors_router, jingles_router, ui_router, users_router
from app.services import jingle_player
from app.services.api_token_service import generate_token, hash_token
from app.services.jingle_service import JingleService

ADMIN = {"X-API-Key": "test_admin_pw"}


@pytest.fixture
def system(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'jingles.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(dependencies, "SessionLocal", sessions)
    monkeypatch.setattr(dependencies.ServiceRegistry, "_instance", None)
    token = generate_token()
    with sessions.begin() as db:
        db.add_all(
            [
                User(id=1, username="alice", api_token_hash=hash_token(token)),
                User(id=2, username="bob"),
                Door(id=1, name="Main", gpio_pin=17),
                Door(id=2, name="Side", gpio_pin=18),
                Door(id=3, name="Gate", gpio_pin=19),
                JingleSettings(id=1),
            ]
        )

    app = FastAPI()
    for router in (doors_router, jingles_router, users_router):
        app.include_router(router, prefix="/api")
    app.include_router(ui_router)
    with TestClient(app) as client:
        yield client, sessions, {"X-API-Key": token}
    engine.dispose()


def source_wav(
    frames: int, *, rate: int = 48_000, samples: tuple[int, ...] = (12_000,)
) -> bytes:
    output = io.BytesIO()
    channels = len(samples)
    with wave.open(output, "wb") as clip:
        clip.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
        clip.writeframes(struct.pack(f"<{channels}h", *samples) * frames)
    return output.getvalue()


def test_jingle_management_page_requires_admin_session(system, monkeypatch):
    client, sessions, alice = system
    page_url = "/jingles"
    user_url = f"{page_url}?user_id=2"
    old_url = "/users/2/jingles"
    for url in (page_url, user_url, old_url):
        response = client.get(url, headers=alice, follow_redirects=False)
        assert response.status_code == 302 and response.headers["location"] == "/login"

    with sessions() as db:
        jingles = JingleService(db)
        jingles.save(1, 3, source_wav(4_800), 0.1)
        jingles.save(2, 1, source_wav(9_600), 0.2)
        db.add(User(id=3, username="charlie"))
        db.commit()

    client.cookies.set("api_key", ADMIN["X-API-Key"])
    users_page = client.get("/").text
    assert f'href="{page_url}"' in users_page
    assert f'href="{old_url}"' not in users_page
    response = client.get(page_url)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert 'id="jingle-users-table"' in response.text
    assert 'data-upload-limit="10000000"' in response.text
    assert "Uncompressed PCM WAV up to 15 seconds" in response.text
    for user_id, username, summary in (
        (1, "alice", "Jingle 3 · 0.10 s"),
        (2, "bob", "Jingle 1 · 0.20 s"),
        (3, "charlie", "No jingles uploaded."),
    ):
        row = response.text.split(f'<tr data-user-id="{user_id}"', 1)[1].split("</tr>", 1)[0]
        assert summary in row and f'aria-label="Upload WAV for {username}"' in row
        if user_id != 3:
            for action in ("listen", "replace", "delete"):
                assert f'data-action="{action}"' in row

    response = client.get(user_url)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert 'data-user-id="1" data-username="alice"' in response.text
    assert 'data-user-id="2" data-username="bob" id="jingle-editor"' in response.text
    assert client.get(f"{page_url}?user_id=999").status_code == 404
    assert client.get(old_url, follow_redirects=False).headers["location"] == (
        f"{user_url}#jingle-editor"
    )

    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "")
    assert f'href="{page_url}"' not in client.get("/").text
    assert client.get(page_url).status_code == 503


def test_cross_user_upload_fade_and_replace(system):
    client, _, alice = system
    url = "/api/users/2/jingles"
    short = source_wav(4800)

    assert client.post(url, content=short).status_code == 401
    assert client.get(url, headers=alice).json() == []
    for slot in (1, 2, 3):
        response = client.post(url, content=short, headers=alice)
        assert response.status_code == 201 and response.json()["slot"] == slot

    previous = client.get(f"{url}/1", headers=alice).content
    assert client.post(url, content=b"not audio", headers=alice).status_code == 415
    assert (
        client.put(f"{url}/1", content=b"not audio", headers=alice).status_code == 415
    )
    assert client.get(f"{url}/1", headers=alice).content == previous
    response = client.post(url, content=source_wav(15 * 48_000 + 1), headers=alice)
    assert response.status_code == 422
    assert response.json()["detail"] == "Jingles must be 15 seconds or shorter"
    assert client.get(f"{url}/1", headers=alice).content == previous

    frames = (MAX_UPLOAD_BYTES - 44) // 4
    exact_cap = source_wav(frames, rate=192_000, samples=(12_000, -8_000))
    assert len(exact_cap) == MAX_UPLOAD_BYTES
    assert client.post(url, content=exact_cap + b"x", headers=alice).status_code == 413
    assert (
        client.post(url, content=iter((exact_cap, b"x")), headers=alice).status_code
        == 413
    )
    response = client.post(f"{url}?fade=false", content=exact_cap, headers=alice)
    assert response.status_code == 201
    assert response.json()["slot"] == 1
    assert response.json()["duration_seconds"] == frames / 192_000
    assert [item["slot"] for item in client.get(url, headers=alice).json()] == [1, 2, 3]

    response = client.get(f"{url}/1", headers=alice)
    assert response.headers["content-type"] == "audio/wav"
    assert response.content == exact_cap

    response = client.put(f"{url}/2", content=short, headers=alice)
    assert response.status_code == 200 and response.json()["duration_seconds"] == 0.1
    assert client.delete(f"{url}/3", headers=alice).status_code == 204
    assert client.get(f"{url}/3", headers=alice).status_code == 404
    assert client.delete("/api/users/2", headers=ADMIN).status_code == 204
    assert client.get(f"{url}/2", headers=alice).status_code == 404


@pytest.mark.parametrize(("duration", "fade_seconds"), [(5, 1), (10, 3), (15, 5)])
def test_uploaded_wav_fade_scales_with_duration(system, duration, fade_seconds):
    client, _, alice = system
    url = "/api/users/2/jingles"
    rate = 8_000
    wav = source_wav(duration * rate, rate=rate)

    response = client.post(url, content=wav, headers=alice)
    assert response.status_code == 201
    assert response.json()["duration_seconds"] == duration
    stored = client.get(f"{url}/1", headers=alice).content
    fade_start = len(wav) - fade_seconds * rate * 2
    assert len(stored) == len(wav) and stored[:fade_start] == wav[:fade_start]
    midpoint = fade_start + fade_seconds * rate
    assert struct.unpack_from("<h", stored, midpoint)[0] == pytest.approx(6_000, abs=1)
    assert stored[-2:] == b"\0\0"


def test_upload_fades_original_stereo_wav_and_preserves_metadata(system):
    client, _, alice = system
    url = "/api/users/2/jingles"
    samples = (12_000, -8_000)
    original = source_wav(44_100, rate=44_100, samples=samples)
    metadata = b"JUNK\x03\x00\x00\x00abc\x00"
    wav = original[:4] + struct.pack("<I", len(original) + len(metadata) - 8)
    wav += original[8:12] + metadata + original[12:]

    assert client.post(url, content=wav[:-1], headers=alice).status_code == 415
    compressed = original[:20] + b"\x11\x00" + original[22:]
    assert client.post(url, content=compressed, headers=alice).status_code == 415

    response = client.post(
        url, content=wav, headers={**alice, "Content-Type": "audio/x-wav"}
    )
    assert response.status_code == 201 and response.json()["duration_seconds"] == 1
    stored = client.get(f"{url}/1", headers=alice).content
    fade_start = len(wav) - 8_820 * 4
    assert len(stored) == len(wav) and stored[:fade_start] == wav[:fade_start]
    middle = len(stored) - 4_410 * 4
    left, right = struct.unpack_from("<hh", stored, middle)
    assert (left, right) == pytest.approx((6_000, -4_000), abs=1)
    assert stored[-4:] == b"\0\0\0\0"


@pytest.mark.parametrize(("method", "slot_path"), [("POST", ""), ("PUT", "/1")])
def test_preprocessed_wav_is_validated_and_stored_without_a_second_fade(
    system, method, slot_path
):
    client, _, alice = system
    url = "/api/users/2/jingles"
    wav = source_wav(44_100, rate=44_100, samples=(12_000, -8_000))

    response = client.request(
        method, f"{url}{slot_path}?fade=false", content=wav, headers=alice
    )
    assert response.status_code == (201 if method == "POST" else 200)
    assert response.json()["duration_seconds"] == 1
    assert client.get(f"{url}/1", headers=alice).content == wav

    response = client.request(
        method, f"{url}{slot_path}?fade=false", content=b"not WAV", headers=alice
    )
    assert response.status_code == 415
    assert client.get(f"{url}/1", headers=alice).content == wav

    response = client.request(
        method,
        f"{url}{slot_path}?fade=false",
        content=source_wav(15 * 44_100 + 1, rate=44_100),
        headers=alice,
    )
    assert response.status_code == 422
    assert client.get(f"{url}/1", headers=alice).content == wav


def test_pipewire_plays_uploaded_wav_at_its_original_rate_and_duration(monkeypatch):
    wav = source_wav(44_100 * 11, rate=44_100, samples=(12_000, -8_000))
    run = Mock()
    monkeypatch.setattr(settings, "JINGLE_AUDIO_BACKEND", "pipewire")
    monkeypatch.setattr(jingle_player.subprocess, "run", run)

    jingle_player.play_wav(wav)

    run.assert_called_once_with(
        [
            "pw-play",
            "--raw",
            "--rate",
            "44100",
            "--channels",
            "2",
            "--format",
            "s16",
            "--volume",
            "1.0",
            "-",
        ],
        input=wav[44:],
        check=True,
        timeout=15,
    )


@pytest.mark.parametrize("backend", ["alsa", "pipewire"])
def test_jingle_volume_controls_playback_without_changing_the_clip(
    system, monkeypatch, backend
):
    client, sessions, alice = system
    url = "/api/doors/jingles/volume"
    client.cookies.set("api_key", ADMIN["X-API-Key"])
    assert ">100%</output>" in client.get("/doors").text
    assert client.put(url, json={"volume": 25}, headers=alice).status_code == 403
    assert client.put(url, json={"volume": 101}, headers=ADMIN).status_code == 422

    wav = source_wav(4_800, samples=(12_000, -8_000))
    with sessions() as db:
        JingleService(db).save(2, None, wav, 0.1)

    monkeypatch.setattr(settings, "JINGLE_AUDIO_BACKEND", backend)
    run = Mock()
    monkeypatch.setattr(jingle_player.subprocess, "run", run)
    player = jingle_player.JinglePlayer(sessions)
    monkeypatch.setattr(player._executor, "submit", lambda fn, *args: fn(*args))

    assert client.put(url, json={"volume": 0}, headers=ADMIN).status_code == 204
    player.queue(2, None)
    run.assert_not_called()

    assert client.put(url, json={"volume": 25}, headers=ADMIN).status_code == 204
    assert ">25%</output>" in client.get("/doors").text
    player.queue(2, None)
    run.assert_called_once()
    audio = run.call_args.kwargs["input"]
    command = run.call_args.args[0]
    if backend == "alsa":
        assert "--start-delay=1" in command
        assert audio[:44] == wav[:44]
        assert audio[44:] == struct.pack("<hh", 3_000, -2_000) * 4_800
    else:
        assert command[command.index("--volume") + 1] == "0.25"
        assert audio == wav[44:]
    assert client.get("/api/users/2/jingles/1", headers=alice).content == wav


def test_door_selection_and_delegated_opening_limit(system, monkeypatch):
    client, sessions, alice = system
    with sessions() as db:
        jingles = JingleService(db)
        jingles.save(1, None, b"alice", 1)
        jingles.save(2, None, b"bob", 1)

    control = dependencies.get_registry().door_control_service
    control._gpio_available = False

    def simulate_gpio(door, on_unlock):
        if door.id == 3:
            return False
        on_unlock()
        return True

    monkeypatch.setattr(control, "_simulate_gpio", simulate_gpio)
    monkeypatch.setattr(control, "_queue_hooks", lambda *args: None)
    monkeypatch.setattr(control, "_persist_event_async", lambda *args: None)
    played = []
    monkeypatch.setattr(
        jingle_player, "play_wav", lambda wav, *, volume: played.append(wav)
    )
    monkeypatch.setattr(
        control._jingle_player._executor, "submit", lambda fn, *args: fn(*args)
    )

    def open_api(door, headers=alice, **body):
        return client.post(
            f"/api/doors/{door}/open", json=body, headers=headers
        ).json()["success"]

    assert open_api(1)
    assert played == []
    assert (
        client.put(
            "/api/doors/1/jingles", json={"enabled": True}, headers=alice
        ).status_code
        == 403
    )
    for door in (1, 2, 3):
        assert client.put(
            f"/api/doors/{door}/jingles", json={"enabled": True}, headers=ADMIN
        ).json()["jingle_enabled"]
    client.cookies.set("api_key", ADMIN["X-API-Key"])
    assert 'aria-label="Play jingles at Main"' in client.get("/doors").text

    assert not open_api(3)
    assert open_api(1, ADMIN)
    assert open_api(1, on_behalf_of="unknown")
    assert played == []
    assert open_api(1, on_behalf_of="bob")
    assert open_api(2, on_behalf_of="bob")
    assert played == [b"bob"]

    with sessions() as db:
        main = db.get(Door, 1)
        control._doors[main.gpio_pin] = main
        control._handle_button_edge(main.gpio_pin)
        assert played == [b"bob"]
        assert control.open_door_blocking(main, "alice", DoorEventType.CARD, 1)
        audit = db.scalars(
            select(DoorEvent).where(DoorEvent.on_behalf_of == "bob")
        ).first()
        assert audit.user_id == 1 and audit.username == "alice"
    assert played == [b"bob", b"alice"]


def test_admin_can_reset_all_jingle_cooldowns(system, monkeypatch):
    client, sessions, alice = system
    url = "/api/doors/jingles/reset-cooldowns"
    now = datetime(2026, 8, 1, 23)
    clips = {1: b"alice", 2: b"bob"}
    with sessions() as db:
        for user_id, clip in clips.items():
            JingleService(db).save(user_id, None, clip, 1)

    player = jingle_player.JinglePlayer(sessions)
    for user_id, clip in clips.items():
        assert player._claim_clip(user_id, None, now) == clip

    assert client.post(url).status_code == 401
    assert client.post(url, headers=alice).status_code == 403
    for user_id in clips:
        assert player._claim_clip(user_id, None, now) is None

    client.cookies.set("api_key", ADMIN["X-API-Key"])
    assert 'id="resetJingleCooldownsBtn"' in client.get("/doors").text
    assert client.post(url, headers=ADMIN).status_code == 204
    assert client.post(url, headers=ADMIN).status_code == 204
    for user_id, clip in clips.items():
        assert player._claim_clip(user_id, None, now) == clip
        assert player._claim_clip(user_id, None, now) is None

    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "")
    assert 'id="resetJingleCooldownsBtn"' not in client.get("/doors").text


def test_concurrent_claims_persist_for_twelve_hours(system):
    _, sessions, _ = system
    with sessions() as db:
        JingleService(db).save(1, None, b"clip", 1)

    now = datetime(2026, 8, 1, 23)
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(
            executor.map(
                lambda _: jingle_player.JinglePlayer(sessions)._claim_clip(
                    1, None, now
                ),
                range(8),
            )
        )
    assert results.count(b"clip") == 1
    player = jingle_player.JinglePlayer(sessions)
    assert player._claim_clip(1, None, datetime(2026, 8, 2)) is None
    expiry = now + timedelta(hours=12)
    assert player._claim_clip(1, None, expiry - timedelta(microseconds=1)) is None
    assert player._claim_clip(1, None, expiry) == b"clip"
    assert player._claim_clip(1, None, expiry + timedelta(hours=1)) is None
