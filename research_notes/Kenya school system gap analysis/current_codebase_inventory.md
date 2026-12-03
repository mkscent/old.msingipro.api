# Current codebase inventory: msingiproapi (Msingi Pro API)

Local code audit, 2026-11-15. All sources are repo paths (relative to `/Users/crescentmusyoki/Code/PycharmProjects/personal/msingiproapi`). "Line N" refers to the file's own line numbers. No web sources used.

## What do the planning docs say the product is, who it targets, and what is planned vs done vs out of scope?

### Takeaway
Msingi Pro is an online-only, multi-tenant (schema-per-school) SaaS for Kenyan schools whose differentiator is KNEC-correct academics (KCSE + CBE/KPSEA/KJSEA grading, report cards, SMS). Phases 1-3 (foundation, academics MVP, parent portal/plan enforcement) are marked done; fees/M-Pesa, KEMIS/KNEC exports, consent/compliance and school closure are planned (Phase 4) but not built. Offline, multi-campus, WhatsApp/web push are explicitly deferred.

### Cited Findings
- Product definition: "multi-tenant SaaS for Kenyan schools that manages learners, teachers, classes, exams and marks, KNEC-correct grading, report cards, SMS and parent notifications... runs online only, and gates every module behind feature flags" — [prd.md line 7](prd.md)
- Problem framing: schools run two regimes (8-4-4/KCSE until last sitting in 2027; CBE Grades 1-12); incumbents (MwalimuPro, JBS) are "finance-heavy"; KNEC forbids aggregates/means/rankings for KJSEA — [prd.md line 9](prd.md)
- Goals: correct grading under KCSE, CBE 8-level, KPSEA, KJSEA; report cards < 1 hour per class per term; results/fee balances/alerts by SMS within 5 min; self-serve onboarding < 1 day with Excel import; Kenya DPA compliance (Kenya-hosted data, parental consent, audit trails) — [prd.md lines 13-17](prd.md)
- Targets nine roles: platform super-admin, platform support, school admin, principal, deputy/DoS, teacher, class teacher, bursar, parent — [prd.md lines 21-33](prd.md)
- Priorities: P0 = onboarding, student records, staff records, classes/streams/subjects, exams/marks, grading engines, report cards, SMS/notifications, consent & privacy; P1 = analysis, fees & M-Pesa, government exports (KEMIS, KNEC CBA SBA) — [prd.md lines 37-122](prd.md)
- Fees requirements (P1): fee structures with voteheads, invoices and balances carried forward, M-Pesa Daraja C2B on school Paybill, STK Push, manual receipts, bank CSV import (KCB, Equity, Co-op), unmatched-payment queue — [prd.md lines 104-111](prd.md)
- Consent/privacy requirements (P0 in PRD): per-guardian consent records by purpose, data-subject access export within 7 days, retention rules, tenant deletion with 30-day grace — [prd.md lines 118-122](prd.md)
- Notification channels in PRD: SMS, email, in-app (P0); WhatsApp utility templates and web push (P2) — [prd.md line 95](prd.md)
- Release plan: Foundation Nov 2026; Academics MVP Dec 2026; Launch Jan 2027; Terms 1-2 2027 analysis, fees/M-Pesa, KEMIS/KNEC exports; "Later: WhatsApp, web push, multi-campus organisations, KCBE scale" — [prd.md lines 415-421](prd.md)
- Explicit out of scope / deferred: offline not supported ("revisit only if churn data shows it") — [prd.md line 446](prd.md); multi-campus groups are "a v2 `organisation` above tenants" — [prd.md line 138](prd.md); read replicas, SSE, dedicated DB per school, PgBouncer deferred — [plan.md lines 131-140](plan.md)
- Open questions: KCBE (Grade 12, 2028) grading scale unknown; exact KEMIS and KNEC CBA template columns unknown; SMS aggregator choice; Kenyan host choice; ODPC data-localisation scope; pricing (KES 30-50/learner/term suggested) — [prd.md lines 450-455](prd.md)
- plan.md status: Phase 1 steps 1-8 "Done" (core, migrations, platform realm, signup/provisioning, school auth, flags, structure/people, learner import) — [plan.md lines 146-153](plan.md); Phase 2 steps 1-4 "Done" (grading, exams, publishing/report cards, SMS) — [plan.md lines 157-160](plan.md); Phase 3 "Done (backend)" parent portal, trial lifecycle, plan enforcement (uncommitted edit) — [plan.md lines 164-170](plan.md); Phase 4 not started: "Analysis..., fees with M-Pesa C2B and STK Push, KEMIS and KNEC SBA exports, school closure (archive + drop schema)" — [plan.md line 174](plan.md) (analysis is in fact now implemented but uncommitted; see half-built section)
- Known unfinished items called out in plan: invite expiry (72 h) "still to do" — [plan.md line 150](plan.md); "Staff and subject import are not built yet" — [plan.md line 153](plan.md); subject catalogue not seeded — [plan.md line 152](plan.md); backup SMS aggregator client "waits on the choice of aggregator" — [plan.md line 160](plan.md); "Fees and consent remain separate, unfinished modules" — [plan.md line 164](plan.md)
- frontend-plan.md: frontend is a separate repo (`../msingipro`); fees, payments, compliance screens "still wait for their endpoints" — [frontend-plan.md line 3](frontend-plan.md); "Later (waits on the backend): fees + M-Pesa C2B/STK, SMS wallet top-ups, KEMIS/KNEC exports and consent screens" — [frontend-plan.md line 141](frontend-plan.md)
- frontend-plan.md backend gaps table: no CORS middleware; refresh token returned in body (JS-readable storage); OpenAPI split per host; invite expiry not built; fees/payments/compliance endpoints unavailable — [frontend-plan.md lines 178-186](frontend-plan.md)
- api-changes.md open items: (1) blocking permission bug: school admin cannot read report-card branding, principal/deputy cannot save it — [api-changes.md lines 6-17](api-changes.md); (2) remarks on result rows "done, not committed", needs test — [api-changes.md lines 49-55](api-changes.md); (3) `/v1/me` lacks class-teacher streams/staff id — [api-changes.md lines 57-67](api-changes.md); (4) privacy bug: marks grid lists learners/marks of streams a teacher is not allocated to — [api-changes.md lines 69-76](api-changes.md)

