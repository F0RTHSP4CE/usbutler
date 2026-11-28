"""Administrator API for HTTP hook configuration."""

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.dependencies import ApiKeyAuth, ServicesDep
from app.schemas.http_hook import HttpHookConfig, HttpHookResponse


def require_admin(caller: ApiKeyAuth, response: Response) -> None:
    if caller is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administrator access required")
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/hooks", tags=["hooks"], dependencies=[Depends(require_admin)]
)


@router.get("", response_model=list[HttpHookResponse])
def list_hooks(s: ServicesDep):
    return s.http_hooks.get_all()


@router.post("", response_model=HttpHookResponse, status_code=status.HTTP_201_CREATED)
def create_hook(data: HttpHookConfig, s: ServicesDep) -> HttpHookResponse:
    return s.http_hooks.create(data)


@router.put("/{hook_id}", response_model=HttpHookResponse)
def replace_hook(
    hook_id: int, data: HttpHookConfig, s: ServicesDep
) -> HttpHookResponse:
    hook = s.http_hooks.replace(hook_id, data)
    if hook is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "HTTP hook not found")
    return hook


@router.delete("/{hook_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_hook(hook_id: int, s: ServicesDep) -> None:
    if not s.http_hooks.delete(hook_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "HTTP hook not found")
