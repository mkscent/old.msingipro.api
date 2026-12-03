# Msingi Pro PRD

Kenyan multi-tenant school management system · Oct 19, 2026

## 1. Overview

Msingi Pro is a multi-tenant SaaS for Kenyan schools that manages learners, teachers, classes, exams and marks, KNEC-correct grading, report cards, SMS and parent notifications. It is built on FastAPI, PostgreSQL and Redis, runs online only, and gates every module behind feature flags so plans, pilots and kill switches are configuration, not deployments.

**Problem.** Kenyan schools are running two grading regimes at once (8-4-4/KCSE until the last sitting in 2027, CBE for Grades 1-12). Incumbents such as MwalimuPro and JBS are finance-heavy, price on request, and show no public evidence of correct KJSEA handling. KNEC forbids aggregate scores, school means and rankings for KJSEA, yet most tools are built around merit lists.

**Goals**

- Grade every learner correctly under KCSE, CBE (8-level), KPSEA and KJSEA rules, with grading tables stored as versioned configuration.
- Cut report-card production from days to under one hour per class per term.
- Deliver results, fee balances and alerts to parents by SMS within 5 minutes of publication.
- Onboard a new school (tenant) self-serve in under 1 day, including Excel import of learners.
- Meet the Kenya Data Protection Act: Kenya-hosted data, verifiable parental consent, audit trails.

## 2. Users and roles

Nine roles cover v1; each is a permission set scoped to one tenant, except the platform roles. A user can hold several roles in one school. Platform roles live in the public schema; school roles live in that school's schema, so a teacher at two schools has a separate account in each.

| Role | Scope | Main jobs |
| --- | --- | --- |
| Platform super-admin | All tenants | Create tenants, set plans and flags, support, billing |
| Platform support | Assigned tenants, read-mostly | Troubleshoot; every access is audit-logged and time-boxed |
| School admin | One tenant | Set up school, terms, classes, users, SMS sender ID, consent settings |
| Principal / Head | One tenant | Approve and publish results, view all analysis, send announcements |
| Deputy (academics) / DoS | One tenant | Create exams, set grading schemes, monitor mark-entry progress, generate report cards |
| Teacher | Own subject-class allocations | Enter and edit marks and CBE rubric levels before lock |
| Class teacher | Own stream | Remarks, attendance, review class report cards |
| Bursar | One tenant | Fee structures, M-Pesa reconciliation, balances, fee reminders |
| Parent / guardian | Own linked learners | View results, report cards, fee balance; receive SMS; give consent |

## 3. Functional requirements

P0 ships in the MVP, P1 within two terms of launch, P2 later. Each module maps to a feature flag (section 5).

### 3.1 Tenant onboarding and school setup (P0)

1. Self-serve signup creates a tenant with a unique slug (`stmarys` → `stmarys.msingipro.co.ke`), school name, KNEC/MoE school code, county, type (public/private) and levels offered.
2. A setup wizard captures the academic year, three terms with dates and half-terms, curricula in use (8-4-4, CBE) and grade bands.
3. The school admin invites staff by phone or email; invites expire after 72 hours.
4. A 45-day trial runs on the Standard plan, then the tenant drops to Free unless paid.

### 3.2 Student records (P0)

1. Learner profile: names, sex, date of birth, birth certificate entry number, admission number (unique per tenant), UPI, KNEC assessment/index number, special-needs flag and category, county/sub-county/ward, photo, status (active, transferred, graduated, left).
2. Guardians: name, relationship, national ID, phones, email, primary-contact and fee-payer flags; one learner may have several guardians and one guardian several learners.
3. Bulk import from Excel/CSV with a downloadable template, column mapping, row-level validation report and dry-run mode.
4. Promotion at year end (Grade 7 → 8, Form 3 → 4), transfers in and out, and a full history of class placements.

### 3.3 Teacher and staff records (P0)