### Inferences
- The product is deliberately academics-first (positioned against "finance-heavy" incumbents), so administrative modules common in Kenyan SMS products (fees, attendance, timetable, HR, boarding, transport, library, inventory) are either P1 or entirely unmentioned.
- The PRD's P0 consent/privacy module has slipped: it is not built despite being P0, and plan.md does not schedule it explicitly in any phase except as "compliance" in the layout.

### Gaps
- No document states pricing finalisation, target school segments by size/type beyond "public/private", or go-to-market details.

## What entities, endpoints and features exist in each module?

### Takeaway
About 130 HTTP routes and ~55 tables exist, covering platform admin, signup/provisioning, two-realm auth with OTP, feature flags, school structure, learners/guardians/staff/allocations, Excel import, grading config, exams/marks, results publishing, report-card PDFs, SMS campaigns with wallet, parent portal and exam analysis/exports. There are no tables for fees, attendance, consent, or a DB audit log.

### Cited Findings
**Platform (`app/platform`, public schema)**
- Tables: `plans`, `tenants`, `platform_users`, `platform_sessions`, `tenant_signups`, `support_sessions`, `grading_scheme_templates`, `support_activity` — [app/platform/models.py lines 23-158](app/platform/models.py)
- Endpoints under `/admin/v1`: login, OTP verify, refresh, logout, me, list plans, list/get/patch tenants, create/end support sessions, list support sessions and their activity — [app/platform/router.py lines 38-144](app/platform/router.py)
- Support sessions: time-boxed (max 60 min), read-only school token, every request logged in `public.support_activity` — [plan.md line 44](plan.md), [plan.md line 150](plan.md)

