"""ARQ job queue (Redis). Separate connection pool: ARQ needs raw bytes, the cache pool decodes."""

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings

from app.core.config import Settings

_queue: ArqRedis | None = None


def redis_settings(settings: Settings) -> RedisSettings:
    return RedisSettings.from_dsn(settings.redis_url)


async def init_queue(settings: Settings) -> ArqRedis:
    global _queue
    _queue = await create_pool(redis_settings(settings))
    return _queue


async def close_queue() -> None:
    global _queue
    if _queue is not None:
        await _queue.aclose()
    _queue = None


def get_queue() -> ArqRedis:
    if _queue is None:
        raise RuntimeError("Job queue is not initialised")
    return _queue
