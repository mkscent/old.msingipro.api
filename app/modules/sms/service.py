"""SMS: wallet, templates, campaigns, sending, delivery reports.

`POST /v1/messages` only inserts a campaign and returns 202. A worker then:

1. expands the audience into `messages` with one INSERT ... SELECT (placeholders filled
   in SQL, opt-outs dropped for non-transactional sends), and debits the wallet for the
   whole campaign in the same transaction, or fails it untouched if the balance is short;
2. sends due messages in batches, grouping identical texts into bulk provider calls;
   a failure is retried once through the backup provider, and a final failure is refunded;
3. applies delivery reports as they arrive (the webhook only enqueues them).
"""

import asyncio
import json
import logging
import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
from arq.connections import ArqRedis
from redis.asyncio import Redis
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.core.config import Settings
from app.core.db import transaction
from app.core.errors import ProblemError
from app.core.logging import audit
from app.core.pagination import Page, PageParams, apply_cursor, build_page
from app.core.sms import GSM_CHARS, Outcome, Provider, providers, segments
from app.flags import service as flags
from app.modules.exams.models import Exam
from app.modules.sms.models import (
    Campaign,
    Message,
    MessageTemplate,
    SenderId,
    SmsWallet,
    WalletTransaction,
)
from app.modules.sms.schemas import (
    ALL_PLACEHOLDERS,
    EXAM,
    LEARNER,
    Audience,
    CampaignOut,
    MessageOut,
    PreviewOut,
    SendIn,
    TemplateIn,
    placeholders_in,
)
from app.platform.models import Tenant
from app.tenants.resolve import TenantInfo
from app.workers.tenant import tenant_scope

logger = logging.getLogger(__name__)

CAMPAIGN_JOB = "sms_campaign"
SEND_JOB = "sms_send"
DLR_JOB = "sms_dlr"
SEND_BATCH = 500
BULK_MAX = 100  # recipients per provider call
CONCURRENCY = 8
MAX_ATTEMPTS = 2  # the first try plus one through the backup provider
DLR_KEY_TTL_S = 3 * 24 * 3600
STALE_SENDING = timedelta(minutes=10)

# Placeholders filled per recipient in SQL (the rest are constants for the campaign).
ROW_PLACEHOLDERS = (
    "learner_first_name", "learner_name", "admission_no", "guardian_name", "stream",
    "staff_first_name", "mean_grade", "mean_points", "position", "link", "missing_count",
)

DEFAULT_BODIES = {
    "results": "{learner_first_name}'s {exam_name} results: mean grade {mean_grade}, position {position}. {school_name}",
    "results_no_mean": "{learner_first_name}'s {exam_name} results are out. Ask the school for the report. {school_name}",
    "report_card": "{learner_first_name}'s {exam_name} report card: {link} (valid 30 days). {school_name}",
    "missing_marks": "Dear {staff_first_name}, {exam_name} marks are incomplete in {missing_count} subject-stream(s). Please complete them. {school_name}",
}


async def enqueue_campaign(queue: ArqRedis, tenant_id: uuid.UUID, campaign_id: uuid.UUID) -> None:
    await queue.enqueue_job(CAMPAIGN_JOB, str(tenant_id), str(campaign_id), _job_id=f"sms:{campaign_id}")


def dlr_key(provider: str, provider_message_id: str) -> str:
    return f"sms:dlr:{provider}:{provider_message_id}"


def preview(body: str) -> PreviewOut:
    found = placeholders_in(body)
    return PreviewOut(
        length=len(body), units=segments(body), encoding="GSM-7" if all(c in GSM_CHARS for c in body) else "UCS-2",
        placeholders=sorted(found & ALL_PLACEHOLDERS), unknown_placeholders=sorted(found - ALL_PLACEHOLDERS),
    )


# ---------------------------------------------------------------- wallet


async def _wallet(db: AsyncSession | AsyncConnection, *, for_update: bool = False) -> int:
    await db.execute(text("INSERT INTO sms_wallets (id, balance) VALUES (1, 0) ON CONFLICT DO NOTHING"))
    stmt = select(SmsWallet.balance).where(SmsWallet.id == 1)
    return int(await db.scalar(stmt.with_for_update() if for_update else stmt))  # type: ignore[arg-type]


