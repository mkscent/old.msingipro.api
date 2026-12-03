"""Run: .venv/bin/python -m unittest discover -s tests -v

Set RUN_DATABASE_TESTS=1 to also exercise HTTP and SQL against local PostgreSQL.
Each integration test creates and drops a uniquely named disposable database;
the configured DATABASE_URL supplies only the server credentials. No school
data in the configured database is changed. Requires CREATEDB permission.
"""

import asyncio
import os
import unittest
import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, patch

import asyncpg
import httpx
from fastapi import FastAPI
from sqlalchemy import func, select, update
from sqlalchemy.engine import make_url

from app.auth import service as auth
from app.auth.deps import current_principal
from app.core import db
from app.core.config import get_settings
from app.core.errors import ProblemError, register_error_handlers
from app.core.migrations import head_revision, upgrade_platform, upgrade_tenant_schema
from app.flags import service as flags
from app.jobs.models import Job
from app.modules.exams.models import Exam
from app.modules.parents.router import router
from app.modules.people import importer, service as people
from app.modules.people.models import Guardian, Learner, LearnerGuardian
from app.modules.people.schemas import LearnerCreate
from app.modules.reports.models import ReportCard, ReportCardBatch
from app.modules.results.models import Result, ResultRemark, ResultSnapshot
from app.modules.structure.models import AcademicYear, GradeLevel, Stream, Term
from app.platform.models import Tenant
from app.tenants import service as tenants
from app.tenants.models import User, UserRole
from app.tenants.resolve import TenantInfo, current_tenant, effective_tenant


class TrialDeadlineTests(unittest.TestCase):
    def setUp(self):
        self.tenant = TenantInfo(uuid.uuid4(), "school", "tenant_school", "trial", "standard", "head",
                                 datetime.now(UTC) - timedelta(seconds=1))

    def test_expired_trial_is_free_without_worker(self):
        effective = effective_tenant(self.tenant)
        self.assertEqual((effective.status, effective.plan), ("active", "free"))

    def test_future_trial_retains_standard(self):
        tenant = replace(self.tenant, trial_ends_at=datetime.now(UTC) + timedelta(days=1))
        self.assertEqual(effective_tenant(tenant).plan, "standard")

    def test_paid_and_suspended_schools_are_not_downgraded(self):
        for status in ("active", "suspended"):
            tenant = replace(self.tenant, status=status, plan="premium")
            self.assertEqual(effective_tenant(tenant), tenant)

    def test_cached_deadline_round_trips(self):
        cached = TenantInfo.from_json(self.tenant.to_json())
        self.assertEqual(cached, self.tenant)
        self.assertEqual(effective_tenant(cached).plan, "free")


