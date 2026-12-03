"""Learner bulk import from .xlsx or .csv.

Flow: the file is uploaded once (kept in Redis for an hour) and its headers are
mapped to fields; a worker job then validates every row and, unless it is a dry
run, writes all of them in one transaction. Nothing is written if any row is
invalid, so a school never ends up with half an import. Writes are batched:
a 2,000-learner school is a handful of statements, not thousands.
"""

import asyncio
import csv
import io
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from redis.asyncio import Redis
from sqlalchemy import func, literal_column, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import transaction
from app.core.ids import uuid7
from app.core.logging import audit
from app.core.phone import normalize_ke_phone
from app.flags import service as flags
from app.jobs.models import Job
from app.modules.people.models import ClassEnrolment, Guardian, Learner, LearnerGuardian
from app.modules.people.service import lock_capacity
from app.modules.structure.models import AcademicYear, GradeLevel, Stream
from app.modules.structure.service import current_year_and_term
from app.tenants.resolve import TenantInfo

logger = logging.getLogger(__name__)

JOB_NAME = "import_learners"
JOB_KIND = "learner_import"
UPLOAD_TTL_S = 3600
MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000
MAX_REPORTED_ERRORS = 1000
BATCH = 500

# field -> (template header, required, help)
FIELDS: dict[str, tuple[str, bool, str]] = {
    "admission_no": ("Admission No", True, "Unique in the school"),
    "first_name": ("First Name", True, ""),
    "middle_name": ("Middle Name", False, ""),
    "last_name": ("Last Name", True, ""),
    "sex": ("Sex", True, "M or F"),
    "date_of_birth": ("Date of Birth", False, "YYYY-MM-DD or DD/MM/YYYY"),
    "class": ("Class", False, "e.g. Grade 7 or Form 2; with Stream, places the learner in the current year"),
    "stream": ("Stream", False, "e.g. East"),
    "admitted_on": ("Admitted On", False, "Date"),
    "upi": ("UPI", False, "NEMIS/KEMIS unique personal identifier"),
    "assessment_no": ("Assessment No", False, "KNEC assessment / index number"),
    "birth_cert_no": ("Birth Certificate No", False, ""),
    "special_needs": ("Special Needs", False, "Yes or No"),
    "special_needs_category": ("Special Needs Category", False, ""),
    "county": ("County", False, ""),
    "sub_county": ("Sub-County", False, ""),
    "ward": ("Ward", False, ""),
    "guardian1_name": ("Guardian 1 Name", False, ""),
    "guardian1_phone": ("Guardian 1 Phone", False, "07XX XXX XXX"),
    "guardian1_relationship": ("Guardian 1 Relationship", False, "e.g. Mother"),
    "guardian2_name": ("Guardian 2 Name", False, ""),
    "guardian2_phone": ("Guardian 2 Phone", False, ""),
    "guardian2_relationship": ("Guardian 2 Relationship", False, ""),
}

_ALIASES = {
    "adm": "admission_no", "adm_no": "admission_no", "admission": "admission_no", "admission_number": "admission_no",
    "firstname": "first_name", "first": "first_name", "othernames": "middle_name", "other_names": "middle_name",
    "middlename": "middle_name", "surname": "last_name", "lastname": "last_name", "last": "last_name",
    "gender": "sex", "dob": "date_of_birth", "birth_date": "date_of_birth", "grade": "class", "form": "class",
    "class_name": "class", "stream_name": "stream", "date_of_admission": "admitted_on", "admission_date": "admitted_on",
    "index_no": "assessment_no", "index_number": "assessment_no", "knec_no": "assessment_no", "assessment_number": "assessment_no",
    "nemis_upi": "upi", "birth_cert": "birth_cert_no", "birth_certificate": "birth_cert_no",
    "birth_certificate_number": "birth_cert_no", "sne": "special_needs", "subcounty": "sub_county",
    "parent_name": "guardian1_name", "parent_phone": "guardian1_phone", "guardian_name": "guardian1_name",
    "guardian_phone": "guardian1_phone", "guardian_relationship": "guardian1_relationship", "relationship": "guardian1_relationship",
}


