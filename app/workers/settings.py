"""ARQ worker.

    arq --custom-log-dict app.workers.settings.LOG_CONFIG app.workers.settings.WorkerSettings
"""

import logging
import time
import uuid
from datetime import date, timedelta
from typing import Any

from arq import Retry, cron, func
from sqlalchemy import select, text

from app.core import db
from app.core.config import get_settings
from app.core.logging import bind, new_log_context, setup_logging
from app.core.migrations import migration_engine
from app.core.queue import redis_settings
from app.core.redis import close_redis, get_redis, init_redis
from app.core.sms import send_sms as deliver_sms
from app.flags import service as flags
from app.modules.people import importer
from app.modules.analysis import exports as analysis_exports
from app.modules.reports import service as reports
from app.modules.results import service as results
from app.modules.sms import service as sms
from app.platform.models import Tenant
from app.tenants import service as tenants
from app.workers.tenant import TenantUnavailable, tenant_scope

logger = logging.getLogger("msingipro.worker")

# Our console logging is set up on import, before ARQ logs anything. ARQ's own
# config is then applied incrementally (levels only), so it adds no handler and
# every line keeps the tenant-schema prefix.
setup_logging(get_settings().log_level)
LOG_CONFIG = {"version": 1, "incremental": True, "loggers": {"arq": {"level": "INFO"}}}

PROVISION_MAX_TRIES = 3
STUCK_AFTER = timedelta(minutes=2)


async def startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    logging.getLogger("alembic.runtime.plugins").setLevel(logging.WARNING)
    # One line per provider request is noise at bulk-SMS volume; failures are logged by the providers.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    db.init_engine(settings)
    flags.configure(init_redis(settings))
    ctx["migration_engine"] = migration_engine(settings)
    logger.info("worker.startup")


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["migration_engine"].dispose()
    await close_redis()
    await db.dispose_engine()
    logger.info("worker.shutdown")


async def on_job_start(ctx: dict[str, Any]) -> None:
    new_log_context(request_id=f"job:{ctx['job_id']}")


async def provision_tenant(ctx: dict[str, Any], tenant_id: str) -> bool:
    try:
        async with ctx["migration_engine"].begin() as conn:
            return await tenants.provision_tenant(conn, uuid.UUID(tenant_id))
    except Exception as exc:
        logger.exception("provision.failed tenant_id=%s try=%d", tenant_id, ctx["job_try"])
        if ctx["job_try"] < PROVISION_MAX_TRIES:
            raise Retry(defer=15 * ctx["job_try"]) from exc
        raise
    finally:
        bind(tenant_schema="public")


async def requeue_stuck_provisioning(ctx: dict[str, Any]) -> None:
    """Safety net for signups whose job was never enqueued or ran out of tries."""
    async with ctx["migration_engine"].connect() as conn:
        tenant_ids = await tenants.stuck_provisioning_ids(conn, STUCK_AFTER)
    for tenant_id in tenant_ids:
        await tenants.enqueue_provisioning(ctx["redis"], tenant_id)
    if tenant_ids:
        logger.warning("provision.requeued count=%d", len(tenant_ids))


async def expire_trials(ctx: dict[str, Any]) -> None:
    async with db.transaction() as session:
        slugs = await tenants.expire_trials(session)
    # After commit. Deadline enforcement in tenant resolution also protects
    # requests if Redis is unavailable or another worker has a cached trial.
    if slugs:
        await get_redis().delete(*(f"tenant:slug:{slug}" for slug in slugs))
        logger.info("trials.expired count=%d", len(slugs))


async def send_sms(ctx: dict[str, Any], tenant_id: str | None, phone: str, text: str) -> None:
    """One-off texts such as OTP codes: straight to a provider, with failover, not charged to the
    school's wallet and not stored. `tenant_id` None = platform message (a platform-user OTP)."""
    if tenant_id is None:
        await deliver_sms(get_settings(), phone, text)
        return
    try:
        async with tenant_scope(tenant_id) as info:
            primary = (await flags.get_snapshot(info.id, info.plan)).values.get("sms.provider.primary")
            await deliver_sms(get_settings(), phone, text, primary)
    except TenantUnavailable:
        logger.warning("sms.dropped tenant unavailable tenant_id=%s", tenant_id)


