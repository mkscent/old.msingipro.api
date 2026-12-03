"""SMS (`/v1/messages`, `/v1/message-templates`, `/v1/sms-wallet`, `/v1/opt-outs`) behind
`module.sms`; the platform's wallet and sender-ID admin; and the delivery-report webhook."""

import hmac
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request, Response, status
from sqlalchemy import delete, select

from app.context import RequestContext, require, require_flag
from app.core import idempotency
from app.core.config import get_settings
from app.core.db import transaction
from app.core.errors import ProblemError
from app.core.logging import audit
from app.core.pagination import Page, PageParams, page_params
from app.core.queue import get_queue
from app.core.redis import get_redis
from app.modules.sms import service
from app.modules.sms.models import CAMPAIGN_KINDS, MESSAGE_STATUSES, OptOut
from app.modules.sms.schemas import (
    CampaignOut,
    MessageOut,
    OptOutIn,
    OptOutOut,
    PreviewIn,
    PreviewOut,
    SendIn,
    SenderIdIn,
    TemplateIn,
    TemplateOut,
    WalletCredit,
    WalletOut,
    WalletTransactionOut,
)
from app.platform.deps import SuperAdmin
from app.tenants.resolve import TenantDB, load_tenant_by_id

router = APIRouter(prefix="/v1", tags=["sms"], dependencies=[Depends(require_flag("module.sms"))])
admin_router = APIRouter(prefix="/admin/v1/tenants/{tenant_id}/sms", tags=["platform sms"])
webhook_router = APIRouter(tags=["webhooks"])

Sender = Annotated[RequestContext, Depends(require("sms:send"))]
Params = Annotated[PageParams, Depends(page_params)]


# ---------------------------------------------------------------- school


@router.get("/sms-wallet")
async def get_wallet(ctx: Sender, db: TenantDB) -> WalletOut:
    """Balance in SMS units (one unit = one 160-character message) and the latest transactions."""
    balance, sender, recent = await service.wallet(db)
    return WalletOut(
        balance=balance, sender_id=sender or get_settings().sms_shared_sender_id,
        recent=[WalletTransactionOut.model_validate(t) for t in recent],
    )


@router.post("/messages/preview")
async def preview(body: PreviewIn, _: Sender) -> PreviewOut:
    """Length, units and encoding of a text (for the live counter); emoji switch to UCS-2 (70 per unit)."""
    return service.preview(body.body)


@router.post("/messages", status_code=status.HTTP_202_ACCEPTED, response_model=CampaignOut)
async def send(
    body: SendIn,
    ctx: Sender,
    db: TenantDB,
    background: BackgroundTasks,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=80)],
) -> Response:
    """Queue an SMS to an audience. The wallet is charged when the worker expands it; a short
    balance fails the send with nothing charged. Repeating a request with the same
    `Idempotency-Key` within 24 hours returns the first response instead of sending again."""
    redis = get_redis()
    key = f"t:{ctx.tenant.id}:idem:{ctx.principal.user_id}:{idempotency_key}"
    replay = await idempotency.claim(redis, key)
    if replay is not None:
        return Response(replay, status_code=status.HTTP_202_ACCEPTED, media_type="application/json",
                        headers={"Idempotent-Replayed": "true"})
    try:
        campaign = await service.start_send(db, ctx.principal.user_id, body)
    except Exception:
        await idempotency.release(redis, key)
        raise
    out = CampaignOut.model_validate(campaign).model_dump_json()
    # After commit.
    background.add_task(idempotency.store, redis, key, out)
    background.add_task(service.enqueue_campaign, get_queue(), ctx.tenant.id, campaign.id)
    return Response(out, status_code=status.HTTP_202_ACCEPTED, media_type="application/json")


@router.get("/messages")
async def list_campaigns(
    _: Sender, db: TenantDB, params: Params,
    kind: Annotated[str | None, Query(pattern=f"^({'|'.join(CAMPAIGN_KINDS)})$")] = None,
) -> Page[CampaignOut]:
    return await service.list_campaigns(db, params, kind)


@router.get("/messages/{campaign_id}")
async def get_campaign(campaign_id: uuid.UUID, _: Sender, db: TenantDB) -> CampaignOut:
    """Status and message counts by delivery status."""
    return await service.campaign_detail(db, campaign_id)


@router.get("/messages/{campaign_id}/recipients")
async def campaign_recipients(
    campaign_id: uuid.UUID, _: Sender, db: TenantDB, params: Params,
    status_: Annotated[str | None, Query(alias="status", pattern=f"^({'|'.join(MESSAGE_STATUSES)})$")] = None,
) -> Page[MessageOut]:
    return await service.recipients(db, campaign_id, params, status_)


@router.get("/message-templates")
async def list_templates(_: Sender, db: TenantDB) -> list[TemplateOut]:
    return [_template_out(t) for t in await service.list_templates(db)]


