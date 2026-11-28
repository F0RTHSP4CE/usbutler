"""Door actuation tests, including database-session handoff."""

from concurrent.futures import Future
from contextlib import nullcontext
from types import SimpleNamespace

import gpiod
import pytest
from gpiod.line import Value
from sqlalchemy.orm.exc import DetachedInstanceError

from app.models.door import Door
from app.models.door_event import DoorEventType
from app.services.door_control_service import DoorControlService, DoorSnapshot


class CapturingExecutor:
    def __init__(self):
        self.call = None

    def submit(self, function, *args):
        self.call = (function, args)
        return Future()


class NotificationRecorder:
    def __init__(self):
        self.calls = []

    def notify_door_opened_async(self, *args):
        self.calls.append(args)


def test_async_open_survives_caller_session_rollback(db, monkeypatch):
    """A queued door job must not retain an expirable SQLAlchemy model."""
    door = Door(
        name="Front",
        gpio_pin=17,
        gpio_active_low=True,
        open_hold_time=0.01,
    )
    db.add(door)
    db.commit()

    executor = CapturingExecutor()
    monkeypatch.setattr("app.services.door_control_service._executor", executor)
    notifications = NotificationRecorder()
    hooks = []
    service = DoorControlService(
        notifications, lambda: None, SimpleNamespace(queue=hooks.append)
    )
    service._gpio_available = False
    persisted = []
    monkeypatch.setattr(service, "_simulate_gpio", lambda snapshot, on_unlock: True)
    monkeypatch.setattr(
        service,
        "_persist_event",
        lambda *args: persisted.append(args),
    )

    service.open_door_async(
        door,
        "alice",
        DoorEventType.CARD,
        user_id=7,
    )
    door_id = door.id

    assert executor.call is not None
    function, args = executor.call
    assert isinstance(args[0], DoorSnapshot)

    # This mirrors a rotation transaction rolling back after door submission:
    # conditional update: rollback expires the session's ORM objects, then the
    # authentication context closes before the executor necessarily runs.
    db.rollback()
    db.expunge(door)
    with pytest.raises(DetachedInstanceError):
        _ = door.name

    assert function(*args) is True
    assert persisted == [(door_id, DoorEventType.CARD, "alice", 7, None)]
    assert notifications.calls == [("Front", "alice", True, None)]
    assert len(hooks) == 1
    assert (hooks[0].door_id, hooks[0].event_type, hooks[0].username) == (
        door_id, DoorEventType.CARD, "alice"
    )


@pytest.mark.parametrize("activation_fails", [False, True])
def test_jingle_is_queued_after_gpio_activation_and_before_the_hold(
    monkeypatch, activation_fails
):
    actions = []
    door = DoorSnapshot(1, "Front", 17, False, 3, jingle_enabled=True)
    player = SimpleNamespace(queue=lambda *args: actions.append(("jingle", args)))
    service = DoorControlService(
        NotificationRecorder(), lambda: None, jingle_player=player
    )
    service._gpio_available = True
    monkeypatch.setattr(service, "_persist_event", lambda *args: None)

    def set_value(pin, value):
        actions.append((pin, value))
        if activation_fails:
            raise OSError("could not activate output")

    monkeypatch.setattr(
        gpiod,
        "request_lines",
        lambda *args, **kwargs: nullcontext(SimpleNamespace(set_value=set_value)),
    )
    monkeypatch.setattr(
        "app.services.door_control_service.time.sleep",
        lambda duration: actions.append(("hold", duration)),
    )

    success = service._open_door_sync(door, "alice", DoorEventType.CARD, 7)
    assert success is (not activation_fails)
    if activation_fails:
        assert actions == [(17, Value.ACTIVE)]
    else:
        assert actions == [
            (17, Value.ACTIVE),
            ("jingle", (7, None)),
            ("hold", 3),
            (17, Value.INACTIVE),
        ]