async def change_balance(
    db: AsyncSession | AsyncConnection, kind: str, units: int, *, campaign_id: uuid.UUID | None = None,
    reference: str | None = None, actor: uuid.UUID | None = None,
) -> int:
    """Add (or with a negative `units`, take) units and record the transaction. Locks the wallet."""
    balance = await _wallet(db, for_update=True) + units
    if balance < 0:
        raise ProblemError(402, "insufficient_balance", "The SMS wallet balance is too low")
    await db.execute(update(SmsWallet).where(SmsWallet.id == 1).values(balance=balance, updated_at=func.now()))
    await db.execute(
        insert(WalletTransaction).values(kind=kind, units=units, balance_after=balance, campaign_id=campaign_id,
                                         reference=reference, created_by=actor)
    )
    return balance


async def wallet(db: AsyncSession) -> tuple[int, str | None, list[WalletTransaction]]:
    balance = await _wallet(db)
    recent = list((await db.scalars(select(WalletTransaction).order_by(WalletTransaction.id.desc()).limit(20))).all())
    return balance, await sender_id(db), recent


async def sender_id(db: AsyncSession) -> str | None:
    return await db.scalar(select(SenderId.sender_id).where(SenderId.is_default, SenderId.status == "active"))


async def set_sender_id(db: AsyncSession, value: str) -> None:
    """Platform side, once the aggregator has approved the school's sender ID."""
    await db.execute(update(SenderId).where(SenderId.is_default).values(is_default=False))
    await db.execute(
        text("""
            INSERT INTO sender_ids (id, sender_id, status, is_default) VALUES (:id, :sid, 'active', true)
            ON CONFLICT (sender_id) DO UPDATE SET status = 'active', is_default = true, updated_at = now()
        """),
        {"id": uuid.uuid4(), "sid": value},
    )


# ---------------------------------------------------------------- templates and opt-outs


async def list_templates(db: AsyncSession) -> list[MessageTemplate]:
    return list((await db.scalars(select(MessageTemplate).order_by(MessageTemplate.name))).all())


async def save_template(db: AsyncSession, actor: uuid.UUID, data: TemplateIn, template_id: uuid.UUID | None = None) -> MessageTemplate:
    if template_id is None:
        row = MessageTemplate(created_by=actor, **data.model_dump())
        db.add(row)
    else:
        row = await db.get(MessageTemplate, template_id)
        if row is None:
            raise ProblemError(404, "template_not_found", "No such template")
        for key, value in data.model_dump().items():
            setattr(row, key, value)
    try:
        await db.flush()
    except Exception as exc:
        raise ProblemError(409, "conflict", f"A template named {data.name} already exists") from exc
    await db.refresh(row)
    return row


async def delete_template(db: AsyncSession, template_id: uuid.UUID) -> None:
    row = await db.get(MessageTemplate, template_id)
    if row is None:
        raise ProblemError(404, "template_not_found", "No such template")
    await db.delete(row)


async def add_opt_out(db: AsyncSession, actor: uuid.UUID | None, phone: str, source: str) -> None:
    await db.execute(
        text("INSERT INTO opt_outs (phone, source, created_by) VALUES (:p, :s, :a) ON CONFLICT DO NOTHING"),
        {"p": phone, "s": source, "a": actor},
    )


# ---------------------------------------------------------------- campaigns


async def _check_audience(db: AsyncSession, audience: Audience, body: str) -> None:
    if audience.type == "defaulters":
        raise ProblemError(422, "audience_unavailable", "Fee defaulters become available with the fees module")
    unknown = placeholders_in(body) - audience.placeholders()
    if unknown:
        raise ProblemError(422, "invalid_placeholders", f"This audience cannot fill: {', '.join(sorted(unknown))}")
    if audience.type == "exam":
        status = await db.scalar(select(Exam.status).where(Exam.id == audience.exam_id))
        if status != "published":
            raise ProblemError(422, "not_published", "The exam's results are not published")


