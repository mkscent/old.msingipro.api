import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import text
from starlette.routing import BaseRoute

from app.auth.router import router as auth_router
from app.core.config import get_settings
from app.core.db import dispose_engine, get_engine, init_engine
from app.core.errors import ProblemError, register_error_handlers
from app.core.hosts import host_realm, platform_host, tenant_host
from app.core.logging import setup_logging
from app.core.middleware import RequestContextMiddleware
from app.core.queue import close_queue, init_queue
from app.core.redis import close_redis, get_redis, init_redis
from app.flags import service as flags
from app.flags.router import admin_router as flags_admin_router
from app.flags.router import me_router as flags_me_router
from app.platform.activity import SupportActivityMiddleware
from app.jobs.router import router as jobs_router
from app.modules.exams.router import router as exams_router
from app.modules.analysis.router import router as analysis_router
from app.modules.grading.router import router as grading_router
from app.modules.people.router import router as people_router
from app.modules.parents.router import router as parents_router
from app.modules.reports.router import files_router, public_router as report_links_router
from app.modules.reports.router import router as reports_router
from app.modules.results.router import router as results_router
from app.modules.sms.router import admin_router as sms_admin_router
from app.modules.sms.router import router as sms_router
from app.modules.sms.router import webhook_router as sms_webhook_router
from app.modules.structure.router import router as structure_router
from app.platform.router import router as platform_router
from app.tenants.router import router as tenants_router
from app.tenants.router import users_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    init_engine(settings)
    redis = init_redis(settings)
    await init_queue(settings)
    flags.configure(redis)
    listener = asyncio.create_task(flags.listen_for_changes(redis))
    logger.info("startup environment=%s", settings.environment)
    try:
        yield
    finally:
        listener.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await listener
        await close_queue()
        await close_redis()
        await dispose_engine()
        logger.info("shutdown")


def install_docs(app: FastAPI, routes_by_realm: dict[str, list[BaseRoute]], common: list[BaseRoute]) -> None:
    """`/docs`, `/redoc` and `/openapi.json` describe only the API the request's host can reach.

    The base domain gets the platform API, a school subdomain gets the school API, and any other
    host gets a 404, whether or not hosts are enforced. In development set BASE_DOMAIN=localhost
    and open localhost:8000/docs (platform) or <slug>.localhost:8000/docs (school).
    """
    titles = {"platform": f"{app.title} (platform)", "tenant": f"{app.title} (school)"}
    schemas: dict[str, dict] = {}

    def realm_of(request: Request) -> str:
        realm = host_realm(request)
        if realm is None:
            raise ProblemError(404, "not_found", "Not Found")
        return realm

    @app.get("/openapi.json", include_in_schema=False)
    async def openapi(request: Request) -> JSONResponse:
        realm = realm_of(request)
        if realm not in schemas:
            schemas[realm] = get_openapi(title=titles[realm], version=app.version, routes=routes_by_realm[realm] + common)
        return JSONResponse(schemas[realm])

    @app.get("/docs", include_in_schema=False)
    async def swagger(request: Request) -> HTMLResponse:
        # Keeps the "Authorize" token in the browser's localStorage across reloads (per host, so
        # the platform and each school's docs hold their own token).
        return get_swagger_ui_html(
            openapi_url="/openapi.json", title=titles[realm_of(request)],
            swagger_ui_parameters={"persistAuthorization": True},
        )

    @app.get("/redoc", include_in_schema=False)
    async def redoc(request: Request) -> HTMLResponse:
        return get_redoc_html(openapi_url="/openapi.json", title=titles[realm_of(request)])


def create_app() -> FastAPI:
    settings = get_settings()
    setup_logging(settings.log_level)
    if settings.is_production and settings.jwt_secret == "dev-insecure-change-me":
        raise RuntimeError("JWT_SECRET must be set in production")
    if settings.is_production and settings.sms_provider == "console":
        raise RuntimeError("SMS_PROVIDER=console prints OTPs to the log; not allowed in production")

    app = FastAPI(
        title=settings.app_name, version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    register_error_handlers(app)
    # Added first, so it runs inside RequestContextMiddleware and sees the request id.
    app.add_middleware(SupportActivityMiddleware)
    app.add_middleware(RequestContextMiddleware)

    # Platform: admin API and school signup, on the base domain.
    platform_api = APIRouter(dependencies=[Depends(platform_host)])
    platform_api.include_router(platform_router)
    platform_api.include_router(flags_admin_router)
    platform_api.include_router(tenants_router)
    platform_api.include_router(sms_admin_router)
    platform_api.include_router(sms_webhook_router)

    # School APIs, on <slug>.<base_domain>.
    tenant_api = APIRouter(dependencies=[Depends(tenant_host)])
    tenant_api.include_router(auth_router)
    tenant_api.include_router(users_router)
    tenant_api.include_router(flags_me_router)
    tenant_api.include_router(structure_router)
    tenant_api.include_router(people_router)
    tenant_api.include_router(parents_router)
    tenant_api.include_router(grading_router)
    tenant_api.include_router(exams_router)
    tenant_api.include_router(analysis_router)
    tenant_api.include_router(results_router)
    tenant_api.include_router(reports_router)
    tenant_api.include_router(report_links_router)
    tenant_api.include_router(sms_router)
    tenant_api.include_router(jobs_router)

    # Health answers on every host (load balancer probes may not send a known one).
    health_api = APIRouter(tags=["health"])

    @health_api.get("/health")
    async def health() -> dict[str, str]:
        """Liveness: the process is up. Touches nothing external."""
        return {"status": "ok"}

    @health_api.get("/health/ready")
    async def ready() -> dict[str, str]:
        """Readiness: Postgres and Redis both answer within 2 seconds."""

        async def check_db() -> None:
            async with get_engine().connect() as conn:
                await conn.execute(text("SELECT 1"))

        try:
            async with asyncio.timeout(2):
                await asyncio.gather(check_db(), get_redis().ping())
        except Exception as exc:
            logger.warning("readiness_failed error=%s", type(exc).__name__)
            raise ProblemError(503, "not_ready", "Database or Redis is unavailable") from exc
        return {"status": "ready"}

    app.include_router(platform_api)
    app.include_router(tenant_api)
    app.include_router(health_api)
    # Signed links of the local storage backend; the signature is the credential.
    app.include_router(files_router)
    install_docs(app, {"platform": platform_api.routes, "tenant": tenant_api.routes}, health_api.routes)
    return app


app = create_app()
