from redis.asyncio import Redis

from app.core.errors import ProblemError


async def hit(redis: Redis, key: str, limit: int, window_s: int, code: str, detail: str) -> None:
    """Fixed-window counter: one pipelined round trip; 429 once `limit` is exceeded."""
    async with redis.pipeline(transaction=False) as pipe:
        pipe.incr(key)
        pipe.expire(key, window_s, nx=True)
        count, _ = await pipe.execute()
    if count > limit:
        raise ProblemError(429, code, detail)
