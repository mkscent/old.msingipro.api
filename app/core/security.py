"""Password hashing, access tokens (JWT) and refresh tokens, shared by both login realms.

- Passwords: Argon2id, hashed off the event loop (each hash costs tens of ms of CPU).
- Access token: 15-minute HS256 JWT holding only realm, tenant, user and session ids.
- Refresh token: opaque `<session_id>.<secret>`; only a SHA-256 of the secret is
  stored. Each refresh rotates the secret; presenting an old one revokes the session.
"""

import hashlib
import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Literal

import jwt
from anyio import to_thread
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import Settings

Realm = Literal["platform", "tenant"]

_hasher = PasswordHasher()  # Argon2id with the library's current recommended parameters
# Verified against when a login names an unknown user, so response time doesn't reveal it.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


async def hash_password(password: str) -> str:
    return await to_thread.run_sync(_hasher.hash, password)


async def verify_password(password_hash: str | None, password: str) -> bool:
    def verify() -> bool:
        try:
            return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    return await to_thread.run_sync(verify)


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


@dataclass(frozen=True, slots=True)
class AccessClaims:
    realm: Realm
    user_id: uuid.UUID
    session_id: uuid.UUID
    tenant_id: uuid.UUID | None
    # Platform staff acting inside a school; `user_id` is then a platform user id.
    support: bool = False


def issue_access_token(settings: Settings, claims: AccessClaims, ttl_s: int | None = None) -> tuple[str, int]:
    now = int(time.time())
    ttl = ttl_s or settings.access_token_ttl_s
    payload = {
        "iss": settings.jwt_issuer,
        "iat": now,
        "exp": now + ttl,
        "realm": claims.realm,
        "sub": str(claims.user_id),
        "sid": str(claims.session_id),
    }
    if claims.tenant_id is not None:
        payload["tid"] = str(claims.tenant_id)
    if claims.support:
        payload["sup"] = True
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256"), ttl


def decode_access_token(settings: Settings, token: str) -> AccessClaims | None:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=["HS256"],
            issuer=settings.jwt_issuer,
            options={"require": ["exp", "iat", "iss", "sub", "sid", "realm"]},
        )
        tid = payload.get("tid")
        return AccessClaims(
            realm=payload["realm"],
            user_id=uuid.UUID(payload["sub"]),
            session_id=uuid.UUID(payload["sid"]),
            tenant_id=uuid.UUID(tid) if tid else None,
            support=payload.get("sup") is True,
        )
    except (jwt.PyJWTError, ValueError, KeyError):
        return None


def new_refresh_secret() -> tuple[str, str]:
    """Returns (secret, sha256 hex digest to store)."""
    secret = secrets.token_urlsafe(32)
    return secret, hash_refresh_secret(secret)


def hash_refresh_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def format_refresh_token(session_id: uuid.UUID, secret: str) -> str:
    return f"{session_id.hex}.{secret}"


def parse_refresh_token(token: str) -> tuple[uuid.UUID, str] | None:
    sid, _, secret = token.partition(".")
    if not secret:
        return None
    try:
        return uuid.UUID(hex=sid), secret
    except ValueError:
        return None