async def create_campaign(
    db: AsyncSession, actor: uuid.UUID, kind: str, body: str, audience: Audience, *,
    transactional: bool, spread_minutes: int = 0, exam_id: uuid.UUID | None = None,
) -> Campaign:
    campaign = Campaign(
        kind=kind, body=body, audience=audience.model_dump(mode="json"), transactional=transactional,
        spread_minutes=spread_minutes, exam_id=exam_id or audience.exam_id, created_by=actor,
    )
    db.add(campaign)
    await db.flush()
    await db.refresh(campaign)
    audit("sms.campaign_created", actor=actor, campaign_id=campaign.id, kind=kind, audience=audience.type)
    return campaign


async def start_send(db: AsyncSession, actor: uuid.UUID, data: SendIn) -> Campaign:
    body = data.body
    if data.template_id is not None:
        template = await db.get(MessageTemplate, data.template_id)
        if template is None:
            raise ProblemError(404, "template_not_found", "No such template")
        body = template.body
    await _check_audience(db, data.audience, body or "")
    # Announcements and custom sends respect opt-outs; results, reminders and receipts do not.
    transactional = data.kind in ("results", "fee_reminder", "missing_marks")
    if data.audience.type in ("staff", "phones") and data.kind in ("results", "fee_reminder"):
        raise ProblemError(422, "invalid_kind", f"{data.kind} messages go to guardians")
    return await create_campaign(db, actor, data.kind, body or "", data.audience, transactional=transactional,
                                 spread_minutes=data.spread_minutes)


async def list_campaigns(db: AsyncSession, params: PageParams, kind: str | None) -> Page[CampaignOut]:
    stmt = select(Campaign)
    if kind:
        stmt = stmt.where(Campaign.kind == kind)
    rows = list((await db.scalars(apply_cursor(stmt, params, Campaign.created_at, Campaign.id))).all())
    page = build_page(rows, params)
    return Page[CampaignOut](items=[CampaignOut.model_validate(c) for c in page.items], next_cursor=page.next_cursor)


async def campaign_detail(db: AsyncSession, campaign_id: uuid.UUID) -> CampaignOut:
    campaign = await db.get(Campaign, campaign_id)
    if campaign is None:
        raise ProblemError(404, "campaign_not_found", "No such message")
    out = CampaignOut.model_validate(campaign)
    out.counts = {}
    if campaign.expanded_at is not None:
        rows = await db.execute(
            select(Message.status, func.count())
            .where(Message.created_at == campaign.expanded_at, Message.campaign_id == campaign_id)
            .group_by(Message.status)
        )
        out.counts = {status: n for status, n in rows}
    return out


async def recipients(db: AsyncSession, campaign_id: uuid.UUID, params: PageParams, status: str | None) -> Page[MessageOut]:
    campaign = await db.get(Campaign, campaign_id)
    if campaign is None:
        raise ProblemError(404, "campaign_not_found", "No such message")
    if campaign.expanded_at is None:
        return Page[MessageOut](items=[])
    stmt = select(Message).where(Message.created_at == campaign.expanded_at, Message.campaign_id == campaign_id)
    if status:
        stmt = stmt.where(Message.status == status)
    rows = list((await db.scalars(apply_cursor(stmt, params, Message.created_at, Message.id))).all())
    page = build_page(rows, params)
    return Page[MessageOut](items=[MessageOut.model_validate(m) for m in page.items], next_cursor=page.next_cursor)


# ---------------------------------------------------------------- built-in triggers


async def _body_for(db: AsyncSession, kind: str, default_key: str) -> str:
    """The school's latest template of this kind, else the built-in text."""
    body = await db.scalar(
        select(MessageTemplate.body).where(MessageTemplate.kind == kind).order_by(MessageTemplate.updated_at.desc()).limit(1)
    )
    return body or DEFAULT_BODIES[default_key]


