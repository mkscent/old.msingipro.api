"""Cursor (keyset) pagination on `(created_at, id)`. Never OFFSET."""

import base64
import json
import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import Query
from pydantic import BaseModel
from sqlalchemy import Select, tuple_
from sqlalchemy.orm import InstrumentedAttribute

from app.core.errors import ProblemError

MAX_LIMIT = 200
DEFAULT_LIMIT = 50


class PageParams(BaseModel):
    cursor: str | None = None
    limit: int = DEFAULT_LIMIT


def page_params(
    cursor: Annotated[str | None, Query(description="Opaque cursor from `next_cursor`")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> PageParams:
    return PageParams(cursor=cursor, limit=limit)


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None


def encode_cursor(created_at: datetime, id_: uuid.UUID) -> str:
    raw = json.dumps([created_at.isoformat(), str(id_)], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        created_at, id_ = json.loads(raw)
        return datetime.fromisoformat(created_at), uuid.UUID(id_)
    except (ValueError, TypeError) as exc:
        raise ProblemError(400, "invalid_cursor", "The cursor is malformed") from exc


def apply_cursor(
    stmt: Select[Any],
    params: PageParams,
    created_at_col: InstrumentedAttribute[datetime],
    id_col: InstrumentedAttribute[uuid.UUID],
) -> Select[Any]:
    """Add the keyset filter, ordering and limit (+1 to detect a next page)."""
    if params.cursor:
        created_at, id_ = decode_cursor(params.cursor)
        stmt = stmt.where(tuple_(created_at_col, id_col) > tuple_(created_at, id_))
    return stmt.order_by(created_at_col, id_col).limit(params.limit + 1)


def build_page[T](rows: list[T], params: PageParams) -> Page[T]:
    """Trim the extra row and emit the next cursor. Rows need `created_at` and `id`."""
    has_more = len(rows) > params.limit
    items = rows[: params.limit]
    next_cursor = None
    if has_more and items:
        last = items[-1]
        next_cursor = encode_cursor(last.created_at, last.id)  # type: ignore[attr-defined]
    return Page[T](items=items, next_cursor=next_cursor)
