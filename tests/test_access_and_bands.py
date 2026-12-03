"""Branding access, marks-grid allocation filtering and the CBE 4-level KNEC bands.

Run: .venv/bin/python -m unittest discover -s tests -v
"""

import importlib.util
import json
import pathlib
import unittest
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.auth.service import Principal
from app.context import RequestContext, require_any
from app.core.errors import ProblemError
from app.modules.exams import service as exams
from app.tenants.permissions import DEPUTY, PRINCIPAL, ROLE_PERMISSIONS, SCHOOL_ADMIN, TEACHER
from app.tenants.resolve import TenantInfo

TENANT = TenantInfo(uuid.uuid4(), "school", "tenant_school", "active", "standard", "head",
                    datetime.now(UTC) + timedelta(days=30))


def principal(*permissions: str, is_support: bool = False) -> Principal:
    return Principal(TENANT, uuid.uuid4(), uuid.uuid4(), frozenset(), frozenset(permissions), is_support)


def ctx_for(p: Principal) -> RequestContext:
    return RequestContext(TENANT, p, {})


class BrandingAccessTests(unittest.IsolatedAsyncioTestCase):
    async def test_branding_readable_by_admin_principal_and_deputy(self):
        check = require_any("report_cards:read", "school:manage")
        for role in (SCHOOL_ADMIN, PRINCIPAL, DEPUTY):
            with self.subTest(role=role):
                await check(ctx_for(principal(*ROLE_PERMISSIONS[role])))

    async def test_branding_forbidden_for_teacher(self):
        check = require_any("report_cards:read", "school:manage")
        with self.assertRaises(ProblemError) as caught:
            await check(ctx_for(principal(*ROLE_PERMISSIONS[TEACHER])))
        self.assertEqual(caught.exception.status, 403)

    def test_get_branding_route_uses_any_of_check(self):
        from app.modules.reports.router import router

        route = next(r for r in router.routes if r.path.endswith("/branding") and "GET" in r.methods)
        def walk(dependant):
            for d in dependant.dependencies:
                yield d.call
                yield from walk(d)

        calls = list(walk(route.dependant))
        self.assertTrue(any(getattr(c, "__qualname__", "") == "require_any.<locals>.check" for c in calls))
        self.assertFalse(any(c.__closure__ and "report_cards:read" in [x.cell_contents for x in c.__closure__]
                             and getattr(c, "__qualname__", "") == "require.<locals>.check"
                             for c in calls if hasattr(c, "__closure__")))


class MarksGridAllocationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.subject = SimpleNamespace(id=uuid.uuid4(), name="Mathematics")
        exam = SimpleNamespace(term_id=uuid.uuid4(), status="open")
        slot = patch.object(exams, "_slot", AsyncMock(return_value=(exam, None, None, self.subject, None)))
        slot.start()
        self.addCleanup(slot.stop)
        self.db = AsyncMock()

    async def grid(self, allowed, stream_id=None, p=None):
        with patch.object(exams, "_allowed_streams", AsyncMock(return_value=allowed)):
            return await exams.marks_grid(self.db, p or principal("marks:read", "marks:write"),
                                          uuid.uuid4(), uuid.uuid4(), stream_id)

    async def test_unallocated_teacher_gets_403(self):
        with self.assertRaises(ProblemError) as caught:
            await self.grid(set())
        self.assertEqual((caught.exception.status, caught.exception.code), (403, "not_allocated"))
        self.db.execute.assert_not_called()

    async def test_other_stream_gets_403(self):
        with self.assertRaises(ProblemError) as caught:
            await self.grid({uuid.uuid4()}, stream_id=uuid.uuid4())
        self.assertEqual(caught.exception.status, 403)
        self.db.execute.assert_not_called()


class Knec4LevelBandsTests(unittest.TestCase):
    def setUp(self):
        path = pathlib.Path(__file__).parents[1] / "migrations/platform/versions/20261115_0009_cbe_4_level_knec_bands.py"
        spec = importlib.util.spec_from_file_location("knec_bands", path)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def test_bands_match_knec_ranges(self):
        bands = {b["code"]: (b["min_pct"], b["max_pct"]) for b in json.loads(self.module.KNEC)}
        self.assertEqual(bands, {"EE": (75, 100), "ME": (41, 74), "AE": (21, 40), "BE": (0, 20)})

    def test_bands_cover_0_to_100_without_gaps(self):
        bands = sorted(json.loads(self.module.KNEC), key=lambda b: b["min_pct"])
        self.assertEqual(bands[0]["min_pct"], 0)
        self.assertEqual(bands[-1]["max_pct"], 100)
        for low, high in zip(bands, bands[1:]):
            self.assertEqual(high["min_pct"], low["max_pct"] + 1)


if __name__ == "__main__":
    unittest.main()