1. Staff profile: names, TSC number (optional), national ID, phone, email, employment type (TSC, BoM, private), subjects qualified to teach, status.
2. Subject-class allocations per term; these drive mark-entry permissions.
3. Class-teacher assignment per stream.

### 3.4 Classes, streams and subjects (P0)

1. Grade levels (PP1-Grade 12, Form 1-4) with streams (e.g. Grade 8 East).
2. Subject or learning-area catalogue per curriculum version, with KNEC codes, compulsory/optional flags and, for senior school, pathway and subject combination.
3. Learner subject enrolment, so optional subjects only appear for learners who take them.

### 3.5 Exams and mark entry (P0)

1. Deputy creates an exam (opener, mid-term, end-term, CAT, SBA task) for a term, classes and subjects, with papers and maximum marks.
2. Teachers enter marks per paper or CBE performance level per learning area, in a fast grid on desktop or phone (keyboard navigation, autosave every edit).
3. Special codes: absent, exempt, irregularity, withheld; these are never stored as zero.
4. Progress dashboard shows completion per subject and class; reminders by SMS to teachers with missing marks.
5. Lock and publish: deputy locks entry, principal publishes. Edits after lock need an unlock with a reason, recorded in the audit log.

### 3.6 Grading engines (P0)

1. Engines: KCSE 12-point (A=12 to E=1), CBE 8-level (EE1-BE2 rolling up to EE/ME/AE/BE), KPSEA 4-level, and a custom percentage scheme.
2. Grade boundaries per subject, class level and exam, so lowered Maths and science tables work.
3. Aggregation policies: `KCSE_MATH_LANG_BEST5`, `BEST_N`, `ALL_SUBJECTS`, `NONE`. KJSEA and KPSEA default to `NONE`, which hides totals, means and ranks in all outputs.
4. Weighting templates (KJSEA 20/20/60, KCBE 15/15/70, school CAT/end-term mixes).
5. Published results snapshot the scheme version; later boundary edits never change past report cards.

### 3.7 Report cards (P0)

1. KCSE-style: marks, grade, points, mean grade, deviation from last exam, position (when allowed), teacher and principal remarks.
2. CBE learner progress report: level and descriptor per learning area, competencies, values, attendance, remarks.
3. Bulk PDF per class, school branding (logo, motto, signatures), and a short, expiring link sent to parents by SMS.

### 3.8 Analysis (P1)

1. KCSE: merit lists, subject means, grade distribution, stream comparison, deviation, top and most-improved learners.
2. CBE: level distribution per learning area and stream; no rankings or school means in KJSEA/KPSEA mode.
3. Export to Excel and PDF.

### 3.9 SMS and notifications (P0)

1. Channels: SMS (P0), email (P0), in-app (P0), WhatsApp utility templates (P2), web push (P2).
2. Templates with placeholders (`{learner_first_name}`, `{mean_grade}`, `{balance}`), kept under 160 characters by a live counter.
3. Audiences: whole school, class, stream, custom list, defaulters, staff.
4. Triggers: results published, fee payment received, fee reminder, absence, announcement, missing marks (staff).
5. Prepaid SMS wallet per tenant; sends are blocked when the balance is short, with top-up by M-Pesa.
6. Delivery reports stored per message; failed messages retry once through a second provider.
7. Per-school sender ID, or a shared platform sender ID for small schools.
8. Opt-out handling for any non-transactional message.

### 3.10 Fees and M-Pesa (P1)

1. Fee structures per class and term with voteheads.
2. Invoices per learner; balances carried forward.
3. M-Pesa Daraja C2B on the school's own Paybill: validation rejects unknown admission numbers; confirmation posts payment and sends an SMS receipt with the new balance.
4. STK Push from the parent view.
5. Manual receipts and bank CSV import (KCB, Equity, Co-op).
6. Unmatched-payment queue for the bursar.

### 3.11 Government exports (P1)

1. KEMIS learner export matching its upload template.
2. KNEC CBA portal SBA score export for Grades 4-10, with deadline reminders.