@unittest.skipUnless(os.environ.get("RUN_DATABASE_TESTS") == "1", "set RUN_DATABASE_TESTS=1 for disposable PostgreSQL tests")
class DatabaseCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.database_name = "msingi_phase3_" + uuid.uuid4().hex
        base_url = make_url(get_settings().database_url)
        self.admin_dsn = base_url.set(drivername="postgresql").render_as_string(hide_password=False)
        conn = await asyncpg.connect(self.admin_dsn)
        try:
            await conn.execute(f'CREATE DATABASE "{self.database_name}"')
        finally:
            await conn.close()
        self.addAsyncCleanup(self.cleanup_database)
        test_url = base_url.set(database=self.database_name).render_as_string(hide_password=False)
        settings = get_settings().model_copy(update={"database_url": test_url})
        engine = db.init_engine(settings)
        flags.clear_local()
        await upgrade_platform(engine)
        async with engine.begin() as conn:
            await upgrade_tenant_schema(conn, "tenant_phase3")
            await upgrade_tenant_schema(conn, "tenant_other")
        self.tenant = TenantInfo(uuid.uuid4(), "phase3", "tenant_phase3", "active", "standard", head_revision("tenant"))
        self.admin_id, self.guardian_id, self.own_id, self.other_id = [uuid.uuid4() for _ in range(4)]
        async with db.transaction() as session:
            session.add(Tenant(id=self.tenant.id, slug="phase3", schema_name="tenant_phase3", name="Test school",
                               school_type="private", plan="standard", status="active", schema_version=self.tenant.schema_version))
        async with db.transaction(self.tenant.schema_name) as session:
            session.add(User(id=self.admin_id, name="Admin", phone="+254712000001", status="active"))
            session.add_all([
                Learner(id=self.own_id, admission_no="OWN", first_name="Own", last_name="Learner", sex="F"),
                Learner(id=self.other_id, admission_no="OTHER", first_name="Other", last_name="Learner", sex="M"),
                Guardian(id=self.guardian_id, name="Parent", phone="+254712000002"),
            ])
            await session.flush()
            session.add(LearnerGuardian(learner_id=self.own_id, guardian_id=self.guardian_id, relationship="mother"))
        self.principal = auth.Principal(self.tenant, self.admin_id, uuid.uuid4(), frozenset({"school_admin"}),
                                        frozenset({"users:manage"}))
        self.app = FastAPI()
        register_error_handlers(self.app)
        self.app.include_router(router)

        async def tenant_dependency():
            return self.tenant

        async def principal_dependency():
            return self.principal

        self.app.dependency_overrides[current_tenant] = tenant_dependency
        self.app.dependency_overrides[current_principal] = principal_dependency
        self.redis_patch = patch("app.modules.parents.router.get_redis", return_value=AsyncMock())
        self.redis_patch.start()
        self.addCleanup(self.redis_patch.stop)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://school.test")
        self.addAsyncCleanup(self.client.aclose)

    async def cleanup_database(self):
        await db.dispose_engine()
        flags.clear_local()
        conn = await asyncpg.connect(self.admin_dsn)
        try:
            await conn.execute(f'DROP DATABASE "{self.database_name}" WITH (FORCE)')
        finally:
            await conn.close()

    async def enable_parent(self):
        response = await self.client.post(f"/v1/guardians/{self.guardian_id}/portal-account")
        self.assertEqual(response.status_code, 200, response.text)
        return uuid.UUID(response.json()["user_id"])

    def as_parent(self, user_id):
        self.principal = auth.Principal(self.tenant, user_id, uuid.uuid4(), frozenset({"parent"}),
                                        frozenset({"own_learners:read"}))