async def notify_results(db: AsyncSession, actor: uuid.UUID, exam_id: uuid.UUID, show_mean: bool) -> Campaign:
    """Results published: each learner's primary guardian, spread over 5 minutes."""
    body = await _body_for(db, "results", "results" if show_mean else "results_no_mean")
    if not show_mean:  # never send a mean grade or position the policy hides
        body = body if not placeholders_in(body) & {"mean_grade", "mean_points", "position"} else DEFAULT_BODIES["results_no_mean"]
    return await create_campaign(db, actor, "results", body, Audience(type="exam", exam_id=exam_id),
                                 transactional=True, spread_minutes=5)


async def notify_report_cards(db: AsyncSession, actor: uuid.UUID, exam_id: uuid.UUID, learner_ids: list[uuid.UUID]) -> Campaign:
    return await create_campaign(db, actor, "results", DEFAULT_BODIES["report_card"],
                                 Audience(type="exam", exam_id=exam_id, ids=learner_ids), transactional=True, spread_minutes=5)


async def remind_missing_marks(db: AsyncSession, actor: uuid.UUID, exam_id: uuid.UUID, counts: dict[uuid.UUID, int]) -> Campaign:
    campaign = await create_campaign(
        db, actor, "missing_marks", await _body_for(db, "missing_marks", "missing_marks"),
        Audience(type="staff", ids=list(counts)), transactional=True, exam_id=exam_id,
    )
    campaign.audience = campaign.audience | {"counts": {str(k): v for k, v in counts.items()}}
    await db.flush()
    return campaign


# ---------------------------------------------------------------- expansion (worker)


_EMPTY = "''"
# "-" where a learner has no mean or position (too few subjects), so the text still reads.
_EXAM_COLUMNS = """coalesce(r.mean_grade, '-') AS mean_grade, coalesce(r.mean_points::text, '-') AS mean_points,
    coalesce(r.class_position || '/' || r.class_size, '-') AS position,
    coalesce(CAST(:link_base AS text) || rc.share_code, '') AS link"""
_NO_EXAM_COLUMNS = "'' AS mean_grade, '' AS mean_points, '' AS position, '' AS link"
_EXAM_JOIN = """JOIN results r ON r.exam_id = :exam_id AND r.learner_id = l.id
    LEFT JOIN report_cards rc ON rc.exam_id = r.exam_id AND rc.learner_id = l.id AND rc.share_expires_at > now()"""
_LEARNER_SCOPES = {
    "school": "TRUE",
    "exam": "TRUE",
    "class": "st.grade_level_id = ANY(CAST(:ids AS uuid[]))",
    "stream": "l.current_stream_id = ANY(CAST(:ids AS uuid[]))",
    "learners": "l.id = ANY(CAST(:ids AS uuid[]))",
}


def audience_sql(audience: Audience, personalised: bool) -> str:
    """A SELECT of (phone, learner_id, guardian_id, staff_id, <every ROW_PLACEHOLDERS column>)."""
    if audience.type == "phones":
        blanks = ", ".join(f"'' AS {p}" for p in ROW_PLACEHOLDERS)
        return f"SELECT p.phone, NULL::uuid AS learner_id, NULL::uuid AS guardian_id, NULL::uuid AS staff_id, {blanks} FROM unnest(CAST(:phones AS text[])) AS p(phone)"
    if audience.type == "staff":
        cols = ", ".join(
            "s.first_name AS staff_first_name" if p == "staff_first_name"
            else "coalesce(c.n::text, '') AS missing_count" if p == "missing_count"
            else f"'' AS {p}"
            for p in ROW_PLACEHOLDERS
        )
        return f"""
            SELECT DISTINCT ON (s.phone) s.phone, NULL::uuid AS learner_id, NULL::uuid AS guardian_id, s.id AS staff_id, {cols}
            FROM staff s
            LEFT JOIN unnest(CAST(:count_ids AS uuid[]), CAST(:counts AS int[])) AS c(staff_id, n) ON c.staff_id = s.id
            WHERE s.status = 'active' AND s.phone IS NOT NULL
              AND (cardinality(CAST(:ids AS uuid[])) = 0 OR s.id = ANY(CAST(:ids AS uuid[])))
            ORDER BY s.phone
        """
    distinct = "l.id, g.phone" if personalised else "g.phone"
    exam = audience.type == "exam"
    # An exam audience may be narrowed to some learners (e.g. one report-card batch).
    scope = _LEARNER_SCOPES["learners"] if exam and audience.ids else _LEARNER_SCOPES[audience.type]
    return f"""
        SELECT DISTINCT ON ({distinct}) g.phone, l.id AS learner_id, g.id AS guardian_id, NULL::uuid AS staff_id,
            l.first_name AS learner_first_name, concat_ws(' ', l.first_name, l.last_name) AS learner_name,
            l.admission_no, g.name AS guardian_name, concat_ws(' ', gl.name, st.name) AS stream,
            '' AS staff_first_name, {_EXAM_COLUMNS if exam else _NO_EXAM_COLUMNS}, '' AS missing_count
        FROM learners l
        JOIN learner_guardians lg ON lg.learner_id = l.id
        JOIN guardians g ON g.id = lg.guardian_id
        JOIN streams st ON st.id = l.current_stream_id
        JOIN grade_levels gl ON gl.id = st.grade_level_id
        {_EXAM_JOIN if exam else ""}
        WHERE l.status = 'active' AND {scope}
          AND (:all_guardians OR lg.is_primary_contact
               OR NOT EXISTS (SELECT 1 FROM learner_guardians p WHERE p.learner_id = l.id AND p.is_primary_contact))
        ORDER BY {distinct}, lg.is_primary_contact DESC
    """


