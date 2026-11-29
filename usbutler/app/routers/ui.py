"""UI router for web interface."""

import secrets
from typing import Optional
from fastapi import APIRouter, Cookie, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from app.config import settings
from app.dependencies import ServicesDepUI, UiSessionAuth
from app.jingle_audio import MAX_FADE_SECONDS, MAX_JINGLE_SECONDS, MAX_UPLOAD_BYTES
from app.services.jingle_service import JingleService

router = APIRouter(tags=["ui"])
templates = Jinja2Templates(directory="app/templates")


def _is_auth(api_key: Optional[str]) -> bool:
    if not settings.ADMIN_PASSWORD:
        return True
    return bool(
        api_key
        and secrets.compare_digest(
            api_key.encode("utf-8"), settings.ADMIN_PASSWORD.encode("utf-8")
        )
    )


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, api_key: Optional[str] = Cookie(None)):
    if _is_auth(api_key) or not settings.ADMIN_PASSWORD:
        return RedirectResponse(url="/", status_code=302)
    return templates.TemplateResponse("login.html", {"request": request, "error": None})


@router.post("/login", response_class=HTMLResponse)
async def login_submit(request: Request, password: str = Form(...)):
    if not settings.ADMIN_PASSWORD:
        return RedirectResponse(url="/", status_code=302)
    if secrets.compare_digest(
        password.encode("utf-8"), settings.ADMIN_PASSWORD.encode("utf-8")
    ):
        response = RedirectResponse(url="/", status_code=302)
        response.set_cookie(
            key="api_key",
            value=password,
            httponly=False,
            samesite="lax",
            max_age=604800,
        )
        return response
    return templates.TemplateResponse(
        "login.html", {"request": request, "error": "Invalid password"}
    )


@router.get("/logout")
async def logout():
    response = RedirectResponse(url="/login", status_code=302)
    response.delete_cookie("api_key")
    return response


@router.get("/", response_class=HTMLResponse)
async def index(
    request: Request,
    s: ServicesDepUI,
):
    users = sorted(s.users.get_all(limit=None), key=lambda user: user.username.casefold())
    last_scan, last_scan_identifier = None, None
    if s.card_reader_polling:
        last_scan = s.card_reader_polling.get_last_scan()
        if last_scan:
            last_scan_identifier = s.identifiers.get_by_value(last_scan["value"])

    response = templates.TemplateResponse(
        request,
        "index.html",
        {
            "users": users,
            "last_scan": last_scan,
            "last_scan_identifier": last_scan_identifier,
            "auth_enabled": bool(settings.ADMIN_PASSWORD),
        },
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/doors", response_class=HTMLResponse)
async def doors_page(
    request: Request,
    s: ServicesDepUI,
):
    events, _ = s.door_events.get_history(page=1, page_size=20)
    history = []
    for event in events:
        door = s.doors.get_by_id(event.door_id)
        history.append(
            {
                "id": event.id,
                "door_name": door.name if door else f"Door #{event.door_id}",
                "event_type": event.event_type.value,
                "username": event.username,
                "on_behalf_of": event.on_behalf_of,
                "timestamp": event.timestamp,
            }
        )

    response = templates.TemplateResponse(
        "doors.html",
        {
            "request": request,
            "doors": s.doors.get_all(),
            "last_event": s.door_control.get_last_door_event(),
            "history": history,
            "auth_enabled": bool(settings.ADMIN_PASSWORD),
            "jingle_volume": JingleService(s.db).get_volume(),
        },
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/jingles", response_class=HTMLResponse)
def jingles_page(request: Request, s: ServicesDepUI, user_id: int | None = None):
    if not settings.ADMIN_PASSWORD:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Set ADMIN_PASSWORD to manage jingles",
        )
    users = sorted(s.users.get_all(limit=None), key=lambda user: user.username.casefold())
    if user_id is not None and all(user.id != user_id for user in users):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    return templates.TemplateResponse(
        request,
        "jingles.html",
        {
            "auth_enabled": True,
            "users": users,
            "clips_by_user": JingleService(s.db).list_clips_by_user(),
            "focused_user_id": user_id,
            "max_upload_bytes": MAX_UPLOAD_BYTES,
            "max_jingle_seconds": MAX_JINGLE_SECONDS,
            "max_fade_seconds": MAX_FADE_SECONDS,
        },
        headers={"Cache-Control": "no-store"},
    )


@router.get("/users/{user_id}/jingles", include_in_schema=False)
def user_jingles_page(request: Request, user_id: int, _auth: UiSessionAuth):
    return RedirectResponse(
        f"{request.url_for('jingles_page').path}?user_id={user_id}#jingle-editor",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/hooks", response_class=HTMLResponse)
async def hooks_page(request: Request, _auth: UiSessionAuth):
    if not settings.ADMIN_PASSWORD:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Set ADMIN_PASSWORD to manage HTTP hooks",
        )
    return templates.TemplateResponse(
        request,
        "hooks.html",
        {"auth_enabled": True},
        headers={"Cache-Control": "no-store"},
    )