class Phase3DatabaseTests(DatabaseCase):
    async def test_parent_links_permissions_gating_and_revocation(self):
        user_id = await self.enable_parent()
        self.assertEqual(await self.enable_parent(), user_id)
        admin = self.principal
        self.principal = replace(admin, roles=frozenset({"teacher"}), permissions=frozenset({"learners:read"}))
        self.assertEqual((await self.client.get("/v1/parent/learners")).status_code, 403)
        self.as_parent(user_id)
        self.principal = replace(self.principal, is_support=True)
        self.assertEqual((await self.client.get("/v1/parent/learners")).status_code, 403)
        self.as_parent(user_id)
        response = await self.client.get("/v1/parent/learners")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([r["id"] for r in response.json()["items"]], [str(self.own_id)])
        self.assertEqual((await self.client.get(f"/v1/parent/learners/{self.own_id}")).status_code, 200)
        for learner_id in (self.other_id, uuid.uuid4()):
            for suffix in ("", "/results", f"/report-cards?exam_id={uuid.uuid4()}"):
                response = await self.client.get(f"/v1/parent/learners/{learner_id}{suffix}")
                self.assertEqual(response.status_code, 404, response.text)
                self.assertEqual(response.json()["code"], "learner_not_found")
        response = await self.client.post(f"/v1/guardians/{self.guardian_id}/portal-account")
        self.assertEqual(response.status_code, 403)
        self.tenant = replace(self.tenant, plan="free")
        response = await self.client.get("/v1/parent/learners")
        self.assertEqual(response.status_code, 404)
        self.tenant = replace(self.tenant, plan="standard")
        self.principal = admin
        response = await self.client.delete(f"/v1/guardians/{self.guardian_id}/portal-account")
        self.assertEqual(response.status_code, 204)
        self.as_parent(user_id)
        self.assertEqual((await self.client.get("/v1/parent/learners")).json()["items"], [])
        self.assertEqual((await self.client.get(f"/v1/parent/learners/{self.own_id}")).status_code, 404)
        # The same user and learner IDs in a different tenant never establish ownership.
        self.tenant = replace(self.tenant, id=uuid.uuid4(), schema_name="tenant_other")
        self.assertEqual((await self.client.get(f"/v1/parent/learners/{self.own_id}")).status_code, 404)

    async def test_existing_staff_keeps_roles_and_disabled_account_is_rejected(self):
        async with db.transaction(self.tenant.schema_name) as session:
            session.add(User(id=uuid.uuid4(), name="Staff parent", phone="+254712000002", status="active", password_hash="existing-hash"))
            await session.flush()
            user = await session.scalar(select(User).where(User.phone == "+254712000002"))
            user_id = user.id
            session.add(UserRole(user_id=user_id, role_code="teacher"))
        self.assertEqual(await self.enable_parent(), user_id)
        async with db.transaction(self.tenant.schema_name) as session:
            roles = set((await session.scalars(select(UserRole.role_code).where(UserRole.user_id == user_id))).all())
            self.assertEqual(roles, {"parent", "teacher"})
            user = await session.get(User, user_id)
            self.assertEqual(user.password_hash, "existing-hash")
            user.status = "disabled"
        response = await self.client.post(f"/v1/guardians/{self.guardian_id}/portal-account")
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["code"], "account_disabled")

    async def test_new_parent_can_start_session_without_password_setup(self):
        user_id = await self.enable_parent()
        async with db.transaction(self.tenant.schema_name) as session:
            user = await session.get(User, user_id)
            self.assertIsNone(user.password_hash)
            token = await auth._start_session(session, get_settings(), self.tenant, user,
                                             otp_verified=True, user_agent=None, ip=None)
            self.assertFalse(token.must_set_password)
            self.assertEqual(token.status, "authenticated")
            claims = auth.decode_access_token(get_settings(), token.access_token)
            self.assertEqual(claims.tenant_id, self.tenant.id)
            self.assertEqual(claims.user_id, user_id)

    async def test_trials_and_plan_caches(self):
        now = datetime.now(UTC)
        async with db.transaction() as session:
            for slug, status, deadline in (("expired", "trial", now - timedelta(days=1)),
                                           ("future", "trial", now + timedelta(days=1)),
                                           ("paid", "active", now - timedelta(days=1)),
                                           ("suspended", "suspended", now - timedelta(days=1))):
                session.add(Tenant(slug=slug, schema_name="tenant_" + slug, name=slug, school_type="private",
                                   status=status, plan="standard", trial_ends_at=deadline))
        async with db.transaction() as session:
            self.assertEqual(await tenants.expire_trials(session), ["expired"])
        async with db.transaction() as session:
            self.assertEqual(await tenants.expire_trials(session), [])
            rows = (await session.execute(select(Tenant.slug, Tenant.plan, Tenant.status))).all()
            plans = {r.slug: (r.plan, r.status) for r in rows}
            self.assertEqual(plans["expired"], ("free", "active"))
            self.assertEqual(plans["paid"], ("standard", "active"))
            self.assertEqual(plans["future"], ("standard", "trial"))
            self.assertEqual(plans["suspended"], ("standard", "suspended"))
        standard = await flags.get_snapshot(self.tenant.id, "standard")
        free = await flags.get_snapshot(self.tenant.id, "free")
        self.assertTrue(standard.values["module.parent_portal"])
        self.assertFalse(free.values["module.parent_portal"])
        self.assertEqual(free.values["limits.max_learners"], 100)
        self.assertTrue(free.values["report_cards.watermark"])
        self.assertIsNone((await flags.get_snapshot(self.tenant.id, "premium")).values["limits.max_learners"])
        # Exercise the shared cache as well as the in-process cache: each plan
        # must retain its own entitlements after a worker reload.
        memory = {}
        redis = AsyncMock()
        redis.get.side_effect = lambda key: memory.get(key)

        async def cache_set(key, value, **kwargs):
            memory[key] = value

        redis.set.side_effect = cache_set
        with patch.object(flags, "_redis", redis):
            flags.clear_local()
            await flags.get_snapshot(self.tenant.id, "standard")
            flags.clear_local()
            self.assertFalse((await flags.get_snapshot(self.tenant.id, "free")).values["module.parent_portal"])
            flags.clear_local()
            self.assertTrue((await flags.get_snapshot(self.tenant.id, "standard")).values["module.parent_portal"])

    async def test_concurrent_creates_cannot_exceed_limit(self):
        async def create(admission_no, max_learners=3):
            try:
                async with db.transaction(self.tenant.schema_name) as session:
                    await people.create_learner(session, self.admin_id,
                        LearnerCreate(admission_no=admission_no, first_name="New", last_name="Learner", sex="M"), max_learners)
                return "created"
            except ProblemError as exc:
                return exc.code

        self.assertCountEqual(await asyncio.gather(create("NEW1"), create("NEW2")), ["created", "learner_limit_reached"])
        async with db.transaction(self.tenant.schema_name) as session:
            result = await importer.run_import(session, ["Admission No", "First Name", "Last Name", "Sex"],
                [["IMPORT", "New", "Learner", "M"]],
                {"Admission No": "admission_no", "First Name": "first_name", "Last Name": "last_name", "Sex": "sex"},
                dry_run=False, on_existing="skip", max_learners=3)
            self.assertGreater(result["error_count"], 0)
            self.assertEqual(await session.scalar(select(func.count()).select_from(Learner)), 3)

        async def import_one():
            async with db.transaction(self.tenant.schema_name) as session:
                return await importer.run_import(session, ["Admission No", "First Name", "Last Name", "Sex"],
                    [["RACE", "New", "Learner", "M"]],
                    {"Admission No": "admission_no", "First Name": "first_name", "Last Name": "last_name", "Sex": "sex"},
                    dry_run=False, on_existing="skip", max_learners=4)

        created, imported = await asyncio.gather(create("RACE2", 4), import_one())
        self.assertEqual(int(created == "created") + int(imported["error_count"] == 0), 1)
        async with db.transaction(self.tenant.schema_name) as session:
            self.assertEqual(await session.scalar(select(func.count()).select_from(Learner)), 4)

    async def test_results_hide_unpublished_and_none_aggregates(self):
        user_id = await self.enable_parent()
        async with db.transaction(self.tenant.schema_name) as session:
            year = AcademicYear(name="2027", starts_on=date(2027, 1, 1), ends_on=date(2027, 12, 31))
            session.add(year)
            await session.flush()
            term = Term(academic_year_id=year.id, number=1, name="Term 1", starts_on=date(2027, 1, 1), ends_on=date(2027, 4, 1))
            level = await session.scalar(select(GradeLevel).where(GradeLevel.code == "G8"))
            stream = Stream(grade_level_id=level.id, name="East")
            session.add_all([term, stream])
            await session.flush()
            exam = Exam(name="CBE results", kind="end_term", term_id=term.id, curriculum_code="CBE",
                        aggregation_policy_code="NONE", status="published", created_by=self.admin_id)
            session.add(exam)
            await session.flush()
            exam_id = exam.id
            session.add_all([
                Result(exam_id=exam.id, learner_id=self.own_id, stream_id=stream.id, grade_level_id=level.id,
                       subjects_sat=0, subjects_counted=0, complete=True),
                ResultSnapshot(exam_id=exam.id, versions={}, policy={"show_mean": False, "show_rank": False},
                               learner_count=1, published_by=self.admin_id),
                ResultRemark(exam_id=exam.id, learner_id=self.own_id, class_teacher_remark="Good progress", updated_by=self.admin_id),
            ])
            job = Job(kind="report_cards", status="succeeded", created_by=self.admin_id)
            session.add(job)
            await session.flush()
            batch = ReportCardBatch(exam_id=exam.id, job_id=job.id, status="succeeded", created_by=self.admin_id)
            session.add(batch)
            await session.flush()
            for learner_id in (self.own_id, self.other_id):
                session.add(ReportCard(exam_id=exam.id, learner_id=learner_id, batch_id=batch.id,
                    file_key=f"t/{self.tenant.id}/{learner_id}.pdf", share_code=uuid.uuid4().hex,
                    share_expires_at=datetime.now(UTC) + timedelta(days=30)))
        self.as_parent(user_id)
        response = await self.client.get(f"/v1/parent/learners/{self.own_id}/results")
        self.assertEqual(response.status_code, 200, response.text)
        history = response.json()
        self.assertEqual(len(history), 1)
        self.assertFalse(history[0]["show_mean"])
        self.assertFalse(history[0]["show_rank"])
        self.assertIsNone(history[0]["result"]["mean_points"])
        self.assertIsNone(history[0]["result"]["class_position"])
        self.assertEqual(history[0]["result"]["class_teacher_remark"], "Good progress")
        response = await self.client.get(f"/v1/parent/learners/{self.own_id}/report-cards", params={"exam_id": str(exam_id)})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([card["learner_id"] for card in response.json()], [str(self.own_id)])
        self.assertIn("/files/", response.json()[0]["url"])
        async with db.transaction(self.tenant.schema_name) as session:
            await session.execute(update(Exam).where(Exam.id == exam_id).values(status="locked"))
        self.assertEqual((await self.client.get(f"/v1/parent/learners/{self.own_id}/results")).json(), [])
        response = await self.client.get(f"/v1/parent/learners/{self.own_id}/report-cards", params={"exam_id": str(exam_id)})
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