_UNITS_SQL = """CASE WHEN translate(r.text, :gsm, '') = ''
    THEN CASE WHEN length(r.text) <= 160 THEN 1 ELSE ceil(length(r.text) / 153.0) END
    ELSE CASE WHEN length(r.text) <= 70 THEN 1 ELSE ceil(length(r.text) / 67.0) END END"""


async def expand(settings: Settings, tenant: TenantInfo, campaign_id: uuid.UUID) -> bool:
    """Insert the campaign's messages and debit the wallet. Returns True if there is anything to send."""
    async with transaction(tenant.schema_name) as db:
        campaign = await db.get(Campaign, campaign_id, with_for_update=True)
        if campaign is None or campaign.status != "queued":
            return campaign is not None and campaign.status == "sending"
        audience = Audience.model_validate(campaign.audience)
        school = await db.scalar(select(Tenant.name).where(Tenant.id == tenant.id)) or ""
        exam_name = await db.scalar(select(Exam.name).where(Exam.id == campaign.exam_id)) if campaign.exam_id else ""

        body = campaign.body.replace("{school_name}", school).replace("{exam_name}", exam_name or "")
        used = [p for p in ROW_PLACEHOLDERS if "{" + p + "}" in body]
        rendered = ":body"
        for p in used:
            rendered = f"replace({rendered}, '{{{p}}}', a.{p})"
        personalised = bool(set(used) & (LEARNER | EXAM))
        opt_out = "" if campaign.transactional else "WHERE NOT EXISTS (SELECT 1 FROM opt_outs o WHERE o.phone = a.phone)"
        now = await db.scalar(text("SELECT now()"))
        # Staff reminders carry a per-person count: {"<staff id>": n}.
        counts: dict[str, int] = campaign.audience.get("counts", {})
        sql = f"""
            WITH a AS ({audience_sql(audience, personalised)}),
            r AS (SELECT a.*, {rendered} AS text FROM a {opt_out}),
            ins AS (
                INSERT INTO messages (id, created_at, campaign_id, phone, body, units, learner_id, guardian_id, staff_id, send_after)
                SELECT gen_random_uuid(), CAST(:now AS timestamptz), :campaign_id, r.phone, r.text, {_UNITS_SQL},
                       r.learner_id, r.guardian_id, r.staff_id,
                       CAST(:now AS timestamptz) + random() * CAST(:spread AS int) * interval '1 minute'
                FROM r
                RETURNING units
            )
            SELECT count(*) AS n, coalesce(sum(units), 0) AS units FROM ins
        """
        params = {
            "body": body, "now": now, "campaign_id": campaign_id, "spread": campaign.spread_minutes,
            "gsm": "".join(sorted(GSM_CHARS)), "ids": [str(i) for i in audience.ids], "phones": audience.phones,
            "exam_id": audience.exam_id, "all_guardians": audience.guardians == "all",
            "link_base": settings.school_url(tenant.slug) + "/r/",
            "count_ids": list(counts), "counts": list(counts.values()),
        }
        used_params = {k: v for k, v in params.items() if f":{k}" in sql}
        row = (await db.execute(text(sql), used_params)).one()
        if row.n == 0:
            campaign.status, campaign.error, campaign.expanded_at = "failed", "No recipients", now
            return False
        units = int(row.units)
        if units > await _wallet(db, for_update=True):
            # Leaving the block rolls back the inserted messages; the campaign fails below.
            raise _Insufficient(units)
        await change_balance(db, "debit", -units, campaign_id=campaign_id, reference=f"{row.n} messages")
        campaign.status, campaign.recipients, campaign.units, campaign.expanded_at = "sending", row.n, units, now
    logger.info("sms.expanded campaign_id=%s messages=%d units=%d", campaign_id, row.n, units)
    return True