**Tenants / signup / users (`app/tenants`)**
- Endpoints: `POST /v1/tenants` (202 self-serve signup), `GET /v1/tenants/slug-availability`, `GET /v1/tenants/{id}/status`, `GET /v1/roles`, `GET/POST /v1/users`, `PATCH /v1/users/{id}` — [app/tenants/router.py lines 34-88](app/tenants/router.py)
- Tenant tables: `users`, `roles`, `role_permissions`, `user_roles`, `sessions` — [app/tenants/models.py lines 19-62](app/tenants/models.py)
- Signup is IP-rate-limited (5/hour) and reserves slugs — [app/tenants/service.py lines 31](app/tenants/service.py) and RESERVED_SLUGS following
- Seven school roles and default permissions: school_admin, principal, deputy, teacher, class_teacher, bursar, parent — [app/tenants/permissions.py lines 7-42](app/tenants/permissions.py)
- Permission strings exist for unbuilt features: `consent:manage` (school_admin), `attendance:write` (class_teacher), `fees:read`, `fees:manage`, `payments:manage` (bursar), `consent:give` (parent) — [app/tenants/permissions.py lines 28, 39-41](app/tenants/permissions.py)

**Auth (`app/auth`, `app/core/security.py`)**
- Endpoints: `/v1/auth/login`, `/auth/otp/request`, `/auth/otp/verify`, `/auth/refresh`, `/auth/logout`, `/v1/me`, `PUT /v1/me/password` — [app/auth/router.py lines 32-87](app/auth/router.py)
- Argon2 password hashing; 15-minute HS256 JWT with realm/tenant/user/session ids; refresh secrets hashed — [app/core/security.py lines 4, 18, 58-107](app/core/security.py)
- Password login followed by SMS OTP when the account has a phone; OTP-only login for parents/invited staff; refresh rotation with reuse detection — [plan.md line 150](plan.md)

**Feature flags (`app/flags`)**
- Tables: `feature_flags`, `flag_plan_values`, `flag_rollouts`, `flag_overrides`, `flag_audit` — [app/flags/models.py lines 19-78](app/flags/models.py)
- Endpoints: `GET /v1/me/features`; admin CRUD for flags, plan values, rollouts, overrides, per-tenant resolved view — [app/flags/router.py lines 32-129](app/flags/router.py)
- Registered flags include `module.analysis` (Standard/Premium), `module.fees` and `module.mpesa` (Premium), `module.kemis_export` (Standard/Premium), `module.parent_portal` (Standard/Premium), `report_cards.watermark` (Free), `limits.max_learners` (100 / 2000 / unlimited) — [app/flags/registry.py lines 28-36](app/flags/registry.py)

**Jobs (`app/jobs`)**
- Tenant `jobs` table; `GET /v1/jobs`, `GET /v1/jobs/{id}`, `GET /v1/jobs/{id}/errors.csv` — [app/jobs/models.py line 18](app/jobs/models.py), [app/jobs/router.py lines 43-58](app/jobs/router.py)

**Workers (`app/workers`)**
- ARQ functions: provisioning, send_sms (OTP), import, publish_results, generate_report_cards, export_analysis (new), sms_campaign, sms_send, sms_dlr; crons: expire_trials (minutely, new), requeue_stuck_provisioning (5 min), ensure_message_partitions (daily) — [app/workers/settings.py](app/workers/settings.py) (diff lines shown in `git diff app/workers/settings.py`)
- Tenant-scoped worker hook `tenant_scope()` — [app/workers/tenant.py](app/workers/tenant.py), [plan.md line 151](plan.md)

**Core (`app/core`)**
- Files: config, db, redis, errors (RFC 9457), pagination, idempotency, otp, ratelimit, phone (Kenyan number normalisation), sms, storage, hosts, middleware, logging, migrations, bootstrap — [app/core/](app/core/)
- SMS providers: `console` (dev) and `africastalking` (primary) with backup retry via `SMS_BACKUP_PROVIDER` — [app/core/sms.py lines 6-8, 51-119](app/core/sms.py)
- Storage: `local` (HMAC-signed `/files/{token}`) and S3-compatible presigned URLs — [app/core/storage.py lines 10-11, 29-45](app/core/storage.py)

**Structure (`app/modules/structure`)**
- Tables: `academic_years`, `terms` (with half-term dates), `curriculum_versions`, `grade_levels`, `pathways`, `subjects` (KNEC code, compulsory flag, pathway), `subject_combinations`, `streams` (class teacher, capacity) — [app/modules/structure/models.py lines 17-122](app/modules/structure/models.py)
- Endpoints: `GET /v1/structure` (cached snapshot), academic years, terms, classes, streams, subjects, subject combinations — [app/modules/structure/router.py lines 44-120](app/modules/structure/router.py)