def upload_keys(tenant_id: uuid.UUID, upload_id: uuid.UUID) -> tuple[str, str]:
    base = f"t:{tenant_id}:upload:{upload_id}"
    return f"{base}:data", f"{base}:meta"


def normalize_header(header: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(header or "").strip().lower()).strip("_")


_BY_LABEL = {normalize_header(label): f for f, (label, _, _) in FIELDS.items()}


def suggest_mapping(headers: list[str]) -> dict[str, str | None]:
    """File header -> field (or None to ignore). Each field is used at most once."""
    used: set[str] = set()
    mapping: dict[str, str | None] = {}
    for h in headers:
        key = normalize_header(h)
        f = key if key in FIELDS else _BY_LABEL.get(key) or _ALIASES.get(key)
        mapping[h] = f if f and f not in used else None
        if f:
            used.add(f)
    return mapping


# ---------------------------------------------------------------- reading files


class FileError(ValueError):
    pass


def read_table(data: bytes, filename: str) -> tuple[list[str], list[list[Any]]]:
    """Headers and data rows (blank rows dropped). CPU-bound: call from a thread."""
    name = filename.lower()
    if name.endswith(".xlsx"):
        try:
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as exc:
            raise FileError("This is not a readable .xlsx file") from exc
        rows = [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
        wb.close()
    elif name.endswith(".csv"):
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.reader(io.StringIO(text), dialect))
    else:
        raise FileError("Upload an .xlsx or .csv file")

    rows = [r for r in rows if any(v not in (None, "") and str(v).strip() for v in r)]
    if not rows:
        raise FileError("The file is empty")
    headers = [str(h).strip() if h is not None else "" for h in rows[0]]
    if len(rows) - 1 > MAX_ROWS:
        raise FileError(f"At most {MAX_ROWS} learners per import; split the file")
    return headers, rows[1:]


# ---------------------------------------------------------------- parsing rows


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    s = str(value).strip()
    return s or None


def _date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError("Use YYYY-MM-DD or DD/MM/YYYY")


_SEX = {"m": "M", "male": "M", "boy": "M", "f": "F", "female": "F", "girl": "F"}
_YES = {"yes", "y", "true", "1"}
_NO = {"no", "n", "false", "0"}


@dataclass
class ParsedRow:
    row: int
    learner: dict[str, Any]
    class_key: str | None
    stream_name: str | None
    guardians: list[dict[str, str]] = field(default_factory=list)


def class_keys(level: GradeLevel) -> set[str]:
    return {level.code.lower(), level.name.lower(), level.name.lower().replace(" ", "")}


def parse_row(row_no: int, values: dict[str, Any], headers: dict[str, str]) -> tuple[ParsedRow | None, list[dict[str, Any]]]:
    """`values` is field -> raw cell; `headers` maps field -> file header (for error messages)."""
    errors: list[dict[str, Any]] = []

    def err(f: str, message: str) -> None:
        errors.append({"row": row_no, "column": headers.get(f, f), "value": _text(values.get(f)), "message": message})

    learner: dict[str, Any] = {}
    for f in ("admission_no", "first_name", "middle_name", "last_name", "upi", "assessment_no", "birth_cert_no",
              "special_needs_category", "county", "sub_county", "ward"):
        v = _text(values.get(f))
        if v is not None and len(v) > 60:
            err(f, "Too long (max 60 characters)")
            v = None
        learner[f] = v
    for f, (_, required, _) in FIELDS.items():
        if required and not _text(values.get(f)):
            err(f, "Required")
    if learner["admission_no"]:
        learner["admission_no"] = learner["admission_no"].upper()

    sex = _text(values.get("sex"))
    if sex:
        learner["sex"] = _SEX.get(sex.lower())
        if learner["sex"] is None:
            err("sex", "Use M or F")
    for f in ("date_of_birth", "admitted_on"):
        v = values.get(f)
        learner[f] = None
        if _text(v):
            try:
                learner[f] = _date(v)
            except ValueError as exc:
                err(f, str(exc))
    sn = _text(values.get("special_needs"))
    learner["special_needs"] = False
    if sn:
        if sn.lower() in _YES:
            learner["special_needs"] = True
        elif sn.lower() not in _NO:
            err("special_needs", "Use Yes or No")

    class_key, stream_name = _text(values.get("class")), _text(values.get("stream"))
    if bool(class_key) != bool(stream_name):
        err("class" if not class_key else "stream", "Give both Class and Stream, or neither")

    guardians = []
    for n in ("1", "2"):
        name, phone, rel = (_text(values.get(f"guardian{n}_{k}")) for k in ("name", "phone", "relationship"))
        if not (name or phone or rel):
            continue
        normalized = normalize_ke_phone(phone) if phone else None
        if not name:
            err(f"guardian{n}_name", "Required when a guardian is given")
        if not phone:
            err(f"guardian{n}_phone", "Required when a guardian is given")
        elif normalized is None:
            err(f"guardian{n}_phone", "Not a Kenyan mobile number")
        if name and normalized:
            guardians.append({"name": name[:120], "phone": normalized, "relationship": (rel or "guardian").lower()[:30]})
    if guardians:
        guardians[0]["is_primary"] = "1"

    if errors:
        return None, errors
    return ParsedRow(row_no, learner, class_key.lower() if class_key else None, stream_name.lower() if stream_name else None, guardians), []