async def import_learners(ctx: dict[str, Any], tenant_id: str, job_id: str) -> None:
    try:
        async with tenant_scope(tenant_id) as info:
            await importer.run_job(ctx["redis"], info, uuid.UUID(job_id))
    except TenantUnavailable:
        logger.warning("import.dropped tenant unavailable tenant_id=%s job_id=%s", tenant_id, job_id)


async def publish_results(ctx: dict[str, Any], tenant_id: str, job_id: str) -> None:
    try:
        async with tenant_scope(tenant_id) as info:
            params = await results.run_job(get_redis(), info, uuid.UUID(job_id))
            if params and params.get("notify_parents"):
                await _notify_results(ctx, info, uuid.UUID(params["exam_id"]), job_id)
    except TenantUnavailable:
        logger.warning("publish.dropped tenant unavailable tenant_id=%s job_id=%s", tenant_id, job_id)


async def generate_report_cards(ctx: dict[str, Any], tenant_id: str, batch_id: str) -> None:
    try:
        async with tenant_scope(tenant_id) as info:
            campaign_id = await reports.run_batch(info, uuid.UUID(batch_id))
            if campaign_id is not None:
                await ctx["redis"].enqueue_job(sms.CAMPAIGN_JOB, tenant_id, str(campaign_id), _job_id=f"sms:{campaign_id}")
    except TenantUnavailable:
        logger.warning("report_cards.dropped tenant unavailable tenant_id=%s batch_id=%s", tenant_id, batch_id)


async def export_analysis(ctx: dict[str, Any], tenant_id: str, job_id: str) -> None:
    try:
        async with tenant_scope(tenant_id) as info:
            await analysis_exports.run(info, uuid.UUID(job_id))
    except TenantUnavailable:
        logger.warning("analysis.dropped tenant unavailable tenant_id=%s job_id=%s", tenant_id, job_id)


async def _notify_results(ctx: dict[str, Any], info: Any, exam_id: uuid.UUID, job_id: str) -> None:
    if not (await flags.get_snapshot(info.id, info.plan)).values.get("module.sms"):
        logger.warning("results.notify_skipped sms disabled exam_id=%s", exam_id)
        return
    async with db.transaction(info.schema_name) as session:
        actor = await session.scalar(text("SELECT created_by FROM jobs WHERE id = :id"), {"id": job_id})
        show_mean = await session.scalar(
            text("SELECT (policy->>'show_mean')::bool FROM result_snapshots WHERE exam_id = :id"), {"id": exam_id}
        )
        campaign = await sms.notify_results(session, actor, exam_id, bool(show_mean))
    await ctx["redis"].enqueue_job(sms.CAMPAIGN_JOB, str(info.id), str(campaign.id), _job_id=f"sms:{campaign.id}")


async def _send_and_reschedule(ctx: dict[str, Any], info: Any, campaign_id: uuid.UUID) -> None:
    delay = await sms.send_due(get_redis(), get_settings(), info, campaign_id)
    if delay is not None:
        due = int(time.time() + delay)
        await ctx["redis"].enqueue_job(sms.SEND_JOB, str(info.id), str(campaign_id), _defer_by=delay, _job_id=f"sms:{campaign_id}:{due}")


async def sms_campaign(ctx: dict[str, Any], tenant_id: str, campaign_id: str) -> None:
    """Expand a campaign into messages (charging the wallet), then send what is due."""
    try:
        async with tenant_scope(tenant_id) as info:
            if not (await flags.get_snapshot(info.id, info.plan)).values.get("module.sms"):
                logger.warning("sms.campaign_skipped sms disabled campaign_id=%s", campaign_id)
                return
            if await sms.expand_or_fail(get_settings(), info, uuid.UUID(campaign_id)):
                await _send_and_reschedule(ctx, info, uuid.UUID(campaign_id))
    except TenantUnavailable:
        logger.warning("sms.dropped tenant unavailable tenant_id=%s campaign_id=%s", tenant_id, campaign_id)


