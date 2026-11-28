"""Render HTTP hooks using only the data from a door event."""

import re
from dataclasses import asdict, dataclass, field, fields
from datetime import UTC, datetime
from urllib.parse import quote, urlsplit

from jinja2 import StrictUndefined, Template, TemplateError, nodes
from jinja2.sandbox import ImmutableSandboxedEnvironment
from requests import Request
from requests.exceptions import RequestException
from requests.utils import check_header_validity

from app.models.door_event import DoorEventType


@dataclass(frozen=True)
class HookEvent:
    door_id: int
    door_name: str
    gpio_pin: int
    event_type: DoorEventType
    username: str | None = None
    user_id: int | None = None
    on_behalf_of: str | None = None
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def template_context(self) -> dict:
        return {**asdict(self), "event_type": self.event_type.value}


class _HookTemplateEnvironment(ImmutableSandboxedEnvironment):
    def is_safe_attribute(self, obj, attr, value) -> bool:
        return False

    def is_safe_callable(self, obj) -> bool:
        return False


_env = _HookTemplateEnvironment(undefined=StrictUndefined, keep_trailing_newline=True)
_env.globals.clear()
_env.filters = {
    "tojson": _env.filters["tojson"],
    "urlencode": lambda value: quote(str(value), safe=""),
}
_env.tests = {name: _env.tests[name] for name in ("none", "defined")}
_event_fields = {item.name for item in fields(HookEvent)}
_allowed_nodes = (
    nodes.Output,
    nodes.TemplateData,
    nodes.If,
    nodes.CondExpr,
    nodes.Concat,
    nodes.Name,
    nodes.Const,
    nodes.And,
    nodes.Or,
    nodes.Not,
    nodes.Compare,
    nodes.Operand,
    nodes.Filter,
    nodes.Test,
    nodes.Keyword,
    nodes.Dict,
    nodes.Pair,
    nodes.List,
    nodes.Tuple,
)
_url_start = re.compile(r"^https?://[^/?#{}\s\\]+(?=[/?]|$)", re.IGNORECASE)
_url_controls = re.compile(r"[\x00-\x1f\x7f]")
_header_token = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
_header_controls = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")
_transport_headers = {"host", "content-length", "transfer-encoding"}


def _compile_template(source: str) -> Template:
    try:
        tree = _env.parse(source)
        for node in tree.find_all(nodes.Node):
            if not isinstance(node, _allowed_nodes):
                raise ValueError("Use Jinja expressions and if/elif/else blocks.")
            if isinstance(node, nodes.Name) and node.name not in _event_fields:
                raise ValueError(f"Unknown event variable: {node.name}")
            if isinstance(node, nodes.Filter) and node.name not in _env.filters:
                raise ValueError(f"Unsupported hook filter: {node.name}")
            if isinstance(node, nodes.Test) and node.name not in _env.tests:
                raise ValueError(f"Unsupported hook test: {node.name}")
        return _env.from_string(tree)
    except TemplateError as exc:
        line = getattr(exc, "lineno", 1)
        raise ValueError(f"Invalid Jinja template on line {line}.") from exc


def _origin(url: str) -> tuple[str, str, int | None]:
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("Use a fixed HTTP or HTTPS origin without credentials.")
    return parsed.scheme, parsed.hostname, parsed.port


def _prepare_url(url: str) -> str:
    try:
        return Request("GET", url).prepare().url
    except RequestException as exc:
        raise ValueError("Use a valid HTTP or HTTPS URL.") from exc


def _template_origin(source: str) -> tuple[str, str, int | None]:
    match = _url_start.match(source)
    if not match:
        raise ValueError(
            "Use a fixed HTTP or HTTPS origin followed by a path or query."
        )
    origin = match.group()
    _origin(origin)
    return _origin(_prepare_url(origin))


def validate_url_template(source: str) -> str:
    source = source.strip()
    if _url_controls.search(source):
        raise ValueError("Enter the URL template on one line.")
    _template_origin(source)
    _compile_template(source)
    return source


def validate_header_templates(headers: dict[str, str]) -> dict[str, str]:
    names = set()
    for name, source in headers.items():
        normalized = name.lower()
        if not _header_token.fullmatch(name) or normalized in _transport_headers:
            raise ValueError("Use valid header names managed by the hook.")
        if normalized in names:
            raise ValueError("Header names must be unique, ignoring case.")
        if _header_controls.search(source):
            raise ValueError("Enter each header value on one line.")
        names.add(normalized)
        _compile_template(source)
    return headers


def validate_body_template(source: str | None) -> str | None:
    if source is not None:
        _compile_template(source)
    return source


def render_url(source: str, context: dict) -> str:
    url = _compile_template(source).render(context)
    if _url_controls.search(url):
        raise ValueError("The rendered URL contains a control character.")
    url = _prepare_url(url)
    if _origin(url) != _template_origin(source):
        raise ValueError("The rendered URL must use the configured origin.")
    return url


def render_text(source: str, context: dict) -> str:
    return _compile_template(source).render(context)


def render_headers(headers: dict[str, str], context: dict) -> dict[str, str]:
    rendered = {}
    for name, source in headers.items():
        value = render_text(source, context)
        if _header_controls.search(value):
            raise ValueError("A rendered header contains a control character.")
        check_header_validity((name, value))
        rendered[name] = value
    return rendered
