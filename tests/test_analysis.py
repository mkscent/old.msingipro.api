import io
import json
import tempfile
import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock, patch

from openpyxl import load_workbook
from sqlalchemy import select, update

from test_phase3 import DatabaseCase
from app.core import db
from app.core.config import get_settings
from app.core.storage import LocalStorage
from app.flags import service as flags
from app.modules.analysis import exports
from app.modules.analysis.router import router
from app.modules.exams.models import Exam
from app.modules.grading.models import GradingScheme, GradingSchemeVersion
from app.modules.people.models import Learner
from app.modules.reports.router import files_router
from app.modules.results.models import Result, ResultSnapshot, SubjectResult
from app.modules.structure.models import AcademicYear, GradeLevel, Stream, Subject, Term
from app.tenants.models import UserRole


class AnalysisTests(DatabaseCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.app.include_router(router)
        self.app.include_router(files_router)
        self.principal = replace(self.principal, roles=frozenset({"deputy"}), permissions=frozenset({"analysis:read"}))
        self.queue = AsyncMock()
        self.queue_patch = patch("app.modules.analysis.router.get_queue", return_value=self.queue)
        self.queue_patch.start()
        self.addCleanup(self.queue_patch.stop)
        self.temp = tempfile.TemporaryDirectory(prefix="msingi-analysis-")
        self.addCleanup(self.temp.cleanup)
        self.storage = LocalStorage(get_settings().model_copy(update={"storage_local_path": self.temp.name}))
        for module in ("app.modules.analysis.exports", "app.modules.reports.router"):
            storage_patch = patch(module + ".get_storage", return_value=self.storage)
            storage_patch.start()
            self.addCleanup(storage_patch.stop)
        async with db.transaction(self.tenant.schema_name) as session:
            session.add(UserRole(user_id=self.admin_id, role_code="deputy"))
            year = AcademicYear(name="2027", starts_on=date(2027, 1, 1), ends_on=date(2027, 12, 31))
            session.add(year)
            await session.flush()
            term = Term(academic_year_id=year.id, number=1, name="Term 1", starts_on=date(2027, 1, 1), ends_on=date(2027, 4, 1))
            session.add(term)
            level = await session.scalar(select(GradeLevel).where(GradeLevel.code == "F3"))
            self.level_id = level.id
            east, west = Stream(grade_level_id=level.id, name="East"), Stream(grade_level_id=level.id, name="West")
            scheme = GradingScheme(name="Snapshot scheme", engine="KCSE_12")
            session.add_all([east, west, scheme])
            await session.flush()
            version = GradingSchemeVersion(scheme_id=scheme.id, version=1)
            math = Subject(curriculum_code="844", code="121", name="Mathematics", short_name="Math")
            optional = Subject(curriculum_code="844", code="565", name="=HYPERLINK(\"bad\")", short_name="Optional", is_compulsory=False)
            session.add_all([version, math, optional])
            await session.flush()
            self.east_id, self.west_id, self.math_id = east.id, west.id, math.id
            self.incomplete_id = uuid.uuid4()
            session.add(Learner(id=self.incomplete_id, admission_no="INC", first_name="Incomplete", last_name="Learner", sex="F"))
            exam = Exam(name="Term results <script>bad</script>", kind="end_term", term_id=term.id, curriculum_code="844",
                        aggregation_policy_code="ALL_SUBJECTS", status="published", created_by=self.admin_id)
            session.add(exam)
            await session.flush()
            self.exam_id = exam.id
            session.add(ResultSnapshot(exam_id=exam.id, versions={}, policy={"method": "ALL_SUBJECTS", "show_mean": True, "show_rank": True},
                                       learner_count=3, published_by=self.admin_id))
            for learner_id, stream, points, pct, rank, deviation in (
                (self.own_id, east.id, 10, 80, 1, 2), (self.other_id, west.id, 8, 60, 2, -1),
                (self.incomplete_id, east.id, None, None, None, None)):
                session.add(Result(exam_id=exam.id, learner_id=learner_id, grade_level_id=level.id, stream_id=stream,
                    complete=rank is not None, subjects_sat=1 if rank else 0, subjects_counted=1 if rank else 0,
                    mean_points=points, mean_pct=pct, mean_grade="B+" if rank == 1 else "B-" if rank == 2 else None,
                    class_position=rank, stream_position=1 if rank else None, deviation=deviation,
                    previous_exam_id=uuid.uuid4() if rank else None))
            for learner_id, status, pct, points, code in (
                (self.own_id, "PRESENT", 80, 12, "A"), (self.other_id, "ABSENT", 0, 0, None),
                (self.incomplete_id, "MISSING", None, None, None)):
                session.add(SubjectResult(exam_id=exam.id, learner_id=learner_id, subject_id=math.id,
                    scheme_version_id=version.id, status=status, pct=pct, points=points, grade_code=code))
            session.add(SubjectResult(exam_id=exam.id, learner_id=self.own_id, subject_id=optional.id,
                scheme_version_id=version.id, status="PRESENT", pct=100, points=12, grade_code="A"))
        self.path = f"/v1/exams/{self.exam_id}/analysis"

    async def get_analysis(self, **params):
        response = await self.client.get(self.path, params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def make_none(self):
        # Deliberately retain non-null aggregate data and inconsistent flags:
        # policy NONE itself must prevent aggregate leaks in every output.
        async with db.transaction(self.tenant.schema_name) as session:
            await session.execute(update(ResultSnapshot).where(ResultSnapshot.exam_id == self.exam_id)
                .values(policy={"method": "NONE", "show_mean": True, "show_rank": True}))
            await session.execute(update(SubjectResult).where(SubjectResult.exam_id == self.exam_id,
                SubjectResult.status == "PRESENT").values(grade_code="EE1", rollup_code="EE"))

    async def test_counts_means_optional_subjects_and_historical_streams(self):
        data = await self.get_analysis()
        group = data["classes"][0]
        self.assertEqual((group["learners"], group["complete"], group["incomplete"]), (3, 2, 1))
        self.assertEqual(Decimal(group["mean_points"]), Decimal("9"))
        self.assertEqual(Decimal(group["mean_pct"]), Decimal("70"))
        self.assertEqual(Decimal(group["average_deviation"]), Decimal("0.5"))
        math = next(subject for subject in data["subjects"] if subject["subject_id"] == str(self.math_id) and "stream_id" not in subject)
        self.assertEqual(math["status_counts"], {"ABSENT": 1, "MISSING": 1, "PRESENT": 1})
        self.assertEqual(Decimal(math["mean_pct"]), Decimal("80"))
        optional = next(subject for subject in data["subjects"] if subject["subject_id"] != str(self.math_id) and "stream_id" not in subject)
        self.assertEqual(optional["entries"], 1)
        async with db.transaction(self.tenant.schema_name) as session:
            await session.execute(update(Learner).where(Learner.id == self.own_id).values(current_stream_id=self.west_id))
        data = await self.get_analysis(stream_id=str(self.east_id))
        self.assertEqual(data["classes"][0]["learners"], 2)
        response = await self.client.get(self.path + "/merit-list", params={"stream_id": str(self.west_id)})
        self.assertEqual(response.json()["items"][0]["class_position"], 2)

    async def test_merit_paging_leaders_improvements_and_cursor_scope(self):
        first = await self.client.get(self.path + "/merit-list", params={"limit": 1})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["items"][0]["learner_id"], str(self.own_id))
        cursor = first.json()["next_cursor"]
        second = await self.client.get(self.path + "/merit-list", params={"limit": 1, "cursor": cursor})
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["items"][0]["learner_id"], str(self.other_id))
        for params in ({"cursor": "garbage"}, {"cursor": cursor, "stream_id": str(self.east_id)},
                       {"cursor": cursor, "order": "improvement"}):
            self.assertEqual((await self.client.get(self.path + "/merit-list", params=params)).status_code, 400)
        response = await self.client.get(self.path + "/leaders", params={"limit": 1})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([row["learner_id"] for row in response.json()["top"]], [str(self.own_id)])
        self.assertEqual([row["learner_id"] for row in response.json()["most_improved"]], [str(self.own_id)])
        response = await self.client.get(self.path + "/merit-list", params={"order": "improvement"})
        self.assertEqual([row["learner_id"] for row in response.json()["items"]], [str(self.own_id)])
        async with db.transaction(self.tenant.schema_name) as session:
            await session.execute(update(ResultSnapshot).where(ResultSnapshot.exam_id == self.exam_id).values(publish_count=2))
        self.assertEqual((await self.client.get(self.path + "/merit-list", params={"cursor": cursor})).status_code, 400)

    async def test_none_hides_aggregates_and_rankings_but_keeps_distributions(self):
        await self.make_none()
        data = await self.get_analysis()
        self.assertFalse(data["show_mean"])
        self.assertFalse(data["show_rank"])
        for group in data["classes"] + data["streams"]:
            for key in ("mean_points", "mean_pct", "average_deviation", "grade_distribution"):
                self.assertNotIn(key, group)
        for subject in data["subjects"]:
            self.assertNotIn("mean_pct", subject)
            self.assertNotIn("mean_points", subject)
        self.assertTrue(any(subject["level_distribution"].get("EE") for subject in data["subjects"]))
        for suffix in ("/merit-list", "/merit-list?order=improvement", "/leaders"):
            response = await self.client.get(self.path + suffix)
            self.assertEqual(response.status_code, 404, response.text)

    async def test_permissions_flags_publication_and_tenant_isolation(self):
        principal = self.principal
        for permissions in (frozenset(), frozenset({"own_learners:read"}), frozenset({"marks:read"})):
            self.principal = replace(principal, permissions=permissions)
            self.assertEqual((await self.client.get(self.path)).status_code, 403)
        self.principal = principal
        self.tenant = replace(self.tenant, plan="free")
        self.assertEqual((await self.client.get(self.path)).status_code, 404)
        self.tenant = replace(self.tenant, plan="standard")
        self.assertEqual((await self.client.get(self.path, params={"stream_id": str(uuid.uuid4())})).status_code, 422)
        async with db.transaction(self.tenant.schema_name) as session:
            await session.execute(update(Exam).where(Exam.id == self.exam_id).values(status="locked"))
        self.assertEqual((await self.client.get(self.path)).status_code, 409)
        self.tenant = replace(self.tenant, id=uuid.uuid4(), schema_name="tenant_other")
        self.assertEqual((await self.client.get(self.path)).status_code, 404)

    async def start_export(self, format="xlsx", **scope):
        response = await self.client.post(self.path + "/exports", json={"format": format, **scope})
        self.assertEqual(response.status_code, 202, response.text)
        self.queue.enqueue_job.assert_awaited()
        return response.json()

    async def test_excel_job_download_formula_safety_and_outdated_export(self):
        job = await self.start_export()
        await exports.run(self.tenant, uuid.UUID(job["job_id"]))
        response = await self.client.get(job["status_url"])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "succeeded", response.text)
        download = await self.client.get(response.json()["download_url"])
        self.assertEqual(download.status_code, 200)
        book = load_workbook(io.BytesIO(download.content))
        self.assertIn("Merit list", book.sheetnames)
        self.assertEqual(book["Merit list"].max_row, 4)
        strings = [cell for row in book["Subjects"] for cell in row if isinstance(cell.value, str) and cell.value.startswith("=")]
        self.assertTrue(strings)
        self.assertTrue(all(cell.data_type == "s" for cell in strings))
        self.assertEqual(book["Classes"]["F2"].value, 9)
        self.principal = replace(self.principal, user_id=uuid.uuid4())
        self.assertEqual((await self.client.get(job["status_url"])).status_code, 404)
        self.principal = replace(self.principal, user_id=self.admin_id)
        async with db.transaction(self.tenant.schema_name) as session:
            await session.execute(update(ResultSnapshot).where(ResultSnapshot.exam_id == self.exam_id).values(publish_count=2))
        self.assertEqual((await self.client.get(job["status_url"])).status_code, 409)

    async def test_none_excel_omits_prohibited_columns_and_sheets(self):
        await self.make_none()
        job = await self.start_export()
        await exports.run(self.tenant, uuid.UUID(job["job_id"]))
        response = await self.client.get(job["status_url"])
        self.assertEqual(response.json()["status"], "succeeded", response.text)
        download = await self.client.get(response.json()["download_url"])
        book = load_workbook(io.BytesIO(download.content))
        self.assertNotIn("Merit list", book.sheetnames)
        self.assertNotIn("Most improved", book.sheetnames)
        self.assertNotIn("Overall grades", book.sheetnames)
        for sheet in book:
            for cell in next(sheet.iter_rows()):
                if isinstance(cell.value, str):
                    self.assertNotIn("mean", cell.value.lower())
                    self.assertNotIn("position", cell.value.lower())
        self.assertIn("Distributions", book.sheetnames)

    async def test_worker_rechecks_entitlement_and_permission(self):
        job = await self.start_export()
        await exports.run(replace(self.tenant, plan="free"), uuid.UUID(job["job_id"]))
        response = await self.client.get(job["status_url"])
        self.assertEqual(response.json()["status"], "failed")
        self.assertNotIn("download_url", response.json())
        job = await self.start_export()
        async with db.transaction(self.tenant.schema_name) as session:
            from app.tenants.models import User
            await session.execute(update(User).where(User.id == self.admin_id).values(status="disabled"))
        await exports.run(self.tenant, uuid.UUID(job["job_id"]))
        self.assertEqual((await self.client.get(job["status_url"])).json()["status"], "failed")

    async def test_pdf_export_contains_real_pdf(self):
        await self.make_none()
        job = await self.start_export("pdf")
        await exports.run(self.tenant, uuid.UUID(job["job_id"]))
        response = await self.client.get(job["status_url"])
        self.assertEqual(response.json()["status"], "succeeded", response.text)
        download = await self.client.get(response.json()["download_url"])
        self.assertEqual(download.status_code, 200)
        self.assertTrue(download.content.startswith(b"%PDF-"))
