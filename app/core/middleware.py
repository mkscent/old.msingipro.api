"""Pure ASGI middleware (no BaseHTTPMiddleware, so no extra task per request)."""

import logging
import re
import time

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.ids import uuid7
from app.core.logging import new_log_context

logger = logging.getLogger("msingipro.access")

REQUEST_ID_HEADER = b"x-request-id"
_VALID_REQUEST_ID = re.compile(rb"^[A-Za-z0-9._-]{8,64}$")


class RequestContextMiddleware:
    """Assigns a request id, installs the log context and writes one access line."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = None
        for name, value in scope["headers"]:
            if name == REQUEST_ID_HEADER and _VALID_REQUEST_ID.fullmatch(value):
                request_id = value.decode()
                break
        if request_id is None:
            request_id = uuid7().hex

        new_log_context(request_id=request_id)
        start = time.perf_counter()
        status = 500

        async def send_with_request_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", [])
                message["headers"] = [*message["headers"], (REQUEST_ID_HEADER, request_id.encode())]
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            ms = (time.perf_counter() - start) * 1000
            level = logging.ERROR if status >= 500 else logging.INFO
            if logger.isEnabledFor(level):
                logger.log(level, "http %s %s status=%d ms=%.1f", scope["method"], scope["path"], status, ms)
