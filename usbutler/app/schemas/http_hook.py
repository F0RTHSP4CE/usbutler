"""HTTP hook request and response schemas."""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from app.models.http_hook import HookTrigger
from app.utils.hook_templates import (
    validate_body_template,
    validate_header_templates,
    validate_url_template,
)

HttpMethod = Literal["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]


class HttpHookConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]
    enabled: bool = True
    trigger: HookTrigger = HookTrigger.BOTH
    method: HttpMethod = "POST"
    url_template: Annotated[str, AfterValidator(validate_url_template)]
    headers: Annotated[dict[str, str], AfterValidator(validate_header_templates)] = (
        Field(default_factory=dict)
    )
    body_template: Annotated[str | None, AfterValidator(validate_body_template)] = None


class HttpHookResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    enabled: bool
    trigger: HookTrigger
    method: HttpMethod
    url_template: str
    headers: dict[str, str]
    body_template: str | None
