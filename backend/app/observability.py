from __future__ import annotations

import json
import logging
import re
import sys
import threading
import time
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable
from contextvars import ContextVar, Token
from datetime import UTC, datetime

from fastapi import FastAPI, Request, Response

_REQUEST_ID = ContextVar[str | None]("request_id", default=None)
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_STANDARD_LOG_FIELDS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
    }
)


def choose_request_id(candidate: str | None) -> str:
    if candidate is not None and _REQUEST_ID_PATTERN.fullmatch(candidate):
        return candidate
    return str(uuid.uuid4())


def request_id() -> str | None:
    return _REQUEST_ID.get()


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        active_request_id = request_id()
        if active_request_id is not None:
            payload["requestId"] = active_request_id
        for key, value in record.__dict__.items():
            if key not in _STANDARD_LOG_FIELDS and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)


def configure_json_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(logger_name)
        logger.handlers.clear()
        logger.propagate = True


class HttpMetrics:
    def __init__(self, service: str, environment: str) -> None:
        self.service = service
        self.environment = environment
        self._lock = threading.Lock()
        self._requests: dict[tuple[str, str, int], int] = defaultdict(int)
        self._duration_count: dict[tuple[str, str], int] = defaultdict(int)
        self._duration_sum: dict[tuple[str, str], float] = defaultdict(float)

    def observe(self, method: str, route: str, status: int, duration: float) -> None:
        with self._lock:
            self._requests[(method, route, status)] += 1
            self._duration_count[(method, route)] += 1
            self._duration_sum[(method, route)] += duration

    def render(self) -> str:
        lines = [
            "# HELP kcp_process_info Static Group Brain process information.",
            "# TYPE kcp_process_info gauge",
            (
                "kcp_process_info"
                f'{{service="{_label(self.service)}",environment="{_label(self.environment)}"}} 1'
            ),
            "# HELP kcp_http_requests_total Completed HTTP requests.",
            "# TYPE kcp_http_requests_total counter",
        ]
        with self._lock:
            requests = sorted(self._requests.items())
            duration_count = sorted(self._duration_count.items())
            duration_sum = dict(self._duration_sum)
        for (method, route, status), count in requests:
            lines.append(
                "kcp_http_requests_total"
                f'{{method="{_label(method)}",route="{_label(route)}",status="{status}"}} {count}'
            )
        lines.extend(
            [
                "# HELP kcp_http_request_duration_seconds Request duration summary.",
                "# TYPE kcp_http_request_duration_seconds summary",
            ]
        )
        for (method, route), count in duration_count:
            labels = f'method="{_label(method)}",route="{_label(route)}"'
            lines.append(f"kcp_http_request_duration_seconds_count{{{labels}}} {count}")
            lines.append(
                f"kcp_http_request_duration_seconds_sum{{{labels}}} "
                f"{duration_sum[(method, route)]:.9f}"
            )
        return "\n".join(lines) + "\n"


def install_observability(application: FastAPI, *, environment: str) -> None:
    metrics = HttpMetrics("group-brain-api", environment)
    logger = logging.getLogger("group-brain-api.http")
    application.state.http_metrics = metrics

    @application.middleware("http")
    async def observe_request(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_identifier = choose_request_id(request.headers.get("x-request-id"))
        request.state.request_id = request_identifier
        token: Token[str | None] = _REQUEST_ID.set(request_identifier)
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = request_identifier
            return response
        finally:
            duration = time.perf_counter() - started
            route_object = request.scope.get("route")
            route = getattr(route_object, "path", "unmatched")
            metrics.observe(request.method, route, status, duration)
            logger.info(
                "http_request_completed",
                extra={
                    "httpMethod": request.method,
                    "httpRoute": route,
                    "httpStatus": status,
                    "durationMs": round(duration * 1000, 3),
                },
            )
            _REQUEST_ID.reset(token)

    @application.get("/metrics", include_in_schema=False)
    async def prometheus_metrics() -> Response:
        return Response(
            content=metrics.render(),
            headers={"Content-Type": "text/plain; version=0.0.4; charset=utf-8"},
        )


def _label(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')
