# API changes requested by the web app

Changes the frontend (../msingipro) needs. Each item says what is wrong today, the change, and
what the web app does once it lands. Remove an item when it ships.

## 1. Report-card branding: the school admin cannot read it (blocking)

**Today** (`app/modules/reports/router.py`):

- `GET /v1/report-cards/branding` needs `report_cards:read`.
- `PUT /v1/report-cards/branding` and `POST /v1/report-cards/branding/logo` need `school:manage`.
- `SCHOOL_ADMIN` (`app/tenants/permissions.py`) has `school:manage` but not `report_cards:read`;
  principal and deputy have `report_cards:read` but not `school:manage`.

So with the default roles nobody can both load and save branding: the admin's form cannot load,
and the principal/deputy can see it but get 403 on save.

**Change:** let `GET /branding` accept either permission. `require()` takes one permission, so add
an any-of variant:

```python
# app/context.py
def require_any(*permissions: str) -> Callable[[RequestContext], Awaitable[RequestContext]]:
    async def check(ctx: Ctx) -> RequestContext:
        if not any(ctx.principal.has(p) for p in permissions):
            raise ProblemError(403, "forbidden", f"Missing permission: one of {', '.join(permissions)}")
        return ctx

    return check
```

```python
# app/modules/reports/router.py
BrandingReader = Annotated[RequestContext, Depends(require_any("report_cards:read", "school:manage"))]

@router.get("/branding")
async def get_branding(_: BrandingReader, db: TenantDB) -> BrandingOut: ...
```

Keep the router's `module.report_cards` flag dependency as is. Add a test: the school admin gets
200 on `GET /branding` and `PUT /branding`; a teacher gets 403 on both.

**Rejected alternative:** giving `SCHOOL_ADMIN` `report_cards:read`. It would also let the admin
read every learner's report card, which goes beyond managing the school's setup.

**Web app afterwards:** the Branding form moves to School setup (gated on `school:manage`), so
the admin does not need the Report cards area at all.

## 2. Exam results rows carry the remarks (done, not committed)

`ResultRow` gained `class_teacher_remark` and `principal_remark`. They are filled by
`GET /v1/exams/{id}/results` (outer join on `result_remarks`) and empty on
`GET /v1/learners/{id}/results`. Without them the remarks editor cannot show saved remarks, and
saving could wipe them. Files: `app/modules/results/schemas.py`, `app/modules/results/service.py`.
Needs a test and a commit.

## 3. Say which streams the signed-in user is class teacher of (nice to have)

The remarks editor cannot tell which streams a class teacher may write for: `/v1/me` has no staff
id, and `StreamOut.class_teacher_id` is a staff id. Today the API answers
`403 not_class_teacher` after the user has typed the remarks.

**Change:** add `class_teacher_of: list[uuid.UUID]` (stream ids) to `MeOut`, or `staff_id` so the
web app can match `class_teacher_id`.

**Web app afterwards:** class-teacher remark fields are only editable for those streams, and the
results page opens on the teacher's own stream.

## 4. The marks grid lists learners for teachers who are not allocated (privacy)

`GET /v1/exams/{id}/papers/{paper_id}/marks` returns every row with `editable: false` when a
teacher has no allocation for the subject, or asks for a stream they are not allocated to. That
shows other streams' learners and marks to them.

**Change:** in `marks_grid`, when `_allowed_streams` returns a set (not `None`), filter the rows
to those streams. If the set is empty, return `403 not_allocated`, as `save_marks` does.

**Web app afterwards:** it already explains "not allocated"; it will show that on the 403
instead of an empty, read-only grid.
