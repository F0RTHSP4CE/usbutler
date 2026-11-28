"""HTTP hook administration, rendering, and door event delivery."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from threading import Event
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.dependencies as dependencies
from app.config import settings
from app.database import Base
from app.models.door import Door
from app.models.door_event import DoorEventType
from app.models.user import User
from app.routers.doors import router as doors_router
from app.routers.hooks import router as hooks_router
from app.routers.ui import router as ui_router
from app.schemas.http_hook import HttpHookConfig
from app.services import http_hook_service
from app.services.api_token_service import generate_token, hash_token
from app.utils.hook_templates import HookEvent, render_text

ADMIN = {"X-API-Key": "test_admin_pw"}
HOOK = {"name": "Display", "url_template": "http://display.local/events"}


@pytest.fixture
def app_and_sessions(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'hooks.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr(dependencies, "SessionLocal", sessions)
    monkeypatch.setattr(dependencies.ServiceRegistry, "_instance", None)

    app = FastAPI()
    app.include_router(hooks_router, prefix="/api")
    app.include_router(doors_router, prefix="/api")
    app.include_router(ui_router)
    with TestClient(app) as client:
        yield client, sessions
    engine.dispose()


def add_user(sessions):
    token = generate_token()
    with sessions.begin() as db:
        user = User(username="alice", api_token_hash=hash_token(token))
        db.add(user)
        db.flush()
        return user.id, {"X-API-Key": token}


def add_door(sessions):
    with sessions.begin() as db:
        door = Door(name="Front", gpio_pin=17, open_hold_time=0)
        db.add(door)
        db.flush()
        return door.id


class InlineExecutor:
    def submit(self, function, *args):
        function(*args)


def test_admin_can_manage_hooks_and_personal_token_cannot(
    app_and_sessions, monkeypatch
):
    client, sessions = app_and_sessions
    _, user_auth = add_user(sessions)
    assert client.get("/api/hooks").status_code == 401
    assert client.get("/hooks", follow_redirects=False).status_code == 302
    assert client.get("/api/hooks", headers=ADMIN).json() == []

    data = {**HOOK, "headers": {"Authorization": "Bearer sample"}, "trigger": "user"}
    result = client.post("/api/hooks", headers=ADMIN, json=data)
    assert result.status_code == 201
    assert result.headers["cache-control"] == "no-store"
    config = result.json()
    assert config == {
        **data,
        "id": config["id"],
        "method": "POST",
        "enabled": True,
        "body_template": None,
    }
    item = f"/api/hooks/{config['id']}"

    for method, path in [
        ("GET", "/api/hooks"),
        ("POST", "/api/hooks"),
        ("PUT", item),
        ("DELETE", item),
    ]:
        res = client.request(method, path, headers=user_auth, json=data)
        assert res.status_code == 403

    res = client.put(
        item, headers=ADMIN, json={**data, "enabled": False, "trigger": "button"}
    )
    assert res.status_code == 200
    assert client.get("/api/hooks", headers=ADMIN).json() == [res.json()]

    client.cookies.set("api_key", ADMIN["X-API-Key"])
    page = client.get("/hooks")
    assert page.status_code == 200 and "Add hook" in page.text
    assert "Bearer sample" not in page.text
    assert page.headers["cache-control"] == "no-store"

    assert client.delete(item, headers=ADMIN).status_code == 204
    assert client.delete(item, headers=ADMIN).status_code == 404
    assert client.put(item, headers=ADMIN, json=data).status_code == 404
    assert client.get("/api/hooks", headers=ADMIN).json() == []
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "")
    assert client.get("/hooks").status_code == 503
    assert client.get("/api/hooks", headers=user_auth).status_code == 403


@pytest.mark.parametrize(
    "changes",
    [
        {"trigger": "api"},
        {"method": "CONNECT"},
        {"url_template": "file:///etc/example"},
        {"url_template": "https://{{ door_name }}/webhook"},
        {"url_template": "https://example.org{{ door_name }}"},
        {"url_template": "https://example.org:{{ gpio_pin }}/"},
        {"url_template": "https://invalid.example:99999/path"},
        {"url_template": "https://credentials@example.org/path"},
        {"headers": {"Bad Header": "value"}},
        {"headers": {"Content-Length": "1"}},
        {"headers": {"X-Example": "value\nmore"}},
        {"headers": {"X-Example": "{{ unknown }}"}},
        {"body_template": "{% if username %}unclosed"},
        {"body_template": "{% if username %}ok{% else %}{{ typo }}{% endif %}"},
        {"body_template": "{{ door_name.upper() }}"},
        {"body_template": "{{ door_name | unknown }}"},
    ],
)
def test_invalid_config_is_rejected(changes):
    with pytest.raises(ValidationError):
        HttpHookConfig(**(HOOK | changes))


@pytest.mark.parametrize(
    ("event_type", "username", "path_names"),
    [
        (DoorEventType.CARD, 'Ali"ce / 字', {"user", "both"}),
        (DoorEventType.API, "admin", {"user", "both"}),
        (DoorEventType.BUTTON, None, {"button", "both"}),
    ],
)
def test_matching_hooks_render_custom_requests(
    app_and_sessions, monkeypatch, event_type, username, path_names
):
    client, sessions = app_and_sessions
    monkeypatch.setattr(http_hook_service, "_send_executor", InlineExecutor())
    calls = {}

    @contextmanager
    def send(method, url, **options):
        key = urlsplit(url).path.rsplit("/", 1)[1]
        calls[key] = (method, url, options)
        yield SimpleNamespace(status_code=204)

    monkeypatch.setattr(http_hook_service.requests, "request", send)
    for hook_name, trigger, enabled in [
        ("user", "user", True),
        ("button", "button", True),
        ("both", "both", True),
        ("disabled", "both", False),
    ]:
        url = "http://display.local/" + hook_name
        url += "?name={{ door_name | urlencode }}&source={{ event_type }}"
        response = client.post(
            "/api/hooks",
            headers=ADMIN,
            json={
                "name": hook_name,
                "trigger": trigger,
                "enabled": enabled,
                "method": "PATCH",
                "url_template": url,
                "headers": {
                    "X-Pin": "{{ gpio_pin }}",
                    "Content-Type": "application/json",
                },
                "body_template": (
                    "{% if event_type == 'button' %}{{ {'button': true, 'username': username} | tojson }}"
                    "{% elif on_behalf_of is none %}{{ {'username': username} | tojson }}"
                    "{% else %}{{ {'username': username, 'for': on_behalf_of} | tojson }}{% endif %}\n"
                ),
            },
        )
        assert response.status_code == 201, response.json()

    name = "Main / left? & north"
    behalf = "visitor" if event_type is DoorEventType.API else None
    dispatcher = http_hook_service.HttpHookDispatcher(sessions)
    dispatcher._dispatch(
        HookEvent(1, name, 17, event_type, username, on_behalf_of=behalf)
    )

    assert calls.keys() == path_names
    for method, url, options in calls.values():
        assert method == "PATCH"
        assert parse_qs(urlsplit(url).query) == {
            "name": [name],
            "source": [event_type.value],
        }
        assert "%2F" in url
        assert options["headers"] == {"X-Pin": "17", "Content-Type": "application/json"}
        assert options["timeout"] == (5, 5)
        assert options["allow_redirects"] is False
        assert options["data"].endswith(b"\n")
        payload = json.loads(options["data"])
        assert payload["username"] == username
        assert payload.get("button", False) == (event_type is DoorEventType.BUTTON)
        assert payload.get("for") == behalf


def test_successful_api_opens_queue_hooks_with_caller_identity(
    app_and_sessions, monkeypatch
):
    client, sessions = app_and_sessions
    user_id, user_auth = add_user(sessions)
    door_id = add_door(sessions)
    control = dependencies.get_registry().door_control_service
    control._gpio_available = False
    events = []
    notices = []
    monkeypatch.setattr(control._hook_dispatcher, "queue", events.append)
    monkeypatch.setattr(
        control.notification_service,
        "notify_door_opened_async",
        lambda *args: notices.append(args),
    )

    url = f"/api/doors/{door_id}/open"
    assert client.post(url, headers=user_auth, json={"on_behalf_of": "guest"}).json()[
        "success"
    ]
    assert client.post(url, headers=ADMIN, json={}).json()["success"]
    monkeypatch.setattr(control, "_simulate_gpio", lambda door, on_unlock: False)
    assert client.post(url, headers=ADMIN, json={}).json()["success"] is False

    assert [(e.event_type, e.username, e.user_id, e.on_behalf_of) for e in events] == [
        (DoorEventType.API, "alice", user_id, "guest"),
        (DoorEventType.API, "admin", None, None),
    ]
    event = events[0]
    assert (event.door_id, event.door_name, event.gpio_pin) == (door_id, "Front", 17)
    assert datetime.fromisoformat(event.timestamp).tzinfo == UTC
    assert notices == [
        ("Front", "alice", True, "guest"),
        ("Front", "admin", True, None),
        ("Front", "admin", False, None),
    ]


def test_button_hook_uses_existing_debounce(app_and_sessions, monkeypatch):
    _, sessions = app_and_sessions
    door_id = add_door(sessions)
    control = dependencies.get_registry().door_control_service
    with sessions() as db:
        control.update_monitored_doors([db.get(Door, door_id)])

    events = []
    persisted = []
    notices = []
    monkeypatch.setattr(control._hook_dispatcher, "queue", events.append)
    monkeypatch.setattr(
        control, "_persist_event_async", lambda *args: persisted.append(args)
    )
    monkeypatch.setattr(
        control.notification_service,
        "notify_button_pressed_async",
        lambda *args: notices.append(args),
    )

    control._handle_button_edge(17)
    control._handle_button_edge(17)
    control._pin_in_output[17] = True
    control._last_button_press[17] = 0
    control._handle_button_edge(17)
    control._handle_button_edge(18)
    assert persisted == [(door_id, DoorEventType.BUTTON)]
    assert notices == [("Front", 17)]
    assert len(events) == 1
    event = events[0]
    assert event.event_type is DoorEventType.BUTTON
    assert event.door_id == door_id
    assert event.username is None


def test_stalled_hook_does_not_block_telegram_or_other_hooks(
    app_and_sessions, monkeypatch, caplog
):
    client, sessions = app_and_sessions
    door_id = add_door(sessions)
    control = dependencies.get_registry().door_control_service
    control._gpio_available = False
    slow_started, fast_sent, release_slow, telegram_sent = (Event() for _ in range(4))

    @contextmanager
    def send(method, url, **options):
        if url.endswith("/slow"):
            slow_started.set()
            assert release_slow.wait(timeout=5)
            raise requests.Timeout("secret payload")
        fast_sent.set()
        yield SimpleNamespace(status_code=204)

    monkeypatch.setattr(http_hook_service.requests, "request", send)
    monkeypatch.setattr(
        control.notification_service,
        "_send_telegram",
        lambda message: telegram_sent.set(),
    )
    for path in ("slow", "fast"):
        assert (
            client.post(
                "/api/hooks",
                headers=ADMIN,
                json={**HOOK, "url_template": f"http://display.local/{path}"},
            ).status_code
            == 201
        )

    with (
        ThreadPoolExecutor(max_workers=2) as sender,
        ThreadPoolExecutor(max_workers=1) as lookup,
    ):
        monkeypatch.setattr(http_hook_service, "_send_executor", sender)
        monkeypatch.setattr(http_hook_service, "_lookup_executor", lookup)
        try:
            response = client.post(f"/api/doors/{door_id}/open", headers=ADMIN, json={})
            assert response.json()["success"]
            assert slow_started.wait(timeout=2)
            assert fast_sent.wait(timeout=2)
            assert telegram_sent.wait(timeout=2)
        finally:
            release_slow.set()
            lookup.shutdown(wait=True)

    assert "HTTP hook 1 failed (Timeout)" in caplog.text
    assert "secret payload" not in caplog.text


def test_event_values_are_not_evaluated_as_templates():
    event = HookEvent(1, "Front", 17, DoorEventType.API, "{{ user_id }}", user_id=7)
    assert render_text("{{ username }}", event.template_context()) == "{{ user_id }}"