@router.post("/message-templates", status_code=status.HTTP_201_CREATED)
async def create_template(body: TemplateIn, ctx: Sender, db: TenantDB) -> TemplateOut:
    """Placeholders: {learner_first_name}, {learner_name}, {admission_no}, {guardian_name}, {stream},
    {school_name}, {exam_name}, {mean_grade}, {mean_points}, {position}, {link}, {staff_first_name},
    {missing_count}. A `results` or `missing_marks` template replaces the built-in text."""
    return _template_out(await service.save_template(db, ctx.principal.user_id, body))


@router.put("/message-templates/{template_id}")
async def update_template(template_id: uuid.UUID, body: TemplateIn, ctx: Sender, db: TenantDB) -> TemplateOut:
    return _template_out(await service.save_template(db, ctx.principal.user_id, body, template_id))


@router.delete("/message-templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_template(template_id: uuid.UUID, _: Sender, db: TenantDB) -> None:
    await service.delete_template(db, template_id)


def _template_out(row: Any) -> TemplateOut:
    out = TemplateOut.model_validate(row)
    out.units = service.preview(row.body).units
    return out


@router.get("/opt-outs")
async def list_opt_outs(_: Sender, db: TenantDB) -> list[OptOutOut]:
    """Phones excluded from announcements (results and reminders still go)."""
    return [OptOutOut.model_validate(o) for o in await db.scalars(select(OptOut).order_by(OptOut.created_at.desc()))]


@router.post("/opt-outs", status_code=status.HTTP_204_NO_CONTENT)
async def add_opt_out(body: OptOutIn, ctx: Sender, db: TenantDB) -> None:
    await service.add_opt_out(db, ctx.principal.user_id, body.phone, "staff")
    audit("sms.opt_out_added", actor=ctx.principal.user_id, phone=body.phone)


@router.delete("/opt-outs/{phone}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_opt_out(phone: str, ctx: Sender, db: TenantDB) -> None:
    await db.execute(delete(OptOut).where(OptOut.phone == phone))
    audit("sms.opt_out_removed", actor=ctx.principal.user_id, phone=phone)


# ---------------------------------------------------------------- platform admin


async def _tenant_schema(tenant_id: uuid.UUID) -> str:
    info = await load_tenant_by_id(tenant_id)
    if info is None or info.status in ("provisioning", "closed"):
        raise ProblemError(404, "tenant_not_found", "No such school")
    return info.schema_name


@admin_router.get("")
async def admin_wallet(tenant_id: uuid.UUID, _: SuperAdmin) -> WalletOut:
    async with transaction(await _tenant_schema(tenant_id)) as db:
        balance, sender, recent = await service.wallet(db)
        return WalletOut(balance=balance, sender_id=sender, recent=[WalletTransactionOut.model_validate(t) for t in recent])


@admin_router.post("/credit")
async def credit_wallet(tenant_id: uuid.UUID, body: WalletCredit, principal: SuperAdmin) -> WalletOut:
    """Add units to a school's wallet (manual top-up until M-Pesa top-ups arrive)."""
    async with transaction(await _tenant_schema(tenant_id)) as db:
        await service.change_balance(db, "topup", body.units, reference=body.reference)
        balance, sender, recent = await service.wallet(db)
    audit("sms.wallet_credited", actor=f"p:{principal.user.id}", tenant_id=tenant_id, units=body.units, reference=body.reference)
    return WalletOut(balance=balance, sender_id=sender, recent=[WalletTransactionOut.model_validate(t) for t in recent])


@admin_router.put("/sender-id", status_code=status.HTTP_204_NO_CONTENT)
async def set_sender_id(tenant_id: uuid.UUID, body: SenderIdIn, principal: SuperAdmin) -> None:
    """Activate a sender ID the aggregator has approved for this school."""
    async with transaction(await _tenant_schema(tenant_id)) as db:
        await service.set_sender_id(db, body.sender_id)
    audit("sms.sender_id_set", actor=f"p:{principal.user.id}", tenant_id=tenant_id, sender_id=body.sender_id)


# ---------------------------------------------------------------- delivery reports


@webhook_router.post("/v1/webhooks/sms/{provider}/dlr/{secret}")
async def delivery_report(provider: str, secret: str, request: Request) -> dict[str, bool]:
    """Provider delivery reports. Checked (secret path segment, IP allow-list), queued, and
    acknowledged at once; a worker applies them."""
    settings = get_settings()
    if not settings.sms_webhook_secret or not hmac.compare_digest(secret, settings.sms_webhook_secret):
        raise ProblemError(404, "not_found", "Not Found")
    allowed = {ip.strip() for ip in settings.sms_webhook_allowed_ips.split(",") if ip.strip()}
    if allowed and (request.client is None or request.client.host not in allowed):
        raise ProblemError(403, "forbidden", "Not an allowed sender")
    if provider not in service.DLR_STATUSES:
        raise ProblemError(404, "not_found", "Not Found")
    if request.headers.get("content-type", "").startswith("application/json"):
        payload = await request.json()
    else:
        payload = dict(await request.form())
    if not isinstance(payload, dict) or not payload.get("id"):
        raise ProblemError(422, "invalid_report", "Missing message id")
    await get_queue().enqueue_job(service.DLR_JOB, provider, {k: str(v) for k, v in payload.items()})
    return {"ok": True}
