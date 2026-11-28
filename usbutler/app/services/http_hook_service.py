"""Store HTTP hook configuration and dispatch matching requests."""

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import requests
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.models.door_event import DoorEventType
from app.models.http_hook import HookTrigger, HttpHook
from app.schemas.http_hook import HttpHookConfig, HttpHookResponse
from app.utils.hook_templates import HookEvent, render_headers, render_text, render_url

logger = logging.getLogger(__name__)
_lookup_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="hook_lookup")
_send_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="hook_send")


class HttpHookService:
    def __init__(self, db: Session):
        self.db = db

    def get_all(self) -> list[HttpHook]:
        return list(self.db.scalars(select(HttpHook).order_by(HttpHook.id)))

    def get_enabled_for_trigger(self, trigger: HookTrigger) -> list[HttpHook]:
        query = (
            select(HttpHook)
            .where(HttpHook.enabled, HttpHook.trigger.in_((trigger, HookTrigger.BOTH)))
            .order_by(HttpHook.id)
        )
        return list(self.db.scalars(query))

    def create(self, data: HttpHookConfig) -> HttpHookResponse:
        values = data.model_dump(mode="json")
        hook = HttpHook(**values)
        self.db.add(hook)
        self.db.flush()
        result = HttpHookResponse(id=hook.id, **values)
        self.db.commit()
        return result

    def replace(self, hook_id: int, data: HttpHookConfig) -> HttpHookResponse | None:
        values = data.model_dump(mode="json")
        result = self.db.execute(
            update(HttpHook).where(HttpHook.id == hook_id).values(**values)
        )
        if not result.rowcount:
            return None
        self.db.commit()
        return HttpHookResponse(id=hook_id, **values)

    def delete(self, hook_id: int) -> bool:
        result = self.db.execute(delete(HttpHook).where(HttpHook.id == hook_id))
        if not result.rowcount:
            return False
        self.db.commit()
        return True


class HttpHookDispatcher:
    def __init__(self, session_factory: Callable[[], Session]):
        self._session_factory = session_factory

    def queue(self, event: HookEvent) -> None:
        try:
            _lookup_executor.submit(self._dispatch, event)
        except RuntimeError as exc:
            logger.warning("Could not queue HTTP hook lookup (%s)", type(exc).__name__)

    def _dispatch(self, event: HookEvent) -> None:
        trigger = (
            HookTrigger.BUTTON
            if event.event_type is DoorEventType.BUTTON
            else HookTrigger.USER
        )
        try:
            with self._session_factory() as db:
                hooks = HttpHookService(db).get_enabled_for_trigger(trigger)
        except Exception as exc:
            logger.warning("Could not load HTTP hooks (%s)", type(exc).__name__)
            return

        context = event.template_context()
        for hook in hooks:
            try:
                _send_executor.submit(self._deliver, hook, context)
            except RuntimeError as exc:
                logger.warning(
                    "Could not queue HTTP hook %s (%s)", hook.id, type(exc).__name__
                )

    @staticmethod
    def _deliver(hook: HttpHook, context: dict) -> None:
        try:
            url = render_url(hook.url_template, context)
            headers = render_headers(hook.headers, context)
            body = (
                render_text(hook.body_template, context).encode("utf-8")
                if hook.body_template is not None
                else None
            )
            with requests.request(
                hook.method,
                url,
                headers=headers,
                data=body,
                timeout=(5, 5),
                allow_redirects=False,
                stream=True,
            ) as response:
                if not 200 <= response.status_code < 300:
                    logger.warning(
                        "HTTP hook %s returned status %s", hook.id, response.status_code
                    )
        except Exception as exc:
            logger.warning("HTTP hook %s failed (%s)", hook.id, type(exc).__name__)