### 3.12 Consent and privacy (P0)

1. Per-guardian consent records: purpose (results by SMS, photo use, results publication, third-party sharing), method, timestamp, actor, and withdrawal.
2. Data subject access export for a learner within the 7-day limit.
3. Retention rules per data type and tenant-requested deletion with a 30-day grace period.

## 4. Multi-tenancy

Each school is its own PostgreSQL schema inside one database. The `public` schema holds only platform data and platform users; every school's users, learners, marks and messages live in that school's schema, and no table is shared between schools.

**Schema layout**

| Schema | Contains | Who uses it |
| --- | --- | --- |
| `public` | `tenants` registry, `plans`, `platform_users`, `platform_sessions`, feature-flag tables, platform audit log, grading-scheme templates | Platform super-admin and support |
| `tenant_<slug>` (e.g. `tenant_stmarys`) | School users, roles, sessions, learners, guardians, staff, classes, exams, marks, grading config, results, report cards, messages, fees, consents, school audit log | That school's staff and parents |

**Tenant model**

- `public.tenants`: id (UUID), slug, schema_name, name, school codes, plan, status (trial, active, suspended, closed), schema_version, settings JSONB, created_at.
- A tenant is one school. Multi-campus groups are a v2 `organisation` above tenants.
- Tenant users exist only in their school's schema (`tenant_<slug>.users`). The same phone number at two schools means two independent accounts, each with its own password and roles.
- Platform users exist only in `public.platform_users` and never appear in a tenant schema.

**Isolation rules**

1. Tenant tables carry no `tenant_id`; the schema is the boundary.
2. Each request opens a transaction and runs `SET LOCAL search_path TO tenant_<slug>` before any query. `SET LOCAL` scopes it to the transaction, so a pooled connection cannot carry a previous school's schema.
3. Models for tenant tables are unqualified and resolve through `search_path`; models for platform tables are always qualified as `public.`, so tenant code never reads platform tables by accident.
4. Schema names come only from `public.tenants.schema_name`, validated against `^tenant_[a-z0-9_]{3,40}$`, and are quoted as identifiers; they are never built from request input.
5. Platform support reaches a tenant schema only through an audited support session that sets the same `search_path`.
6. Redis keys, object-storage paths, queue jobs and log lines all carry the tenant id (`t:{tenant_id}:...`); workers set `search_path` from the job's tenant before touching data.

**Provisioning and migrations**

1. Signup inserts the `public.tenants` row, then a worker runs `CREATE SCHEMA tenant_<slug>`, applies all tenant migrations, seeds default grading schemes from the public templates, and creates the first school admin in the new schema.
2. Alembic has two migration trees: `platform` (public schema) and `tenant` (applied to every tenant schema).
3. A tenant migration runs schema by schema, recording `schema_version` on each tenant row, so a failed schema can be retried without blocking the rest.
4. Closing a school archives its schema with `pg_dump -n` before `DROP SCHEMA ... CASCADE` after the 30-day grace period.

**Tenant resolution (per request)**

1. Subdomain (`stmarys.msingipro.co.ke`) for the school API (`X-Tenant-ID` header in development only); platform admin uses the base domain `msingipro.co.ke` and the public schema only.
2. Resolve slug to tenant id and schema name from Redis (cache 10 minutes), fall back to `public.tenants`.
3. The JWT carries the tenant id it was issued for; reject with 403 if it differs from the resolved tenant.
4. Reject requests for suspended tenants with 402 or 423, except billing and export endpoints.

**Per-tenant configuration**

School branding, term dates, grading schemes, SMS sender ID, SMS wallet, Daraja credentials (encrypted with a per-tenant data key), and consent defaults live in the tenant schema; plan and feature-flag overrides live in `public`.

**Noisy neighbours**

