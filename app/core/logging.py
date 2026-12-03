"""Console-only logging. Every line starts with the tenant schema.

    tenant_stmarys 2026-10-19T08:15:02.481Z INFO  req=7f3a… user=4b1c… marks.batch_saved count=60

The per-request values live in a mutable `LogContext` held by a context var.
Middleware installs a fresh one per request; tenant resolution and auth then
mutate it. Mutation (rather than re-setting the var) means values set deep in
a dependency, even one run in a threadpool, are still visible to the access
log line written by the middleware.
"""

import atexit
import logging
import logging.handlers
import queue
import sys
import time
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

PUBLIC_SCHEMA = "public"
AUDIT = 25  # between INFO and WARNING
logging.addLevelName(AUDIT, "AUDIT")

MASKED_FIELDS = frozenset({"phone", "email", "national_id", "id_number", "birth_cert_no"})
SECRET_FIELDS = frozenset({"password", "otp", "token", "secret", "api_key", "authorization"})


@dataclass(slots=True)
class LogContext:
    tenant_schema: str = PUBLIC_SCHEMA
    request_id: str = "-"
    user_id: str = "-"


_log_ctx: ContextVar[LogContext | None] = ContextVar("log_ctx", default=None)


def new_log_context(**values: str) -> LogContext:
    """Install a fresh context for a request or job and return it."""
    ctx = LogContext(**values)
    _log_ctx.set(ctx)
    return ctx


def get_log_context() -> LogContext | None:
    return _log_ctx.get()


def bind(*, tenant_schema: str | None = None, user_id: str | None = None) -> None:
    """Attach tenant / user to the current request's log lines."""
    ctx = _log_ctx.get()
    if ctx is None:
        ctx = new_log_context()
    if tenant_schema is not None:
        ctx.tenant_schema = tenant_schema
    if user_id is not None:
        ctx.user_id = user_id


class ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        ctx = _log_ctx.get()
        record.tenant_schema = ctx.tenant_schema if ctx else PUBLIC_SCHEMA
        record.request_id = ctx.request_id if ctx else "-"
        record.user_id = ctx.user_id if ctx else "-"
        return True


class ConsoleFormatter(logging.Formatter):
    converter = time.gmtime

    def __init__(self) -> None:
        super().__init__(
            fmt="%(tenant_schema)-14s %(asctime)s %(levelname)-5s req=%(request_id)s user=%(user_id)s %(message)s",
        )

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        t = self.converter(record.created)
        return f"{time.strftime('%Y-%m-%dT%H:%M:%S', t)}.{int(record.msecs):03d}Z"


def _mask(key: str, value: Any) -> str:
    k = key.lower()
    if k in SECRET_FIELDS:
        return "***"
    s = str(value)
    if k in MASKED_FIELDS:
        return f"{s[:2]}***{s[-2:]}" if len(s) > 4 else "***"
    if " " in s or '"' in s:
        return '"' + s.replace('"', '\\"') + '"'
    return s


def format_fields(fields: dict[str, Any]) -> str:
    return " ".join(f"{k}={_mask(k, v)}" for k, v in fields.items())


def event(logger: logging.Logger, name: str, level: int = logging.INFO, /, **fields: Any) -> None:
    """Log one event as `name key=value ...`, masking PII and secrets."""
    if logger.isEnabledFor(level):
        logger.log(level, f"{name} {format_fields(fields)}" if fields else name)


_audit_logger = logging.getLogger("msingipro.audit")


def audit(name: str, /, **fields: Any) -> None:
    """Audit trail event (unlocks, publishes, logins, support access, sensitive reads)."""
    event(_audit_logger, name, AUDIT, **fields)


_listener: logging.handlers.QueueListener | None = None


def setup_logging(level: str = "INFO") -> None:
    """Route all logging through a queue to one stdout writer thread."""
    global _listener
    if _listener is not None:
        return

    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(ConsoleFormatter())

    # The filter runs on the queue handler, in the caller's context, so the
    # context var is read before the record crosses to the writer thread.
    q: queue.SimpleQueue[logging.LogRecord] = queue.SimpleQueue()
    queue_handler = logging.handlers.QueueHandler(q)
    queue_handler.addFilter(ContextFilter())

    root = logging.getLogger()
    root.handlers[:] = [queue_handler]
    root.setLevel(level.upper())

    # Uvicorn's and ARQ's loggers go through ours; uvicorn's access log is
    # replaced by the middleware.
    third_party = [n for n in logging.root.manager.loggerDict if n == "arq" or n.startswith("arq.")]
    for name in ("uvicorn", "uvicorn.error", "arq", *third_party):
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.propagate = True
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False
    access.disabled = True

    _listener = logging.handlers.QueueListener(q, stream, respect_handler_level=False)
    _listener.start()
    atexit.register(_listener.stop)