**People (`app/modules/people`)**
- Learner fields: admission_no (unique), names, sex, DOB, birth_cert_no, UPI (unique), assessment_no ("KNEC assessment / index number"), special_needs + category, county/sub-county/ward, photo_path, status, admitted_on, left_on, current_stream_id — [app/modules/people/models.py lines 28-47](app/modules/people/models.py)
- Guardians (name, national_id, phone unique, alt phone, email, linked user) and `learner_guardians` (relationship, primary contact, fee payer) — [app/modules/people/models.py lines 54-70](app/modules/people/models.py)
- Staff: names, tsc_no, national_id, phone, email, employment_type, subjects_qualified, status, optional user login — [app/modules/people/models.py lines 80-90](app/modules/people/models.py)
- `class_enrolments` (placement history with reason), `subject_enrolments`, `teaching_allocations` (term/stream/subject/staff) — [app/modules/people/models.py lines 96-133](app/modules/people/models.py)
- Endpoints: learner CRUD, guardians add/remove, placement, exit, optional subjects, bulk promotions, staff CRUD, allocations, `/v1/me/allocations`, import template/upload/run — [app/modules/people/router.py lines 55-241](app/modules/people/router.py)
- Import accepts `.xlsx`/`.csv` up to 5 MB / 5,000 rows with column mapping, dry run, all-or-nothing validation — [plan.md line 153](plan.md); column aliases include `nemis_upi` — [app/modules/people/importer.py lines 60, 83](app/modules/people/importer.py)
- Learner detail reads are audit-logged (to console) — [plan.md line 152](plan.md)

**Grading (`app/modules/grading`)** — see curriculum question.
- Endpoints: grading schemes CRUD, versions, bands, apply-template, assignments (+resolve), aggregation policies, weighting templates — [app/modules/grading/router.py lines 42-164](app/modules/grading/router.py)

**Exams (`app/modules/exams`)**
- Tables: `exams`, `exam_subjects`, `papers`, `marks`, `mark_audit` — [app/modules/exams/models.py lines 37-121](app/modules/exams/models.py)
- Exam kinds: opener, mid_term, end_term, cat, sba, mock, composite, other — [app/modules/exams/models.py line 29](app/modules/exams/models.py)
- Marks store score or level code plus status; absent/exempt/irregular/withheld are statuses, never zero — [app/modules/exams/models.py lines 96-112](app/modules/exams/models.py)
- Endpoints: exam CRUD, subjects, marks grid, batch `PUT /marks`, progress, SMS reminders to teachers, lock, unlock — [app/modules/exams/router.py lines 46-155](app/modules/exams/router.py)

**Results (`app/modules/results`)**
- Tables: `results`, `subject_results`, `result_snapshots`, `result_remarks` — [app/modules/results/models.py lines 21-93](app/modules/results/models.py)
- Endpoints: `POST /v1/exams/{id}/publish`, `GET /v1/exams/{id}/results`, `PUT /v1/exams/{id}/remarks`, `GET /v1/learners/{id}/results` — [app/modules/results/router.py lines 23-52](app/modules/results/router.py)
- Publish computes grades, aggregates, mean grade, competition-ranked stream/class positions, deviation vs previous exam; optional SMS to primary guardians — [plan.md lines 159-160](plan.md)

**Reports (`app/modules/reports`)**
- Tables: `report_card_templates`, `report_card_batches`, `report_cards` — [app/modules/reports/models.py lines 20-57](app/modules/reports/models.py)
- Endpoints: branding get/put, logo upload, batches create/get, list cards, public short link `/r/{code}`, signed `/files/{token}` — [app/modules/reports/router.py lines 34-86](app/modules/reports/router.py)
- Single Jinja template with two layouts: CBE "Learner Progress Report" (learning area, score %, level + roll-up, descriptor) and 8-4-4 "Report Form" (subject, marks %, grade, points, remarks; mean points, mean grade, deviation, stream/class position); remarks boxes; logo, motto, address; Free-plan watermark — [app/modules/reports/templates/report_card.html lines 40-98](app/modules/reports/templates/report_card.html)

