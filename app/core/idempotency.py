"""`Idempotency-Key` for POSTs that create messages or money (PRD section 8).

    replay = await claim(redis, key)        # None: first time, go ahead
    if replay is not None: return replay    # the stored response body
    ...                                     # on error: await release(redis, key)
    background.add_task(store, redis, key, body)   # after commit

The claim is short-lived (60 s) so a request that dies before storing its response does
not block retries for a day; the stored response is kept 24 hours.
"""

from redis.asyncio import Redis

from app.core.errors import ProblemError

PENDING = "__pending__"
CLAIM_TTL_S = 60
STORE_TTL_S = 24 * 3600


async def claim(redis: Redis, key: str) -> str | None:
    if await redis.set(key, PENDING, nx=True, ex=CLAIM_TTL_S):
        return None
    value = await redis.get(key)
    if value is None:  # expired between the two calls
        return await claim(redis, key)
    if value == PENDING:
        raise ProblemError(409, "idempotency_in_progress", "A request with this Idempotency-Key is still being processed")
    return value


async def store(redis: Redis, key: str, body: str) -> None:
    await redis.set(key, body, ex=STORE_TTL_S)


async def release(redis: Redis, key: str) -> None:
    await redis.delete(key)