# ---------------------------------------------------------------- validate + write


async def run_import(
    db: AsyncSession,
    headers: list[str],
    rows: list[list[Any]],
    mapping: dict[str, str | None],
    *,
    dry_run: bool,
    on_existing: str,
    max_learners: Any,
) -> dict[str, Any]:
    if not dry_run and max_learners is not None:
        await lock_capacity(db)
    field_col = {f: headers.index(h) for h, f in mapping.items() if f and h in headers}
    field_header = {f: h for h, f in mapping.items() if f}
    errors: list[dict[str, Any]] = []
    missing = [FIELDS[f][0] for f, (_, req, _) in FIELDS.items() if req and f not in field_col]
    if missing:
        return {"rows": len(rows), "valid": 0, "errors": [{"row": 1, "column": None, "value": None,
                "message": f"No column mapped to: {', '.join(missing)}"}], "error_count": 1}

    parsed: list[ParsedRow] = []
    for i, raw in enumerate(rows, start=2):  # row 1 is the header
        values = {f: (raw[c] if c < len(raw) else None) for f, c in field_col.items()}
        row, row_errors = parse_row(i, values, field_header)
        errors.extend(row_errors)
        if row:
            parsed.append(row)

    # Duplicates inside the file.
    for f in ("admission_no", "upi", "assessment_no"):
        seen: dict[str, int] = {}
        for r in parsed:
            v = r.learner.get(f)
            if v and v in seen:
                errors.append({"row": r.row, "column": field_header.get(f, f), "value": v,
                               "message": f"Duplicate of row {seen[v]}"})
            elif v:
                seen[v] = r.row

    # Classes and streams.
    streams = (
        await db.execute(select(Stream.id, Stream.name, GradeLevel).join(GradeLevel).where(Stream.is_active, GradeLevel.is_active))
    ).all()
    stream_ids: dict[tuple[str, str], uuid.UUID] = {}
    for sid, sname, level in streams:
        for key in class_keys(level):
            stream_ids[(key, sname.lower())] = sid
    year_id, _ = await current_year_and_term(db)
    for r in parsed:
        r.learner["current_stream_id"] = None
        if r.class_key:
            sid = stream_ids.get((r.class_key, r.stream_name or "")) or stream_ids.get((r.class_key.replace(" ", ""), r.stream_name or ""))
            if sid is None:
                errors.append({"row": r.row, "column": field_header.get("stream", "Stream"), "value": f"{r.class_key} {r.stream_name}",
                               "message": "No such active class and stream"})
            elif year_id is None:
                errors.append({"row": r.row, "column": field_header.get("class", "Class"), "value": r.class_key,
                               "message": "Set up the current academic year before placing learners"})
            r.learner["current_stream_id"] = sid

    # Against existing learners.
    adm_nos = [r.learner["admission_no"] for r in parsed]
    existing = set((await db.scalars(select(Learner.admission_no).where(Learner.admission_no.in_(adm_nos)))).all()) if adm_nos else set()
    for f in ("upi", "assessment_no"):
        col = getattr(Learner, f)
        vals = [r.learner[f] for r in parsed if r.learner.get(f)]
        if not vals:
            continue
        taken = dict((await db.execute(select(col, Learner.admission_no).where(col.in_(vals)))).all())
        for r in parsed:
            v = r.learner.get(f)
            if v in taken and taken[v] != r.learner["admission_no"]:
                errors.append({"row": r.row, "column": field_header.get(f, f), "value": v,
                               "message": f"Already used by learner {taken[v]}"})

    new_rows = [r for r in parsed if r.learner["admission_no"] not in existing]
    old_rows = [r for r in parsed if r.learner["admission_no"] in existing]
    if max_learners is not None:
        active = await db.scalar(select(func.count()).select_from(Learner).where(Learner.status == "active"))
        if active + len(new_rows) > int(max_learners):
            errors.append({"row": None, "column": None, "value": None,
                           "message": f"Your plan allows {max_learners} active learners; this import would make {active + len(new_rows)}"})

    errors.sort(key=lambda e: (e["row"] or 0))
    result: dict[str, Any] = {
        "rows": len(rows),
        "valid": len(rows) - len({e["row"] for e in errors if e["row"]}),
        "new": len(new_rows),
        "existing": len(old_rows),
        "on_existing": on_existing,
        "error_count": len(errors),
        "errors": errors[:MAX_REPORTED_ERRORS],
        "created": 0,
        "updated": 0,
        "skipped": 0,
        "dry_run": dry_run,
    }
    if errors or dry_run:
        return result

    to_write = parsed if on_existing == "update" else new_rows
    result["skipped"] = 0 if on_existing == "update" else len(old_rows)
    learner_ids: dict[str, uuid.UUID] = {}
    inserted: set[str] = set()
    # On update, only the columns an import supplies; others (photo, status, placement) are left alone.
    update_cols = [c for c in field_col if c in Learner.__table__.c and c != "admission_no"]
    for start in range(0, len(to_write), BATCH):
        chunk = to_write[start:start + BATCH]
        stmt = pg_insert(Learner).values([{"id": uuid7(), "status": "active", **r.learner} for r in chunk])
        if on_existing == "update":
            stmt = stmt.on_conflict_do_update(
                index_elements=[Learner.admission_no],
                set_={c: stmt.excluded[c] for c in update_cols} | {"updated_at": func.now()},
            )
        else:
            stmt = stmt.on_conflict_do_nothing(index_elements=[Learner.admission_no])
        returned = await db.execute(stmt.returning(Learner.id, Learner.admission_no, literal_column("xmax = 0").label("inserted")))
        for lid, adm, was_inserted in returned:
            learner_ids[adm] = lid
            if was_inserted:
                inserted.add(adm)
    result["created"] = len(inserted)
    result["updated"] = len(learner_ids) - len(inserted)

    # Placements for new learners only; existing learners keep their placement history.
    year = await db.get(AcademicYear, year_id) if year_id else None
    placements = [
        {"id": uuid7(), "learner_id": learner_ids[r.learner["admission_no"]], "academic_year_id": year.id,
         "stream_id": r.learner["current_stream_id"], "reason": "admission",
         "starts_on": r.learner["admitted_on"] or date.today()}
        for r in to_write
        if year and r.learner.get("current_stream_id") and r.learner["admission_no"] in inserted
    ]
    for start in range(0, len(placements), BATCH):
        await db.execute(pg_insert(ClassEnrolment).values(placements[start:start + BATCH]))

    # Guardians, deduplicated by phone across the file and the school.
    by_phone: dict[str, dict[str, str]] = {}
    for r in to_write:
        for g in r.guardians:
            by_phone.setdefault(g["phone"], g)
    guardian_ids: dict[str, uuid.UUID] = {}
    phones = list(by_phone)
    for start in range(0, len(phones), BATCH):
        chunk = [by_phone[p] for p in phones[start:start + BATCH]]
        stmt = pg_insert(Guardian).values([{"id": uuid7(), "name": g["name"], "phone": g["phone"]} for g in chunk])
        stmt = stmt.on_conflict_do_update(index_elements=[Guardian.phone], set_={"updated_at": func.now()})
        for gid, phone in await db.execute(stmt.returning(Guardian.id, Guardian.phone)):
            guardian_ids[phone] = gid
    links = [
        {"learner_id": learner_ids[r.learner["admission_no"]], "guardian_id": guardian_ids[g["phone"]],
         "relationship": g["relationship"], "is_primary_contact": bool(g.get("is_primary")), "is_fee_payer": False}
        for r in to_write
        if r.learner["admission_no"] in learner_ids
        for g in r.guardians
    ]
    for start in range(0, len(links), BATCH):
        await db.execute(pg_insert(LearnerGuardian).values(links[start:start + BATCH]).on_conflict_do_nothing())
    result["guardians_linked"] = len(links)
    return result