**SMS (`app/modules/sms`)**
- Tables: `sms_wallets`, `wallet_transactions`, `sender_ids`, `message_templates`, `campaigns`, `messages` (monthly partitions), `delivery_reports`, `opt_outs` — [app/modules/sms/models.py lines 44-173](app/modules/sms/models.py)
- Endpoints: wallet, preview, send (`Idempotency-Key`), campaigns + recipients, templates, opt-outs; platform credit and sender-ID admin; DLR webhook `/v1/webhooks/sms/{provider}/dlr/{secret}` — [app/modules/sms/router.py lines 51-203](app/modules/sms/router.py)
- Wallet is credited manually by the platform "until M-Pesa top-ups in Phase 4"; audiences: school, class, stream, learners, exam results, staff, phone list — [plan.md line 160](plan.md)

**Parents and Analysis** — see half-built section.

### Inferences
- The domain coverage is roughly: tenancy/auth/flags (complete), academic records and assessment (deep), communications (SMS only), parent self-service (read-only results and report cards). Everything finance, operations and compliance is absent at the data-model level.

### Gaps
- I did not read every service function body; endpoint behaviour beyond route signatures is cited from plan.md where noted.
- Whether `mark_audit` is append-only by DB trigger is claimed in [plan.md line 158](plan.md); I did not locate the trigger DDL in the migration grep and did not verify it.

## Which curricula are supported and how is grading done?

### Takeaway
Two curricula are modelled (CBE and 8-4-4), with four grading engines (KCSE_12, CBE_8, KPSEA_4, PERCENT), versioned per-school grade bands, scoped scheme assignments, aggregation policies including a `NONE` policy that hides totals/means/ranks for KJSEA/KPSEA, and a seeded KJSEA 20/20/60 weighting template. There is no rubric/competency/values assessment beyond a single level per learning area, and no KCBE scale.

### Cited Findings
- Curriculum versions seeded: `CBE` (Competency-Based Education) and `844` (8-4-4) — [migrations/tenant/versions/20261019_0004_structure_and_people.py line 252](migrations/tenant/versions/20261019_0004_structure_and_people.py)
- Grade levels seeded: PP1-PP2 (pre_primary), Grade 1-6 (primary), Grade 7-9 (junior_school), Grade 10-12 (senior_school) under CBE; Form 1-4 (secondary_844) under 8-4-4 — [same file lines 254-263](migrations/tenant/versions/20261019_0004_structure_and_people.py)
- Senior-school pathways seeded: STEM, Social Sciences, Arts and Sports Science — [same file lines 266-271](migrations/tenant/versions/20261019_0004_structure_and_people.py)
- Engines: `KCSE_12`, `CBE_8`, `KPSEA_4`, `PERCENT`; fixed codes A..E (12 bands), EE1..BE2 (8), EE/ME/AE/BE (4); CBE_8 rolls up to 2-letter codes — [app/modules/grading/engines.py lines 18-29, 131](app/modules/grading/engines.py)
- "CBE never awards zero: 0% is the bottom band (BE2)" — [app/modules/grading/engines.py line 146](app/modules/grading/engines.py)
- Mean grade = mean points rounded half-up (KCSE 10.57 -> 11 -> A-) — [app/modules/grading/engines.py lines 7, 227-231](app/modules/grading/engines.py)
- Platform templates with default bands: KCSE 12-point (A 80-100 ... E 0-29) default for secondary_844; CBE 8-level (EE1 90-100 ... BE2 0-10) default for junior and senior school; "CBE 4-level" (EE 75-100, ME 50-74, AE 25-49, BE 0-24) default for pre-primary and primary, described as "primary rubric and KPSEA"; Percentage — [migrations/platform/versions/20261019_0007_grading_scheme_templates.py lines 47-73](migrations/platform/versions/20261019_0007_grading_scheme_templates.py)
- KCSE defaults are "the common school defaults; adjust per subject as needed" (not official KNEC boundaries) — [same file line 48](migrations/platform/versions/20261019_0007_grading_scheme_templates.py)
- Aggregation policies seeded: `KCSE_MATH_LANG_BEST5` (Maths + one language + best 5 of 7), `BEST_N`, `ALL_SUBJECTS`, `NONE` ("No aggregate (KJSEA / KPSEA)") — [migrations/tenant/versions/20261019_0007_grading.py lines 120-130](migrations/tenant/versions/20261019_0007_grading.py), [plan.md line 157](plan.md)
- Weighting template seeded: KJSEA 20/20/60 (KPSEA 0.2, SBA_G7_8 0.2, KJSEA 0.6) — [migrations/tenant/versions/20261019_0007_grading.py lines 136-137](migrations/tenant/versions/20261019_0007_grading.py); PRD also lists KCBE 15/15/70 — [prd.md line 78](prd.md) — not seeded in code (grep shows only KJSEA)
- Scheme assignment precedence exam > subject > class > level band; versions immutable once published results use them; template updates offered, never pushed — [plan.md line 157](plan.md)
- Analysis enforces `NONE`: show_mean false and show_rank false when policy method/code is NONE — [app/modules/analysis/service.py lines 31-33](app/modules/analysis/service.py)
- Composite exams combine published component exams via a weighting template — [plan.md line 158](plan.md)
- CBE rubric entry: "one level paper (CBE rubric entry, only where the resolved scheme is a level engine)" — [plan.md line 158](plan.md)

