"""SMS one-time codes, shared by both login realms.

A challenge lives in Redis under `<scope>:otp:c:<id>` (scope is `t:<tenant_id>`
or `p` for platform) with a hash of the code and whatever the caller needs back
on success. Codes are single-use, expire, allow a few wrong guesses, and each
phone can receive only so many per hour.
"""

import hashlib
import hmac
import json
import secrets
import uuid
from typing import Any

from redis.asyncio import Redis

from app.core.config import Settings
from app.core.ratelimit import hit

SEND_SMS_JOB = "send_sms"


def _key(scope: str, challenge_id: uuid.UUID) -> str:
    return f"{scope}:otp:c:{challenge_id}"


def _hash(challenge_id: uuid.UUID, code: str) -> str:
    return hashlib.sha256(f"{challenge_id}:{code}".encode()).hexdigest()


def sms_text(settings: Settings, code: str) -> str:
    return f"{code} is your Msingi Pro code. It expires in {settings.otp_ttl_s // 60} minutes. Do not share it."


async def issue(
    redis: Redis, settings: Settings, scope: str, phone: str, payload: dict[str, Any] | None
) -> tuple[uuid.UUID, str | None]:
    """Rate-limit the phone, then create a challenge.

    With `payload=None` (unknown user) no code is stored, so the returned
    challenge can never verify and the caller can answer exactly as for a real
    user. Returns (challenge_id, code or None).
    """
    await hit(
        redis, f"{scope}:otp:n:{phone}", settings.otp_sends_per_hour, 3600,
        "too_many_otps", "Too many codes requested for this number; try again later",
    )
    challenge_id = uuid.uuid4()
    if payload is None:
        return challenge_id, None
    code = f"{secrets.randbelow(1_000_000):06d}"
    await redis.set(
        _key(scope, challenge_id), json.dumps({**payload, "hash": _hash(challenge_id, code)}), ex=settings.otp_ttl_s
    )
    return challenge_id, code


async def consume(redis: Redis, settings: Settings, scope: str, challenge_id: uuid.UUID, code: str) -> dict[str, Any] | None:
    """The challenge payload if `code` is right (the challenge is then gone), else None."""
    key = _key(scope, challenge_id)
    attempts_key = f"{key}:attempts"
    async with redis.pipeline(transaction=False) as pipe:
        pipe.get(key)
        pipe.incr(attempts_key)
        pipe.expire(attempts_key, settings.otp_ttl_s, nx=True)
        raw, attempts, _ = await pipe.execute()
    if raw is None:
        return None
    if attempts > settings.otp_max_attempts:
        await redis.delete(key)
        return None
    payload = json.loads(raw)
    if not hmac.compare_digest(payload.pop("hash"), _hash(challenge_id, code)):
        return None
    # Single use: only the caller that actually deletes the key proceeds.
    if not await redis.delete(key):
        return None
    return payload
