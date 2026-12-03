from redis.asyncio import ConnectionPool, Redis

from app.core.config import Settings

_redis: Redis | None = None


def init_redis(settings: Settings) -> Redis:
    global _redis
    pool = ConnectionPool.from_url(
        settings.redis_url,
        max_connections=settings.redis_max_connections,
        decode_responses=True,
        health_check_interval=30,
    )
    _redis = Redis(connection_pool=pool)
    return _redis


async def close_redis() -> None:
    global _redis
    if _redis is not None:
        await _redis.aclose()
    _redis = None


def get_redis() -> Redis:
    if _redis is None:
        raise RuntimeError("Redis is not initialised")
    return _redis