### Inferences
- "KPSEA_4" is used for all pre-primary/primary rubric assessment, so formative CBC assessment is reduced to one EE/ME/AE/BE level per learning area per exam; there is no strand/sub-strand, competency (core competencies), values, or PCI tracking, which the PRD itself expects on the CBE report ("competencies, values, attendance") — [prd.md line 84](prd.md) vs. template [app/modules/reports/templates/report_card.html lines 59-66](app/modules/reports/templates/report_card.html).
- KCBE (Grade 12, 2028) grading is an open question, not implemented — [prd.md line 450](prd.md).

### Gaps
- I could not confirm from code whether KJSEA-specific SBA components (Grade 7-8 SBA scores) have dedicated data capture beyond generic `sba` exam kind and the weighting template.

## What is clearly absent?

### Takeaway
Fees/finance/M-Pesa, attendance, consent/DPA tooling, DB-backed audit log, government exports (KEMIS/KNEC), email delivery, and school closure are planned but unbuilt; timetabling, HR/payroll, library, transport, boarding, inventory, discipline, health/clinic are not even mentioned in the planning docs. Offline and multi-campus are explicitly deferred.

### Cited Findings
- Keyword grep of `app/` and `migrations/` found no matches for `daraja`, `timetable`, `payroll`, `transport`, `boarding`, `hostel`, `inventory`, `campus`, `organisation`, `discipline`, `clinic`, `pg_dump` (local grep, this audit). `library` matched only a comment in `app/core/security.py`.
- Fees/M-Pesa: only flags `module.fees`/`module.mpesa` exist — [app/flags/registry.py lines 30-31](app/flags/registry.py); bursar permissions `fees:read`, `fees:manage`, `payments:manage` exist without endpoints — [app/tenants/permissions.py line 40](app/tenants/permissions.py); only fee-related column is `learner_guardians.is_fee_payer` — [app/modules/people/models.py line 70](app/modules/people/models.py). No fee tables in any migration (table list in [migrations/tenant/versions/](migrations/tenant/versions/)).
- Attendance: only the permission `attendance:write` for class teachers — [app/tenants/permissions.py line 39](app/tenants/permissions.py); no table or endpoint.
- Consent/DPA: permissions `consent:manage`/`consent:give` only — [app/tenants/permissions.py lines 28, 41](app/tenants/permissions.py); no `consents` or `access_requests` tables or data-export endpoint, though PRD specifies them — [prd.md lines 118-122, 314, 368](prd.md).
- Audit log: PRD wants an append-only `audit_log` table partitioned monthly — [prd.md lines 314, 403](prd.md); plan.md instead logs audit events to stdout only ("Logs are never written to the database (the exceptions are domain audit tables: flag_audit, support_sessions / support_activity)") — [plan.md lines 63, 73](plan.md). DB-backed audit exists only for `flag_audit`, `support_activity`, `mark_audit`.
- Government exports: `module.kemis_export` flag only — [app/flags/registry.py line 32](app/flags/registry.py); UPI captured as a learner field — [app/modules/people/models.py line 35](app/modules/people/models.py); no export endpoints.
- Email: PRD lists email as a P0 channel — [prd.md line 95](prd.md); no SMTP/email provider found by grep (email exists only as a user/guardian field).
- WhatsApp: flag only (`channel.whatsapp`) — [app/flags/registry.py](app/flags/registry.py), [prd.md line 230](prd.md).
- SMS wallet top-up by M-Pesa not built; platform credits manually — [plan.md line 160](plan.md).
- Staff and subject import not built; invite expiry not built — [plan.md lines 150, 153](plan.md).
- School closure/archival (pg_dump + drop schema) planned for Phase 4 — [plan.md line 174](plan.md).
- Offline unsupported — [prd.md line 446](prd.md); multi-campus is v2 — [prd.md line 138](prd.md).
- No mobile app; the frontend is a responsive web app in a separate repo, and the parent experience is "SMS-first" — [frontend-plan.md lines 7-13](frontend-plan.md), [prd.md line 446](prd.md).
- Report-card formats: only one template file with KCSE-style and CBE layouts — [app/modules/reports/templates/report_card.html](app/modules/reports/templates/report_card.html); `report_card_templates` table exists — [app/modules/reports/models.py line 20](app/modules/reports/models.py). The CBE layout lacks competencies, values and attendance that the PRD requires — [prd.md line 84](prd.md). No fee balance, closing/opening dates or next-term info on cards (grep of template, this audit).