async def sms_send(ctx: dict[str, Any], tenant_id: str, campaign_id: str) -> None:
    """Send a campaign's messages that have come due (spread sends and retries)."""
    try:
        async with tenant_scope(tenant_id) as info:
            await _send_and_reschedule(ctx, info, uuid.UUID(campaign_id))
    except TenantUnavailable:
        logger.warning("sms.dropped tenant unavailable tenant_id=%s campaign_id=%s", tenant_id, campaign_id)


async def sms_dlr(ctx: dict[str, Any], provider: str, payload: dict[str, str]) -> None:
    try:
        retry = await sms.handle_dlr(get_redis(), get_settings(), provider, payload)
    except TenantUnavailable:
        return
    if retry is not None:
        tenant_id, campaign_id = retry
        await ctx["redis"].enqueue_job(sms.SEND_JOB, tenant_id, str(campaign_id), _job_id=f"sms:{campaign_id}:retry:{payload.get('id')}")


async def ensure_message_partitions(ctx: dict[str, Any]) -> None:
    """Monthly `messages` partitions, three months ahead, in every school (DDL: migration role)."""
    engine = ctx["migration_engine"]
    async with engine.connect() as conn:
        stmt = select(Tenant.schema_name).where(Tenant.status.not_in(("provisioning", "closed")))
        schemas = list((await conn.scalars(stmt)).all())
    created = 0
    for schema_name in schemas:
        bind(tenant_schema=schema_name)
        try:
            async with engine.begin() as conn:
                await conn.execute(text("SELECT set_config('search_path', :path, true)"), {"path": f'"{schema_name}"'})
                created += await sms.ensure_partitions(conn, date.today())
        except Exception:
            logger.exception("sms.partitions_failed")
        finally:
            bind(tenant_schema="public")
    logger.info("sms.partitions_checked schools=%d created=%d", len(schemas), created)


class WorkerSettings:
    functions = [
        # keep_result=0 frees the job id once done, so the cron can requeue a failed tenant.
        func(provision_tenant, name=tenants.PROVISION_JOB, keep_result=0, max_tries=PROVISION_MAX_TRIES, timeout=300),
        func(send_sms, name="send_sms", keep_result=0, max_tries=3, timeout=30),
        # Not retried: a failed import is marked failed and the user starts it again.
        func(import_learners, name=importer.JOB_NAME, keep_result=0, max_tries=1, timeout=300),
        # Not retried either: a failed publish puts the exam back to `locked` to publish again.
        func(publish_results, name=results.JOB_NAME, keep_result=0, max_tries=1, timeout=600),
        # A 1,000-learner school renders in well under the 10-minute target; allow headroom.
        func(generate_report_cards, name=reports.JOB_NAME, keep_result=0, max_tries=1, timeout=1200),
        func(export_analysis, name=analysis_exports.JOB_NAME, keep_result=0, max_tries=1, timeout=1200),
        func(sms_campaign, name=sms.CAMPAIGN_JOB, keep_result=0, max_tries=3, timeout=300),
        func(sms_send, name=sms.SEND_JOB, keep_result=0, max_tries=3, timeout=600),
        func(sms_dlr, name=sms.DLR_JOB, keep_result=0, max_tries=3, timeout=30),
    ]
    cron_jobs = [
        cron(expire_trials, minute=set(range(60)), run_at_startup=True),
        cron(requeue_stuck_provisioning, minute=set(range(0, 60, 5)), run_at_startup=True),
        cron(ensure_message_partitions, hour={0}, minute={30}, run_at_startup=True),
    ]
    redis_settings = redis_settings(get_settings())
    on_startup = startup
    on_shutdown = shutdown
    on_job_start = on_job_start
    max_jobs = 20
    job_timeout = 300
