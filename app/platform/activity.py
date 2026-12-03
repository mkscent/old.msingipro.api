"""Records every request made with a support session in `public.support_activity`."""

import logging
import time
import uuid
from dataclasses import dataclass

from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.db import transaction
from app.core.logging import get_log_context
from app.platform.models import SupportActivity

logger = logging.getLogger(__name__)

STATE_KEY = "support_session"
MAX_QUERY = 2000


@dataclass(frozen=True, slots=True)
class SupportRequest:
    session_id: uuid.UUID
    tenant_id: uuid.UUID
    platform_user_id: uuid.UUID


def mark_support_request(request: Request, info: SupportRequest) -> None:
    """Called by auth once a support token is accepted; the middleware writes the row."""
    setattr(request.state, STATE_KEY, info)


class SupportActivityMiddleware:
    """Writes the row after the response, so it has the status and duration.

    A write failure is logged, not raised: the `support.access` audit line from
    auth is the fallback record.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # `request.state` writes into this dict, so it must exist before the app runs.
        state = scope.setdefault("state", {})
        start = time.perf_counter()
        status = 500

        async def capture_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, capture_status)
        finally:
            info: SupportRequest | None = state.get(STATE_KEY)
            if info is not None:
                await _record(scope, info, status, int((time.perf_counter() - start) * 1000))


async def _record(scope: Scope, info: SupportRequest, status: int, duration_ms: int) -> None:
    ctx = get_log_context()
    query = scope.get("query_string", b"").decode("latin-1")[:MAX_QUERY] or None
    try:
        async with transaction() as db:
            db.add(
                SupportActivity(
                    session_id=info.session_id,
                    tenant_id=info.tenant_id,
                    platform_user_id=info.platform_user_id,
                    request_id=ctx.request_id if ctx else "-",
                    method=scope["method"],
                    path=scope["path"],
                    query=query,
                    status=status,
                    duration_ms=duration_ms,
                )
            )
    except Exception:
        logger.exception("support_activity_write_failed session=%s", info.session_id)