### Inferences
- Relative to a "complete" Kenyan school system, the biggest missing blocks are finance (fees, voteheads, M-Pesa, receipts, bank reconciliation), daily operations (attendance, timetable), compliance (consent, DSAR, retention, KEMIS/NEMIS exports, persistent audit log), and non-academic operations (HR/payroll, library, transport, boarding, inventory, discipline, health), the latter of which the PRD does not plan at all.

### Gaps
- Absence is inferred from grep and table lists; a feature could theoretically exist under an unexpected name, but the full table list (~55 tables) was enumerated and none correspond to these domains.

## What half-built work is in uncommitted files?

### Takeaway
Uncommitted work implements the Phase 3 parent portal and the P1 exam analysis module (both registered in `app/main.py`), trial expiry, plan-keyed flag caches, learner-capacity locking, remarks on learner results, and the first tests; these are functional but uncommitted.

### Cited Findings
- `git diff --stat`: 11 files modified, 192 insertions / 18 deletions; untracked `app/modules/analysis/`, `app/modules/parents/`, `tests/` (local git, this audit).
- `app/main.py` now registers `parents_router` and `analysis_router` — [git diff app/main.py](app/main.py)
- Parent portal: `POST/DELETE /v1/guardians/{id}/portal-account`, `GET /v1/parent/learners`, `/{id}`, `/{id}/results`, `/{id}/report-cards`; gated by `module.parent_portal` plus module flags — [app/modules/parents/router.py lines 22-77](app/modules/parents/router.py); linking is school-initiated only, parents log in by phone OTP — [frontend-plan.md lines 188-205](frontend-plan.md)
- Analysis: `GET /v1/exams/{id}/analysis`, `/merit-list` (rank or improvement order), `/leaders` (top and most improved), `POST /exports` (xlsx/pdf, 202), `GET /exports/{job_id}` — [app/modules/analysis/router.py lines 15-67](app/modules/analysis/router.py); xlsx and WeasyPrint PDF rendering — [app/modules/analysis/exports.py lines 94-147](app/modules/analysis/exports.py)
- Trial lifecycle: `expire_trials` service and minutely cron; `effective_tenant()` enforces deadline at resolution — [app/tenants/service.py](app/tenants/service.py), [app/tenants/resolve.py](app/tenants/resolve.py), [app/workers/settings.py](app/workers/settings.py) (all via `git diff`)
- Flag cache keyed by (tenant, plan) — [app/flags/service.py](app/flags/service.py) (diff)
- Advisory lock `lock_capacity` for `limits.max_learners` on create and import — [app/modules/people/service.py](app/modules/people/service.py), [app/modules/people/importer.py](app/modules/people/importer.py) (diff)
- Learner result history now includes remarks — [app/modules/results/service.py](app/modules/results/service.py) (diff); api-changes item 2 says "Needs a test and a commit" — [api-changes.md lines 49-55](api-changes.md)
- Still open from api-changes.md: branding permission bug (blocking) and marks-grid privacy leak — [api-changes.md lines 6-17, 69-76](api-changes.md)

