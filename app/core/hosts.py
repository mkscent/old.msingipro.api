"""Which half of the API a request's Host may reach.

The platform (admin API and school signup) answers on the bare `base_domain`;
school APIs answer on `<slug>.<base_domain>`. With `enforce_hosts` off
(development), every route answers on every host and a school can also be
chosen with `X-Tenant-ID`.
"""

from typing import Literal

from fastapi import Request

from app.core.config import get_settings
from app.core.errors import ProblemError

Realm = Literal["platform", "tenant"]


def request_host(request: Request) -> str:
    return (request.headers.get("host") or "").split(":", 1)[0].lower()


def tenant_subdomain(host: str) -> str | None:
    """`stmarys.msingipro.co.ke` → `stmarys`; anything else → None."""
    suffix = "." + get_settings().base_domain
    if host.endswith(suffix):
        sub = host[: -len(suffix)]
        if sub and "." not in sub:
            return sub
    return None


def host_realm(request: Request) -> Realm | None:
    host = request_host(request)
    if host == get_settings().base_domain:
        return "platform"
    if tenant_subdomain(host):
        return "tenant"
    return None


async def platform_host(request: Request) -> None:
    """Router dependency: platform routes answer only on the base domain (when enforced)."""
    if get_settings().enforce_hosts and host_realm(request) != "platform":
        raise ProblemError(404, "not_found", "Not Found")


async def tenant_host(request: Request) -> None:
    """Router dependency: school routes answer only on a school subdomain (when enforced)."""
    if get_settings().enforce_hosts and host_realm(request) != "tenant":
        raise ProblemError(404, "not_found", "Not Found")
