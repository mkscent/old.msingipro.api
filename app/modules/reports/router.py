"""Report cards (`/v1/report-cards`), behind `module.report_cards`, plus the parents'
short link `/r/{code}` and the development file server `/files/{token}`."""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, UploadFile, status
from fastapi.responses import RedirectResponse, Response

from app.context import RequestContext, require, require_any, require_flag
from app.core.errors import ProblemError
from app.core.queue import get_queue
from app.core.storage import LocalStorage, content_type_for, get_storage
from app.modules.reports import service
from app.modules.reports.models import ReportCardTemplate
from app.modules.reports.schemas import BatchCreate, BatchOut, BrandingIn, BrandingOut, CardOut
from app.tenants.resolve import CurrentTenant, TenantDB

router = APIRouter(prefix="/v1/report-cards", tags=["report cards"], dependencies=[Depends(require_flag("module.report_cards"))])
public_router = APIRouter(tags=["report cards"])
files_router = APIRouter(include_in_schema=False)

Reader = Annotated[RequestContext, Depends(require("report_cards:read"))]
Generator = Annotated[RequestContext, Depends(require("report_cards:generate"))]
SchoolAdmin = Annotated[RequestContext, Depends(require("school:manage"))]
# The school admin edits branding but cannot read report cards; principal/deputy read it.
BrandingReader = Annotated[RequestContext, Depends(require_any("report_cards:read", "school:manage"))]


def _branding_out(row: ReportCardTemplate) -> BrandingOut:
    out = BrandingOut.model_validate(row)
    out.has_logo = row.logo_key is not None
    return out


@router.get("/branding")
async def get_branding(_: BrandingReader, db: TenantDB) -> BrandingOut:
    return _branding_out(await service.get_branding(db))


@router.put("/branding")
async def save_branding(body: BrandingIn, ctx: SchoolAdmin, db: TenantDB) -> BrandingOut:
    """School name, motto, contacts and principal's name printed on every card."""
    return _branding_out(await service.save_branding(db, ctx.principal.user_id, body))


@router.post("/branding/logo")
async def upload_logo(file: UploadFile, ctx: SchoolAdmin, db: TenantDB) -> BrandingOut:
    """PNG or JPEG, at most 512 KB."""
    data = await file.read(service.LOGO_MAX_BYTES + 1)
    return _branding_out(await service.save_logo(db, ctx.tenant.id, ctx.principal.user_id, data, file.content_type or ""))


@router.post("/batches", status_code=status.HTTP_202_ACCEPTED)
async def start_batch(body: BatchCreate, ctx: Generator, db: TenantDB, background: BackgroundTasks) -> BatchOut:
    """Generate the cards of a published exam for a stream, a class or everyone. Poll the batch."""
    batch = await service.start_batch(db, ctx.principal.user_id, body)
    background.add_task(get_queue().enqueue_job, service.JOB_NAME, str(ctx.tenant.id), str(batch.id), _job_id=f"report-cards:{batch.id}")
    return BatchOut.model_validate(batch, from_attributes=True)


@router.get("/batches/{batch_id}")
async def get_batch(batch_id: uuid.UUID, _: Reader, db: TenantDB) -> BatchOut:
    batch = await service.get_batch(db, batch_id)
    out = BatchOut.model_validate(batch, from_attributes=True)
    if batch.combined_key:
        out.combined_url = await get_storage().url(batch.combined_key, filename=f"report-cards-{batch_id}.pdf")
    return out


@router.get("")
async def list_cards(
    ctx: Reader, db: TenantDB, exam_id: uuid.UUID, stream_id: uuid.UUID | None = None, learner_id: uuid.UUID | None = None
) -> list[CardOut]:
    """Generated cards with a signed download link (15 minutes) and the parents' short link (30 days)."""
    rows = await service.card_urls(db, exam_id, ctx.tenant.slug, stream_id=stream_id, learner_id=learner_id)
    return [CardOut(**r) for r in rows]


@public_router.get("/r/{code}", response_class=RedirectResponse, status_code=status.HTTP_302_FOUND)
async def open_shared_card(code: str, tenant: CurrentTenant, db: TenantDB) -> RedirectResponse:
    """A parent's report-card link from an SMS. No login; the code is the credential."""
    if not 4 <= len(code) <= 16:
        raise ProblemError(404, "not_found", "This link is not valid")
    return RedirectResponse(await service.resolve_share(db, code), status_code=status.HTTP_302_FOUND)


@files_router.get("/files/{token}")
async def local_file(token: str) -> Response:
    """Serves signed links when STORAGE_BACKEND=local (development)."""
    storage = get_storage()
    claims = storage.verify(token) if isinstance(storage, LocalStorage) else None
    if claims is None:
        raise ProblemError(404, "not_found", "This link is not valid or has expired")
    data = await storage.get(claims["k"])
    if data is None:
        raise ProblemError(404, "not_found", "File not found")
    headers = {"Cache-Control": "private, max-age=60"}
    if claims.get("f"):
        headers["Content-Disposition"] = f'inline; filename="{claims["f"]}"'
    return Response(data, media_type=content_type_for(claims["k"]), headers=headers)