class _Insufficient(Exception):
    def __init__(self, units: int) -> None:
        self.units = units


async def expand_or_fail(settings: Settings, tenant: TenantInfo, campaign_id: uuid.UUID) -> bool:
    """`expand`, failing the campaign (with nothing sent or charged) if the balance is short."""
    try:
        return await expand(settings, tenant, campaign_id)
    except _Insufficient as exc:
        async with transaction(tenant.schema_name) as db:
            await db.execute(
                update(Campaign).where(Campaign.id == campaign_id)
                .values(status="failed", error=f"Insufficient SMS balance: {exc.units} units needed", updated_at=func.now())
            )
        logger.warning("sms.insufficient_balance campaign_id=%s units=%d", campaign_id, exc.units)
        return False


# ---------------------------------------------------------------- sending (worker)


async def _deliver(
    client: httpx.AsyncClient, rows: list[Any], primary: Provider, available: dict[str, Provider], sender: str | None
) -> dict[uuid.UUID, tuple[str, Outcome]]:
    """Send rows grouped by (provider, text) in bulk calls; message id -> (provider name, outcome)."""
    groups: dict[tuple[str, str], list[Any]] = defaultdict(list)
    for r in rows:
        provider = available.get(r.provider or "", primary)
        groups[(provider.name, r.body)].append(r)
    gate = asyncio.Semaphore(CONCURRENCY)
    results: dict[uuid.UUID, tuple[str, Outcome]] = {}

    async def call(name: str, body: str, chunk: list[Any]) -> None:
        async with gate:
            outcomes = await available[name].send(client, sender, body, [r.phone for r in chunk])
        by_phone = {o.phone: o for o in outcomes}
        for r in chunk:
            results[r.id] = (name, by_phone.get(r.phone, Outcome(r.phone, False, error="no outcome")))

    await asyncio.gather(*(
        call(name, body, group[i : i + BULK_MAX])
        for (name, body), group in groups.items()
        for i in range(0, len(group), BULK_MAX)
    ))
    return results