### Inferences
- plan.md line 174 still lists "Analysis" under Phase 4 even though it is implemented in uncommitted code; documentation lags the code.

### Gaps
- I did not run the tests, so I cannot confirm they pass.

## Technical-quality items relevant to a "complete system"

### Takeaway
Architecture is solid for a SaaS (schema-per-tenant, Redis caching, ARQ workers, idempotency, rate limiting, RFC 9457 errors, flags with kill switches), but test coverage is thin (18 tests, mostly Phase 3 and analysis), there is no CI config, no backup/restore tooling in the repo, no CORS, and HS256 JWT with a shared secret.

### Cited Findings
- Multi-tenancy: one Postgres schema per school; `public` holds only platform data; `SET LOCAL search_path` per transaction; schema names validated `^tenant_[a-z0-9_]{3,40}$`; separate migration and API DB roles — [plan.md lines 13-30](plan.md)
- Two Alembic trees: 8 platform and 11 tenant migrations — [migrations/platform/versions/](migrations/platform/versions/), [migrations/tenant/versions/](migrations/tenant/versions/)
- Background jobs: ARQ with Redis; job registry and crons in [app/workers/settings.py](app/workers/settings.py)
- Tests: two files, 18 test methods (`tests/test_phase3.py` 10, `tests/test_analysis.py` 8; 583 lines); DB tests run only with `RUN_DATABASE_TESTS=1` — [tests/test_phase3.py lines 3, 69](tests/test_phase3.py). No tests exist for auth, grading engines, exams/marks, publishing, report cards, SMS, import or structure (by file list). plan.md admits "live OTP/SMS delivery and browser integration are not covered" — [plan.md line 170](plan.md)
- No CI: no `.github/` directory (local ls, this audit). Makefile has build/up/migrate/platform-user targets only, no test or lint target — [Makefile](Makefile)
- Docker Compose runs only API and worker; Postgres and Redis run on the host — [docker-compose.yml](docker-compose.yml), [plan.md line 146](plan.md)
- Security: Argon2id passwords, HS256 JWT 15 min — [app/core/security.py lines 4, 18, 73](app/core/security.py); OTP on staff login; per-tenant rate limit (600 req/min) — [plan.md line 126](plan.md); host enforcement `ENFORCE_HOSTS` — [plan.md line 151](plan.md); no CORS middleware (grep empty; also [frontend-plan.md line 182](frontend-plan.md)); refresh token in response body — [frontend-plan.md line 183](frontend-plan.md)
- PRD security targets not evidenced in code: envelope encryption of Daraja/SMS secrets, per-tenant data keys — [prd.md lines 167, 392](prd.md) (no Daraja credentials exist yet)
- Backups: PRD requires RPO 15 min (WAL archiving), RTO 4 h, nightly backup kept 35 days, Kenya-hosted — [prd.md lines 384-386](prd.md); no backup tooling or scripts in repo (grep for `pg_dump` empty)
- Observability: console structured logs with tenant prefix and PII masking — [plan.md lines 61-75](plan.md); PRD's OpenTelemetry/Prometheus — [prd.md lines 407-409](prd.md) — not found in requirements (not verified in detail)
- `.env` file is present in the working tree (23 bytes) alongside `.env.example` (local ls, this audit); `.gitignore` is 36 bytes — not inspected for whether `.env` is ignored.
- Generated report-card PDFs for real-looking tenant ids are stored under `var/storage/t/...` in the working tree (local file listing, this audit).

### Inferences
- The test suite covers the newest work only; core grading/publishing logic (the product's key differentiator) has no automated tests in the repo, which is a risk for "KNEC-correct" claims.
- Operational readiness (backups, DR, monitoring, CI) lives outside the repo or does not exist yet.

### Gaps
- Did not inspect `requirements.txt` in detail for OpenTelemetry/Prometheus, nor `.gitignore` contents.
- Did not run the application or tests.