Rate limits per tenant in Redis (e.g. 600 API requests/minute, plan-dependent); heavy jobs (bulk PDFs, bulk SMS) run on a queue with per-tenant concurrency caps. A school that outgrows the shared database can be moved by dumping its schema to a dedicated database later (v2).

## 5. Feature flags

Feature flags are an in-house service backed by PostgreSQL and cached in Redis; they decide which modules a tenant sees (plan gating), which tenants get a beta (rollout), and let ops switch off a failing integration in seconds (kill switch). Flags are evaluated server-side; the frontend receives the resolved set and never decides access itself.

**Flag types**

| Type | Purpose | Example | Lifetime |
| --- | --- | --- | --- |
| Entitlement | Plan gating of a module | `module.fees` on Standard and above | Permanent |
| Release | Gradual rollout of new work | `report_card.cbe_v2` to 10% of tenants | Removed within 2 releases after 100% |
| Ops / kill switch | Disable an integration or job platform-wide | `sms.provider.africastalking` | Permanent |
| Config | Typed value, not just on/off | `sms.max_batch_size` = 5000 | Permanent |

**Data model**

- All flag tables live in the `public` schema.
- `feature_flags`: key, type, value_type (bool, int, string, json), default_value, description, owner, created_at, archived_at.
- `flag_plan_values`: flag_key, plan, value.
- `flag_overrides`: flag_key, tenant_id, user_id (optional, a user in that tenant's schema), value, reason, expires_at, created_by.
- `flag_rollouts`: flag_key, percentage, allow_list of tenant ids, deny_list.
- `flag_audit`: every change with actor, before and after values.

**Evaluation order** (first match wins)

1. Global kill switch is off → off for everyone.
2. User override.
3. Tenant override (unexpired).
4. Rollout: tenant in deny list → off; in allow list → on; else `hash(flag_key + tenant_id) mod 100 < percentage`, so a tenant stays in or out consistently.
5. Plan value for the tenant's plan.
6. Flag default.

**Caching and propagation**

- On first request the API builds the tenant's resolved flag map and stores it in Redis at `t:{tenant_id}:flags` (TTL 5 minutes) plus a 30-second in-process cache per worker.
- Any flag change deletes affected Redis keys and publishes on the `flags:invalidate` Redis channel; workers drop their local cache. Target: a change takes effect everywhere within 30 seconds.
- If Redis is down, evaluation falls back to PostgreSQL; if both fail, the coded default applies.

**Enforcement in FastAPI**

- Router dependency `require_flag("module.fees")` returns 404 (not 403) when off, so hidden modules are not discoverable.
- Workers and schedulers check the same flags before sending SMS or running jobs.
- `GET /v1/me/features` returns the resolved map for the UI to show or hide menus.
- Super-admin UI to edit flags, with required reason and audit entry.

**Initial flags**

| Flag | Type | Free | Standard | Premium |
| --- | --- | --- | --- | --- |
| `module.students` | Entitlement | on | on | on |
| `module.exams` | Entitlement | on | on | on |
| `module.report_cards` | Entitlement | on (watermark) | on | on |
| `module.analysis` | Entitlement | off | on | on |
| `module.sms` | Entitlement | on | on | on |
| `module.fees` | Entitlement | off | off | on |
| `module.mpesa` | Entitlement | off | off | on |
| `module.kemis_export` | Entitlement | off | on | on |
| `module.parent_portal` | Entitlement | off | on | on |
| `channel.whatsapp` | Release | off | off | off (beta) |
| `limits.max_learners` | Config | 100 | 2000 | unlimited |
| `sms.provider.primary` | Ops | africastalking | africastalking | africastalking |
| `kill.mpesa_callbacks` | Ops | — | — | — |

## 6. Architecture

A single FastAPI application (a modular monolith) serves all tenants, with ARQ background workers sharing the same codebase, PostgreSQL as the system of record, and Redis for caching, flags, rate limits and the job queue. Splitting into services is deferred until a module needs independent scaling.

```mermaid
flowchart TB
    subgraph Clients
        A[Staff web app<br/>Responsive, phone and desktop]
        B[Parent portal<br/>Results, fees, consent]
        C[Platform admin<br/>Tenants, plans, flags]
    end
    subgraph DC[Hosted in a Kenyan data centre]
        LB[Load balancer: TLS, tenant subdomain routing]
        API["FastAPI (async) on Uvicorn<br/>1. Resolve tenant 2. Auth (JWT) 3. Feature flags<br/>4. SET LOCAL search_path 5. Permission check<br/>6. Router: students, exams, grading, SMS, fees<br/>Receives M-Pesa and SMS webhooks"]
        W["ARQ workers (Redis queue)<br/>Report-card PDFs, bulk import<br/>SMS sending, retries, DLRs<br/>M-Pesa STK, reconciliation<br/>Scheduled reminders"]
        PG[(PostgreSQL 16<br/>One schema per school<br/>Platform data in public)]
        R[(Redis<br/>Cache, flags, rate limits<br/>Job queue, pub/sub)]
        OS[(Object storage<br/>Report-card PDFs, imports<br/>Private, signed URLs)]
    end
    EXT[External services<br/>SMS aggregators primary and backup · M-Pesa Daraja · Email]
    A --> LB
    B --> LB
    C --> LB
    LB --> API
    API --> PG
    API --> R
    W --> R
    W --> OS
    W --> EXT
```

Every request passes the same six steps in the API before touching data; heavy work (PDFs, bulk SMS, imports) goes to workers through Redis.

**Stack**

- Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.0 async, asyncpg, Alembic (platform and tenant migration trees).
- PostgreSQL 16 with one schema per school. No PgBouncer for now: each API and worker process uses SQLAlchemy's own async connection pool (e.g. 10 connections, overflow 10), and `search_path` is set with `SET LOCAL` in every transaction.
- Redis 7: cache, feature-flag maps, sessions and token revocation, rate limits, idempotency keys, ARQ queue, pub/sub for cache invalidation.
- ARQ workers and a scheduler for reminders, nightly reconciliation and schema provisioning.
- WeasyPrint (HTML to PDF) for report cards; S3-compatible object storage.
- Docker images; deployed on Kubernetes or a managed container service in a Kenyan data centre.

**Redis caching rules**

| Key pattern | Content | TTL | Invalidated by |
| --- | --- | --- | --- |
| `tenant:slug:{slug}` | Tenant id, plan, status | 10 min | Tenant update |
| `t:{tid}:flags` | Resolved feature flags | 5 min | Flag change (pub/sub) |
| `t:{tid}:u:{uid}:perms` | Roles and permissions | 10 min | Membership or role change |
| `t:{tid}:structure` | Classes, streams, subjects, terms | 1 hour | Structure write |
| `t:{tid}:grading:{scheme_version}` | Grade bands | 24 hours | Never changes once published |
| `t:{tid}:exam:{id}:analysis` | Computed analysis | until change | Mark write, publish |
| `t:{tid}:exam:{id}:progress` | Mark-entry completion | 60 s | Mark write |
| `t:{tid}:ratelimit:*` | Request counters | 1 min | Expiry |

Cache-aside throughout; every key is prefixed with the tenant so one school's cache can be flushed without touching others. Marks, results, payments and balances are never served from cache for writes or money decisions.

**Integrations**

- SMS: Africa's Talking as primary, a second CA-licensed aggregator as backup; switch by ops flag.
- M-Pesa: Daraja C2B (validation and confirmation webhooks) and STK Push per school Paybill.
- Email: transactional provider for invites, OTP fallback and receipts.

## 7. Data model

About 30 tables live in each tenant schema and about 12 in `public`. Tables have UUID primary keys, `created_at`, `updated_at`, `created_by`, and soft delete via `deleted_at` where history matters; tenant tables need no `tenant_id`. Grading rules are rows, not code.

| Schema | Area | Tables | Notes |
| --- | --- | --- | --- |
| `public` | Platform | `tenants`, `plans`, `platform_users`, `platform_sessions`, `feature_flags`, `flag_plan_values`, `flag_overrides`, `flag_rollouts`, `flag_audit`, `platform_audit_log`, `grading_scheme_templates`, `idempotency_keys` | No school data; no tenant users |
| tenant | Access | `users`, `roles`, `role_permissions`, `user_roles`, `sessions` | Tenant users exist only here |
| tenant | School structure | `academic_years`, `terms`, `curriculum_versions`, `grade_levels`, `streams`, `subjects`, `pathways`, `subject_combinations` | `curriculum_versions` = 8-4-4 or CBE |
| tenant | People | `learners`, `guardians`, `learner_guardians`, `staff`, `class_enrolments`, `subject_enrolments`, `teaching_allocations` | Admission no. unique within the schema |
| tenant | Assessment | `exams`, `exam_subjects`, `papers`, `marks`, `mark_audit` | `marks` stores raw score or level code plus `status_code` |
| tenant | Grading config | `grading_schemes`, `grading_scheme_versions`, `grade_bands`, `scheme_assignments`, `aggregation_policies`, `weighting_templates` | Seeded from public templates at provisioning |
| tenant | Results | `results`, `subject_results`, `result_snapshots` | Snapshot stores the scheme version used |
| tenant | Reports | `report_card_templates`, `report_card_batches`, `report_cards` | PDF in object storage, path in row |
| tenant | Messaging | `sms_wallets`, `wallet_transactions`, `message_templates`, `campaigns`, `messages`, `delivery_reports`, `sender_ids`, `opt_outs` | `messages` partitioned by month |
| tenant | Fees | `fee_structures`, `voteheads`, `invoices`, `payments`, `mpesa_transactions`, `unmatched_payments` | M-Pesa receipt no. unique |
| tenant | Compliance | `consents`, `access_requests`, `audit_log` | `audit_log` append-only, partitioned by month |

**Grading tables in detail**

- `public.grading_scheme_templates`: platform defaults (KCSE 12-point, CBE 8-level, KPSEA 4-level) copied into each new tenant schema; later template updates are offered to schools, never pushed silently.
- `grading_schemes`: id, name, engine (`KCSE_12`, `CBE_8`, `KPSEA_4`, `PERCENT`), template_id (if copied).
- `grading_scheme_versions`: scheme_id, version, effective_from, published_at; immutable once used by a published result.
- `grade_bands`: version_id, code (A, B+, EE1), points, min_pct, max_pct, descriptor, rollup_code (EE1 → EE), sort_order.
- `scheme_assignments`: scheme_version_id, scope (subject, grade_level, exam), priority. The most specific assignment wins.
- `aggregation_policies`: code, best_n, required_subject_groups JSONB, show_mean, show_rank.
- `weighting_templates`: name, components JSONB (e.g. `[{"source":"KPSEA","w":0.2},{"source":"SBA_G7_8","w":0.2},{"source":"KJSEA","w":0.6}]`).

`marks.status_code` values: `PRESENT`, `ABSENT`, `EXEMPT`, `IRREGULAR`, `WITHHELD`. Only `PRESENT` is graded; CBE never awards a zero, so 0% maps to BE2, but an absent learner gets no level.

## 8. API design

One versioned REST API (`/v1`) built with FastAPI, documented by its generated OpenAPI spec, serves the web app, the parent view and future partners.

**Conventions**

- JSON, snake_case, UUID ids, ISO 8601 dates in Africa/Nairobi on display, UTC in storage.
- Pydantic v2 schemas for every request and response; SQLAlchemy 2.0 async with asyncpg; Alembic migrations.
- Cursor pagination (`?cursor=&limit=`, max 200); filtering by query params.
- `Idempotency-Key` header on POSTs that create money or messages (payments, SMS sends), stored in Redis for 24 hours.
- Errors in RFC 9457 problem+json, with a stable `code` field.
- Long jobs (bulk import, report-card PDFs, bulk SMS) return `202` and a `job_id`; clients poll `GET /v1/jobs/{id}` or receive a server-sent event.

**Authentication and authorisation**

- Two separate login realms: school users log in on their school's subdomain against `tenant_<slug>.users`; platform users log in on the base domain against `public.platform_users`. Neither realm can authenticate in the other.
- Login by phone or email with password, plus OTP by SMS on every staff login; parents log in by phone OTP.
- Short-lived JWT access token (15 minutes) and rotating refresh token (30 days) stored hashed in the realm's sessions table; revocation list in Redis.
- Token holds realm, tenant id, user id and session id; roles are loaded from the tenant schema and cached in Redis.
- Permission dependency per route, e.g. `require_perm("marks:write")`, plus row checks (a teacher writes only marks for their allocations).

**Key endpoints**

| Method and path | Purpose | Flag |
| --- | --- | --- |
| `POST /v1/tenants` | Self-serve signup | — |
| `GET /v1/me/features` | Resolved feature flags | — |
| `GET/POST /v1/learners`, `POST /v1/learners/import` | Learner CRUD and bulk import | `module.students` |
| `GET/POST /v1/staff`, `/v1/allocations` | Staff and teaching allocations | `module.students` |
| `GET/POST /v1/classes`, `/v1/streams`, `/v1/subjects` | School structure | — |
| `POST /v1/exams`, `PUT /v1/exams/{id}/marks` (batch) | Exam setup and mark entry | `module.exams` |
| `POST /v1/exams/{id}/lock`, `/publish` | Lock and publish results | `module.exams` |
| `GET/POST /v1/grading-schemes` | Grading configuration | `module.exams` |
| `POST /v1/report-cards/batches` | Generate class report cards | `module.report_cards` |
| `GET /v1/analysis/exams/{id}` | Merit lists and distributions | `module.analysis` |
| `POST /v1/messages`, `GET /v1/messages/{id}` | Send and track SMS | `module.sms` |
| `POST /v1/sms-wallet/topup` | Wallet top-up by STK Push | `module.sms` |
| `POST /v1/webhooks/mpesa/{tenant}/validation`, `/confirmation` | Daraja C2B callbacks | `module.mpesa` |
| `POST /v1/webhooks/sms/{provider}/dlr` | Delivery reports | — |
| `GET /v1/exports/kemis`, `/v1/exports/knec-sba` | Government exports | `module.kemis_export` |
| `POST /v1/consents`, `GET /v1/learners/{id}/data-export` | Consent and access requests | — |
| `/admin/v1/...` | Platform admin: tenants, plans, flags | super-admin only |

Webhook endpoints authenticate by provider IP allow-list plus a per-tenant secret path segment, and are idempotent on the provider's transaction id.

## 9. Non-functional requirements

Targets are sized for 500 schools and 400,000 learners in year one, with the end-of-term peak (every school publishing results the same week) as the design load.

| Area | Requirement |
| --- | --- |
| Latency | p95 under 300 ms for reads, under 500 ms for a 60-learner mark-entry batch save, measured from Nairobi |
| Throughput | 200 requests/second sustained, 1,000 at end-of-term peak |
| Report cards | 1,000-learner school's full set generated in under 10 minutes |
| SMS | 10,000 messages queued in under 1 minute; 95% handed to provider within 5 minutes |
| Availability | 99.5% monthly; planned maintenance only 22:00-05:00 EAT and never in exam weeks |
| Recovery | RPO 15 minutes (WAL archiving), RTO 4 hours; nightly full backup kept 35 days |
| Bandwidth | Mark-entry page under 300 KB on first load, under 30 KB per save, usable on 3G |
| Hosting | Primary database and backups in a Kenyan data centre; any offshore copy only under ODPC standard clauses |

**Security**

- TLS 1.2+ everywhere; HSTS.
- Passwords hashed with Argon2id; OTP rate-limited in Redis (5 per hour per phone).
- Secrets (Daraja keys, SMS API keys) encrypted at rest with envelope encryption, never logged.
- RBAC within each tenant schema plus schema-per-school isolation; quarterly access review of platform staff.
- Uploaded files stored in private buckets with signed URLs (15-minute expiry); report-card links to parents expire after 30 days.

**Data protection (Kenya DPA 2019)**

- Platform registers with the ODPC as a data processor; onboarding prompts each school to confirm its controller registration.
- Standard controller-processor agreement accepted at signup.
- DPIA completed before launch and on each major new data use.
- Consent evidence stored per guardian and purpose; publication of results respects consent.
- Access requests answered within 7 days via export; breach runbook to notify ODPC within 72 hours.
- Append-only audit log of reads of sensitive records, all changes to marks and results, and all platform-staff access.

**Observability**

- Structured JSON logs with `tenant_id`, `user_id`, `request_id`; PII masked.
- OpenTelemetry traces; Prometheus metrics (latency, queue depth, SMS delivery rate, M-Pesa callback failures per tenant); alerting to on-call.
- Per-tenant usage metrics feed billing and plan limits.

## 10. Release plan, metrics and risks

The MVP targets Term 1 2027 (opening about 5 January), so sales to schools can happen in December; KCSE support must ship then because 2027 is its last sitting.

**Phases**

1. **Foundation (Nov 2026):** schema-per-school provisioning, auth, roles, feature-flag service, school setup, learner and staff records, Excel import.
2. **Academics MVP (Dec 2026):** exams, mark entry, KCSE and CBE grading engines, report cards, SMS with wallet and delivery reports. Pilot with 5-10 schools behind release flags.
3. **Launch (Jan 2027):** public signup, Free/Standard/Premium plans enforced by entitlement flags, parent view.
4. **Term 1-2 2027:** analysis, fees with M-Pesa C2B and STK Push, KEMIS and KNEC SBA exports.
5. **Later:** WhatsApp, web push, multi-campus organisations, KCBE scale once KNEC publishes it.

**Success metrics**

| Metric | Target by end of Term 2 2027 |
| --- | --- |
| Paying schools | 150 |
| Learners on platform | 100,000 |
| Report cards generated through the system | 90% of active classes each term |
| Mark-entry completion before deadline | 85% of subjects |
| SMS delivery rate | 95% delivered |
| Grading defects reported by schools | 0 open for more than 48 hours |
| Cross-tenant data incidents | 0 |

**Risks**

| Risk | Mitigation |
| --- | --- |
| KNEC changes CBE/KCBE rules mid-year | Grading as versioned config; release flag per scheme change |
| End-of-term traffic spike | Queue heavy jobs; per-tenant concurrency caps |
| SMS provider outage | Second provider; ops flag to switch primary |
| Query runs against the wrong schema | `search_path` set in one shared dependency and one worker hook only; schema names only from `public.tenants` |
| Migrations slow down as schemas grow | Per-schema migration runner with `schema_version` tracking; run outside school hours |
| Connection pressure without PgBouncer | Small per-process pools; add PgBouncer later if connections approach the PostgreSQL limit |
| Feature-flag sprawl | Owner and expiry on release flags; monthly cleanup |
| Schools without reliable internet (offline not supported) | Light pages, SMS-first parent experience; revisit only if churn data shows it |

**Open questions**

- What grading scale will KNEC set for KCBE (Grade 12, 2028)?
- What exact columns do the KEMIS and KNEC CBA upload templates use?
- Which SMS aggregator gives the best KES rate and sender-ID turnaround?
- Which Kenyan host (iXAfrica, Safaricom cloud, local VPS) meets cost and managed-PostgreSQL needs?
- Does the gazetted ODPC regulation require all basic-education data in Kenya, or only a serving copy?
- Final plan prices (research suggests KES 30-50 per learner per term).
