"""Authenticated management of any user's door jingles."""

import asyncio
from contextlib import suppress
from http import HTTPStatus
from threading import BoundedSemaphore
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from app.dependencies import DbSession, verify_api_key
from app.jingle_audio import (
    DECODER_SOCKET,
    MAX_PCM_BYTES,
    MAX_UPLOAD_BYTES,
    prepare_wav,
)
from app.models.user import User
from app.schemas.jingle import JingleResponse
from app.services.jingle_service import JingleService

router = APIRouter(
    prefix="/users/{user_id}/jingles",
    tags=["jingles"],
    dependencies=[Depends(verify_api_key)],
)

Slot = Annotated[int, Path(ge=1, le=3)]
UPLOAD_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            mime: {"schema": {"type": "string", "format": "binary"}}
            for mime in (
                "audio/wav",
                "audio/mpeg",
                "audio/ogg",
                "application/octet-stream",
            )
        },
    }
}
_upload_slots = BoundedSemaphore(2)


async def read_upload(request: Request) -> bytearray:
    declared_size = request.headers.get("Content-Length")
    if declared_size is not None:
        try:
            size = int(declared_size)
        except ValueError as exc:
            raise HTTPException(
                HTTPStatus.BAD_REQUEST, "Invalid Content-Length"
            ) from exc
        if size < 0:
            raise HTTPException(HTTPStatus.BAD_REQUEST, "Invalid Content-Length")
        if size > MAX_UPLOAD_BYTES:
            raise HTTPException(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Upload exceeds 10 MB"
            )

    upload = bytearray()
    try:
        async with asyncio.timeout(30):
            async for chunk in request.stream():
                if len(upload) + len(chunk) > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Upload exceeds 10 MB"
                    )
                upload.extend(chunk)
    except TimeoutError as exc:
        raise HTTPException(HTTPStatus.REQUEST_TIMEOUT, "Upload timed out") from exc
    except ClientDisconnect as exc:
        raise HTTPException(HTTPStatus.BAD_REQUEST, "Upload disconnected") from exc
    if not upload:
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY, "Upload an audio file")
    return upload


async def decode_upload(upload: bytearray) -> bytes:
    try:
        async with asyncio.timeout(20):
            reader, writer = await asyncio.open_unix_connection(DECODER_SOCKET)
            try:
                writer.write(upload)
                await writer.drain()
                writer.write_eof()
                result = await reader.readexactly(1)
                if result == b"\x01":
                    raise HTTPException(
                        HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                        "Upload a decodable audio-only WAV, MP3, or Ogg file",
                    )
                if result != b"\x00":
                    raise OSError("Decoder failed")
                try:
                    await reader.readexactly(MAX_PCM_BYTES + 1)
                except asyncio.IncompleteReadError as exc:
                    return exc.partial
                raise OSError("Decoder returned too much audio")
            finally:
                writer.close()
                with suppress(OSError):
                    await writer.wait_closed()
    except (OSError, EOFError, TimeoutError) as exc:
        raise HTTPException(
            HTTPStatus.SERVICE_UNAVAILABLE, "Audio decoder unavailable"
        ) from exc


async def save_upload(
    user_id: int, slot: int | None, request: Request, db: DbSession
) -> JingleResponse:
    if not _upload_slots.acquire(blocking=False):
        raise HTTPException(HTTPStatus.SERVICE_UNAVAILABLE, "Audio uploads are busy")
    try:
        upload = await read_upload(request)
        pcm = await decode_upload(upload)
        try:
            wav, duration = await run_in_threadpool(prepare_wav, pcm)
        except ValueError as exc:
            raise HTTPException(
                HTTPStatus.SERVICE_UNAVAILABLE, "Invalid decoder response"
            ) from exc
        clip = await run_in_threadpool(
            JingleService(db).save, user_id, slot, wav, duration
        )
        if clip is None:
            raise HTTPException(HTTPStatus.NOT_FOUND, "User not found")
        return clip
    finally:
        _upload_slots.release()


@router.get("", response_model=list[JingleResponse])
def list_jingles(user_id: int, db: DbSession, response: Response):
    if db.get(User, user_id) is None:
        raise HTTPException(HTTPStatus.NOT_FOUND, "User not found")
    response.headers["Cache-Control"] = "no-store"
    return JingleService(db).list_clips(user_id)


@router.post("", status_code=HTTPStatus.CREATED, openapi_extra=UPLOAD_BODY)
async def upload_jingle(
    user_id: int, request: Request, db: DbSession
) -> JingleResponse:
    return await save_upload(user_id, None, request, db)


@router.put("/{slot}", openapi_extra=UPLOAD_BODY)
async def replace_jingle(
    user_id: int, slot: Slot, request: Request, db: DbSession
) -> JingleResponse:
    return await save_upload(user_id, slot, request, db)


@router.get(
    "/{slot}", responses={200: {"content": {"audio/wav": {}}}}, response_class=Response
)
def get_jingle(user_id: int, slot: Slot, db: DbSession):
    clip = JingleService(db).get(user_id, slot)
    if clip is None:
        raise HTTPException(HTTPStatus.NOT_FOUND, "Jingle not found")
    return Response(
        content=clip.wav,
        media_type="audio/wav",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.delete("/{slot}", status_code=HTTPStatus.NO_CONTENT)
def delete_jingle(user_id: int, slot: Slot, db: DbSession):
    if not JingleService(db).delete(user_id, slot):
        raise HTTPException(HTTPStatus.NOT_FOUND, "Jingle not found")