async def send_due(redis: Redis, settings: Settings, tenant: TenantInfo, campaign_id: uuid.UUID) -> float | None:
    """Send everything due now. Returns seconds until the next message is due, or None when done."""
    values = (await flags.get_snapshot(tenant.id, tenant.plan)).values
    if values.get("kill.sms"):
        return 60.0
    primary, backup = providers(settings, values.get("sms.provider.primary"))
    available = {p.name: p for p in (primary, backup) if p is not None}

    async with transaction(tenant.schema_name) as db:
        campaign = await db.get(Campaign, campaign_id)
        if campaign is None or campaign.status != "sending" or campaign.expanded_at is None:
            return None
        ts, sender = campaign.expanded_at, await sender_id(db) or settings.sms_shared_sender_id

    async with httpx.AsyncClient(timeout=20) as client:
        while True:
            async with transaction(tenant.schema_name) as db:
                rows = (await db.execute(
                    text("""
                        UPDATE messages SET status = 'sending', attempts = attempts + 1, sent_at = now()
                        WHERE created_at = :ts AND id IN (
                            SELECT id FROM messages
                            WHERE created_at = :ts AND campaign_id = :c AND status = 'queued' AND send_after <= now()
                            ORDER BY send_after LIMIT :n FOR UPDATE SKIP LOCKED)
                        RETURNING id, phone, body, units, attempts, provider
                    """),
                    {"ts": ts, "c": campaign_id, "n": SEND_BATCH},
                )).all()
            if not rows:
                break
            results = await _deliver(client, rows, primary, available, sender)
            await _record(redis, tenant, campaign_id, ts, rows, results, backup)

    async with transaction(tenant.schema_name) as db:
        # Rows left 'sending' by a crashed worker: delivery unknown, so fail and refund them.
        stale = (await db.execute(
            text("""
                UPDATE messages SET status = 'failed', error = 'Interrupted; delivery unknown'
                WHERE created_at = :ts AND campaign_id = :c AND status = 'sending' AND sent_at < now() - CAST(:age AS interval)
                RETURNING units
            """),
            {"ts": ts, "c": campaign_id, "age": STALE_SENDING},
        )).scalars().all()
        if stale:
            await change_balance(db, "refund", sum(stale), campaign_id=campaign_id, reference=f"{len(stale)} interrupted")
        pending = (await db.execute(
            text("""
                SELECT min(send_after) FILTER (WHERE status = 'queued') AS next_due,
                       count(*) FILTER (WHERE status = 'sending') AS in_flight
                FROM messages WHERE created_at = :ts AND campaign_id = :c AND status IN ('queued', 'sending')
            """),
            {"ts": ts, "c": campaign_id},
        )).one()
        if pending.next_due is None and not pending.in_flight:
            await db.execute(update(Campaign).where(Campaign.id == campaign_id, Campaign.status == "sending")
                             .values(status="done", updated_at=func.now()))
            return None
        if pending.next_due is None:
            return STALE_SENDING.total_seconds()
        return max(1.0, (pending.next_due - datetime.now(UTC)).total_seconds())


async def _record(
    redis: Redis, tenant: TenantInfo, campaign_id: uuid.UUID, ts: datetime, rows: list[Any],
    results: dict[uuid.UUID, tuple[str, Outcome]], backup: Provider | None,
) -> None:
    updates, refund, dlr_keys = [], 0, {}
    for r in rows:
        name, outcome = results[r.id]
        if outcome.ok:
            updates.append({"id": r.id, "status": "sent", "provider": name, "pmid": outcome.provider_message_id, "error": None})
            if outcome.provider_message_id:
                dlr_keys[dlr_key(name, outcome.provider_message_id)] = f"{tenant.id}|{campaign_id}|{r.id}|{ts.isoformat()}"
        elif r.attempts < MAX_ATTEMPTS and backup is not None and name != backup.name:
            updates.append({"id": r.id, "status": "queued", "provider": backup.name, "pmid": None, "error": outcome.error})
        else:
            updates.append({"id": r.id, "status": "failed", "provider": name, "pmid": None, "error": outcome.error})
            refund += r.units
    async with transaction(tenant.schema_name) as db:
        await db.execute(
            text("""
                UPDATE messages SET status = :status, provider = :provider, provider_message_id = :pmid, error = :error,
                    send_after = CASE WHEN :status = 'queued' THEN now() ELSE send_after END
                WHERE created_at = :ts AND id = :id
            """),
            [u | {"ts": ts} for u in updates],
        )
        if refund:
            await change_balance(db, "refund", refund, campaign_id=campaign_id, reference="failed messages")
    if dlr_keys:
        async with redis.pipeline(transaction=False) as pipe:
            for key, value in dlr_keys.items():
                pipe.set(key, value, ex=DLR_KEY_TTL_S)
            await pipe.execute()
    failed = sum(1 for u in updates if u["status"] == "failed")
    logger.info("sms.batch_sent campaign_id=%s sent=%d failed=%d retrying=%d", campaign_id,
                sum(1 for u in updates if u["status"] == "sent"), failed, sum(1 for u in updates if u["status"] == "queued"))