# ---------------------------------------------------------------- template


def build_template(stream_labels: list[tuple[str, str]]) -> bytes:
    """An .xlsx with the expected columns, one example row and an instructions sheet
    listing this school's classes and streams."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Learners"
    ws.append([label for label, _, _ in FIELDS.values()])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    example_class, example_stream = stream_labels[0] if stream_labels else ("Grade 7", "East")
    ws.append(["ADM/0001", "Jane", "", "Wanjiru", "F", "2013-04-21", example_class, example_stream, "", "", "", "", "No",
               "", "Nairobi", "", "", "Mary Wanjiru", "0712345678", "Mother", "", "", ""])
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = max(14, len(str(col[0].value)) + 2)

    info = wb.create_sheet("Instructions")
    info.append(["Column", "Required", "Notes"])
    for cell in info[1]:
        cell.font = Font(bold=True)
    for label, required, note in FIELDS.values():
        info.append([label, "Yes" if required else "", note])
    info.append([])
    info.append(["Classes and streams in this school"])
    info[info.max_row][0].font = Font(bold=True)
    for cls, stream in stream_labels:
        info.append([cls, stream])
    info.column_dimensions["A"].width = 26
    info.column_dimensions["C"].width = 70

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# ---------------------------------------------------------------- worker job


async def _finish(job_id: uuid.UUID, schema_name: str, **values: Any) -> None:
    async with transaction(schema_name) as db:
        await db.execute(update(Job).where(Job.id == job_id).values(finished_at=func.now(), **values))


async def run_job(queue: Redis, tenant: TenantInfo, job_id: uuid.UUID) -> None:
    """Validate (and unless a dry run, write) one upload. The import and the job's
    result commit together; on any failure the job is marked failed and nothing is written."""
    async with transaction(tenant.schema_name) as db:
        job = await db.get(Job, job_id, with_for_update=True)
        if job is None or job.status != "queued":
            return  # already handled (e.g. ARQ re-ran it after a worker restart)
        job.status, job.started_at = "running", func.now()
        params, actor = job.params, job.created_by

    data_key, meta_key = upload_keys(tenant.id, uuid.UUID(params["upload_id"]))
    data = await queue.get(data_key)
    if data is None:
        await _finish(job_id, tenant.schema_name, status="failed", error="The upload expired; upload the file again")
        return
    values = (await flags.get_snapshot(tenant.id, tenant.plan)).for_user(actor)
    if not values.get("module.students"):
        await _finish(job_id, tenant.schema_name, status="failed", error="Learner records are not enabled for this school")
        return

    try:
        headers, rows = await asyncio.to_thread(read_table, data, params["filename"])
        async with transaction(tenant.schema_name) as db:
            result = await run_import(
                db, headers, rows, params["mapping"],
                dry_run=params["dry_run"], on_existing=params["on_existing"],
                max_learners=values.get("limits.max_learners"),
            )
            await db.execute(
                update(Job).where(Job.id == job_id).values(status="succeeded", result=result, finished_at=func.now())
            )
    except Exception as exc:
        logger.exception("learners.import_failed job_id=%s", job_id)
        message = str(exc) if isinstance(exc, FileError) else "The import failed; nothing was saved. Try again or contact support."
        await _finish(job_id, tenant.schema_name, status="failed", error=message)
        return

    if not params["dry_run"] and not result["error_count"]:
        await queue.delete(data_key, meta_key)
        audit("learners.imported", actor=actor, job_id=job_id, created=result["created"],
              updated=result["updated"], skipped=result["skipped"])
    logger.info("learners.import_done job_id=%s dry_run=%s rows=%d errors=%d",
                job_id, params["dry_run"], result["rows"], result["error_count"])