# ---------------------------------------------------------------- delivery reports (worker)

# Provider status -> our status; anything else (Sent, Submitted, Buffered) is not final.
DLR_STATUSES = {"africastalking": {"Success": "delivered", "Failed": "failed", "Rejected": "failed"}}


async def handle_dlr(redis: Redis, settings: Settings, provider: str, payload: dict[str, Any]) -> tuple[str, uuid.UUID] | None:
    """Apply one delivery report. Returns (tenant id, campaign id) when a retry was queued."""
    pmid, status = str(payload.get("id") or ""), str(payload.get("status") or "")
    raw = await redis.get(dlr_key(provider, pmid)) if pmid else None
    if raw is None:
        logger.info("sms.dlr_unmatched provider=%s status=%s", provider, status)
        return None
    tenant_id, campaign_id, message_id, ts = (raw.decode() if isinstance(raw, bytes) else raw).split("|")
    final = DLR_STATUSES.get(provider, {}).get(status)
    async with tenant_scope(tenant_id) as info, transaction(info.schema_name) as db:
        new = await db.scalar(
            text("""
                INSERT INTO delivery_reports (provider, provider_message_id, status, payload)
                VALUES (:p, :id, :s, CAST(:payload AS jsonb)) ON CONFLICT DO NOTHING RETURNING id
            """),
            {"p": provider, "id": pmid, "s": status, "payload": json.dumps(payload, default=str)},
        )
        if new is None or final is None:
            return None
        key = {"ts": datetime.fromisoformat(ts), "id": uuid.UUID(message_id)}
        if final == "delivered":
            await db.execute(
                text("UPDATE messages SET status = 'delivered', delivered_at = now() WHERE created_at = :ts AND id = :id AND status = 'sent'"),
                key,
            )
            return None
        msg = (await db.execute(text("SELECT attempts, provider, units, status FROM messages WHERE created_at = :ts AND id = :id"), key)).first()
        if msg is None or msg.status != "sent":
            return None
        _, backup = providers(settings, (await flags.get_snapshot(info.id, info.plan)).values.get("sms.provider.primary"))
        reason = str(payload.get("failureReason") or status)
        if msg.attempts < MAX_ATTEMPTS and backup is not None and backup.name != msg.provider:
            await db.execute(
                text("UPDATE messages SET status = 'queued', provider = :b, error = :e, send_after = now() WHERE created_at = :ts AND id = :id"),
                key | {"b": backup.name, "e": reason},
            )
            # The campaign may have finished meanwhile; reopen it for the retry.
            await db.execute(update(Campaign).where(Campaign.id == uuid.UUID(campaign_id)).values(status="sending"))
            return tenant_id, uuid.UUID(campaign_id)
        await db.execute(text("UPDATE messages SET status = 'failed', error = :e WHERE created_at = :ts AND id = :id"), key | {"e": reason})
        await change_balance(db, "refund", msg.units, campaign_id=uuid.UUID(campaign_id), reference="undelivered message")
    return None


# ---------------------------------------------------------------- partitions (cron, migration role)


def month_starts(today: date, ahead: int) -> list[date]:
    first = today.replace(day=1)
    out = []
    for _ in range(ahead + 1):
        out.append(first)
        first = (first + timedelta(days=32)).replace(day=1)
    return out


async def ensure_partitions(conn: AsyncConnection, today: date, ahead: int = 3) -> int:
    """Create this month's and the next `ahead` months' `messages` partitions, if missing."""
    created = 0
    for start in month_starts(today, ahead):
        end = (start + timedelta(days=32)).replace(day=1)
        name = f"messages_y{start.year}m{start.month:02d}"
        exists = await conn.scalar(text("SELECT to_regclass(:n) IS NOT NULL"), {"n": name})
        if not exists:
            await conn.exec_driver_sql(
                f"CREATE TABLE {name} PARTITION OF messages FOR VALUES FROM ('{start} 00:00+00') TO ('{end} 00:00+00')"
            )
            created += 1
    return created
