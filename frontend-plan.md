# Msingi Pro Web: Frontend Build Plan (for Claude Code)

How to build the web frontend for the API in this repo, step by step, with Claude Code doing the implementation. The original steps cover Phase 1 and Phase 2 of `plan.md`. Parent endpoints and exam analysis are now available; see §8 and §9 for the implementation handoffs. Fees, payments and compliance screens still wait for their endpoints.

## 1. What the frontend has to serve

The API defines three clients (PRD §6). They map to two hosts, the same split the backend enforces with `ENFORCE_HOSTS`:

| Host | Client | Users | API used |
| --- | --- | --- | --- |
| `msingipro.co.ke` | Signup + Platform admin | New schools, super-admin, support | `/v1/tenants`, `/admin/v1/*` |
| `<slug>.msingipro.co.ke` | School app (staff and parents) | Admin, principal, deputy, teachers, class teachers, bursar, parents | `/v1/*` |

Constraints from the PRD and API that shape the frontend:

1. **Bandwidth:** the mark-entry page must be under 300 KB on first load and under 30 KB per save, and usable on 3G and on phones (NFR §9). This rules out a heavy framework runtime on that route and needs route-level code splitting.
2. **Flags decide what is visible.** `GET /v1/me/features` returns the resolved map. The UI only hides and shows things; it never makes access decisions. A disabled module returns 404, and the UI treats that as "not available".
3. **Permissions come from `GET /v1/me`** (`roles`, `permissions`, `must_set_password`, `is_support`). Menus and buttons depend on permission strings (`marks:write`, `results:publish`, …), not role names.
4. **Auth:** two steps. `POST /v1/auth/login` returns either `TokenResponse` (`status: "authenticated"`) or `OtpChallenge` (`status: "otp_required"`, `challenge_id`, masked `sent_to`). Parents and invited staff use `POST /v1/auth/otp/request` → `/otp/verify`. Access token 15 min, rotating refresh token 30 days with reuse detection. Bearer header only, no cookies.
5. **Errors** are RFC 9457 `application/problem+json` with a stable `code`. The UI switches on `code`, never on `detail` text.
6. **Lists** use cursor pagination: `?cursor=&limit=` returning `{ items, next_cursor }`.
7. **Long jobs** (import, publish, report-card batches, SMS campaigns, provisioning) return 202 with a job id. The UI polls `GET /v1/jobs/{id}` every 2 s (no SSE).
8. **Idempotency:** `POST /v1/messages` requires an `Idempotency-Key` header. The UI generates one per send *intent* (when the compose form opens) and reuses it on retries.
9. **Dates:** UTC from the API, shown in Africa/Nairobi.

## 2. Stack (recommended)

| Concern | Choice | Why |
| --- | --- | --- |
| App type | **SPA, React 19 + TypeScript + Vite** | No SEO needs behind login; small static deploy; fast HMR. Next.js adds a server we don't need. |
| Routing | TanStack Router (file-based, typed search params) | Typed URLs for filters/cursors; built-in code splitting per route. |
| Server state | TanStack Query | Caching, polling (jobs), optimistic updates, retry. |
| API client | `openapi-typescript` + `openapi-fetch`, generated from the FastAPI `/openapi.json` | Types stay in sync with the backend; no hand-written DTOs. |
| UI | Tailwind CSS v4 + shadcn/ui (Radix) | Components are copied into the repo, so they are easy to slim down for the bandwidth budget. |
| Forms | React Hook Form + Zod | Zod schemas can mirror the generated types. |
| Mark-entry grid | Hand-written grid (plain `<table>` + keyboard handlers) | AG Grid and similar libraries alone are bigger than the 300 KB budget. |
| Tests | Vitest + Testing Library; Playwright for e2e; MSW for API mocks | |
| Lint/format | Biome (or ESLint + Prettier) | |

**Repo:** a separate repository `msingipro-web` (sibling of `msingiproapi`). One codebase builds **one SPA** that chooses its mode from `window.location.host`: base domain → signup + admin; `<slug>.` → school app. Admin routes are lazy-loaded so school users never download them.

## 3. Project layout

```
msingipro-web/
  CLAUDE.md                  # rules for Claude Code (see §6)
  src/
    api/
      schema.d.ts            # generated: npm run gen:api
      client.ts              # openapi-fetch client, auth + tenant middleware, refresh-on-401
      problem.ts             # ProblemError type, code → message map
      jobs.ts                # useJob(id) polling hook
    auth/                    # token store, login/OTP flows, <RequirePerm>, <RequireFlag>
    host.ts                  # resolve mode (platform | school) and tenant slug
    routes/
      (platform)/            # signup, admin login, tenants, flags, support sessions, sms credit
      (school)/              # login, dashboard, structure, people, exams, grading, results, reports, sms
    features/                # per-module components and query hooks (mirrors app/modules/*)
    components/ui/           # shadcn components
    lib/                     # dates (Africa/Nairobi), phone formatting, sms unit counter
  e2e/                       # Playwright
```

## 4. Cross-cutting pieces (build these first)

1. **Host and tenant resolution** (`host.ts`). In production the slug comes from the subdomain. In development, use `stmarys.localhost:5173` (browsers resolve `*.localhost`), or a `VITE_TENANT` value sent as `X-Tenant-ID`, which the API accepts in development only.
2. **Dev proxy.** The API has no CORS middleware, so Vite proxies `/v1`, `/admin`, `/files` and `/r` to `http://localhost:8000` and keeps the `Host` header. Production serves the SPA and API on the same host (load balancer routes `/v1`, `/admin/v1`, `/files`, `/r` to the API), so CORS stays off.
3. **Token handling.** Keep the access token in memory. Keep the refresh token in `localStorage`; it is scoped per origin, so each school subdomain is isolated. On 401 `invalid_session`, run one refresh at a time (single-flight) and retry once; if that fails, send the user to login. Logout calls `/auth/logout` and clears both tokens. *Backend follow-up to consider:* an httpOnly refresh cookie would be safer against XSS.
4. **Session bootstrap.** After login, load `/v1/me`, `/v1/me/features` and `/v1/structure` (cached snapshot: current year/term, classes, streams, subjects) in parallel and keep them in the Query cache. Most screens read from `structure` instead of making their own calls.
5. **Guards.** `<RequirePerm perm="marks:write">`, `<RequireFlag flag="module.exams">`, and route `beforeLoad` checks. A 404 from a flagged route shows "Module not available on your plan". 402/423 (suspended tenant, `max_learners`) shows a billing banner.
6. **Errors.** One `problem.ts` that maps `code` to friendly text and handles field errors from 422 validation responses for forms. Batch endpoints (marks, import) return per-row errors, shown inline in the row.
7. **Jobs.** `useJob(jobId)` polls every 2 s until a terminal status, then invalidates the related queries. Import failures link to `GET /v1/jobs/{id}/errors.csv`.
8. **Must-set-password.** If `must_set_password` is true, redirect every route to the set-password screen (`PUT /v1/me/password`).
9. **Support sessions.** When `is_support` is true, show a read-only banner across the app with the time left.

## 5. Build order

Each step is one Claude Code task (one branch, one PR). Run it in **plan mode** first, review the plan, then let it implement. Every step ends with: types regenerated, tests passing, the screens checked in a real browser.

### Phase A: Foundation

1. **Scaffold.** Vite + React + TS, Tailwind, shadcn init, TanStack Router/Query, Biome, Vitest, Playwright, the `gen:api` script (`openapi-typescript http://localhost:8000/openapi.json -o src/api/schema.d.ts`; open it once on the base host and once on a school host, since each host shows only its own API, and merge both into the schema). Add CLAUDE.md.
2. **API client and plumbing.** `client.ts` middleware (bearer, `X-Tenant-ID` in dev, refresh-on-401), `problem.ts`, `useJob`, date/phone helpers, Vite proxy, `host.ts` mode switch.
3. **App shell.** Responsive layout: sidebar on desktop, bottom nav on phones. Menu built from `/me` permissions and `/me/features` flags. Empty, loading and error states.

### Phase B: Auth and signup

4. **School login.** Password → OTP challenge → tokens; OTP-only login for parents and invited staff; set password; logout. Resend timer and masked phone shown.
5. **Platform login.** `/admin/v1/auth/login`, OTP verify, refresh, logout.
6. **Signup wizard** (base domain). Slug availability check as the user types (`GET /v1/tenants/slug-availability`), school details, levels offered, first admin; then `POST /v1/tenants` (202) and poll `GET /v1/tenants/{id}/status` until `trial`, then redirect to `https://<slug>.msingipro.co.ke/login`.

### Phase C: School setup

7. **Structure.** Academic years with terms and half-terms, classes (switch on/off), streams with class teacher, subjects, subject combinations. Bust the `structure` query after each write.
8. **Users and roles.** `/v1/users`, `/v1/roles`: invite staff, assign roles, deactivate.
9. **Staff and allocations.** Staff list/detail, teaching allocations per term (subject × stream × teacher), the "My classes" view from `/v1/me/allocations`.

### Phase D: Learners

10. **Learners.** Cursor-paged list filtered by class/stream/status, detail with guardians, placement history, optional subjects, stream change, exit.
11. **Import wizard.** Download template → upload (`/learners/import/uploads`) → column mapping (pre-filled from the suggestion) → dry run → show the row error report → real run (job polling).
12. **Promotion.** Year-end promotion with dry-run preview, repeaters excluded, then confirm.

### Phase E: Exams and marks (the critical screen)

13. **Grading settings.** Schemes and versions, band editor (shows gaps/overlaps across 0–100 before save), assignments with the "resolve" preview, aggregation policies, weighting templates, "template update available" banner.
14. **Exams.** Create an exam (term, curriculum, classes), add subjects and papers, composite exams with a weighting template, lock/unlock (unlock asks for a reason).
15. **Mark-entry grid.** Its own lazy chunk, budget-tested.
    - Rows = learners, columns = paper(s); arrow keys / Enter / Tab move between cells; special codes (absent, exempt, irregularity, withheld) through a keyboard shortcut or dropdown, never typed as 0.
    - Autosave: debounce edits (~800 ms) and send dirty cells with `PUT /v1/exams/{id}/marks` (≤500 per call). Per-row errors shown on the cell; saved/unsaved/error state per cell; retry on network failure; warn before leaving with unsaved edits.
    - CBE level papers show a level picker instead of a number.
    - Teachers see only their allocated streams; a locked exam makes the grid read-only.
    - Must work at 360 px wide (sticky learner column, horizontal scroll inside the grid only).
16. **Progress dashboard.** Completion per subject and stream (`/exams/{id}/progress`), "Send reminders" (`/exams/{id}/reminders`).

### Phase F: Results, report cards, SMS

17. **Publish and results.** Publish button for `results:publish`, with an optional "SMS parents" checkbox (`notify_parents`); job progress; results table per exam; learner results history; remarks editor (class teacher for own stream, principal for all). Under policy `NONE`, totals, means and positions are not shown at all (they also come back empty from the API).
18. **Report cards.** Branding form + logo upload, generate batch per class (job polling), download links (signed URLs, open in a new tab, never proxied), optional SMS of parent links.
19. **SMS.** Wallet balance, compose (audience picker: school/class/stream/learners/exam results/staff/phone list), template picker with placeholders, live preview from `/messages/preview` with GSM-7/UCS-2 unit count, send with `Idempotency-Key`, campaign list and recipient delivery status, templates CRUD, opt-outs.

### Phase G: Platform admin

20. **Tenants.** List/search, detail, change plan/status, SMS credit (`/admin/v1/tenants/{id}/sms/credit`).
21. **Feature flags.** List, edit with a required reason, kill switch, plan values, rollout percentage, tenant/user overrides, per-tenant resolved view.
22. **Support sessions.** Start (reason, read/admin, duration up to 60 min) → open the school host with the issued token; list, end, activity log.

### Phase H: Hardening

23. Bundle-size check in CI (fail if the mark-entry route goes over 300 KB gzipped, including shared chunks); Lighthouse on throttled 3G.
24. Playwright e2e for the golden path: signup → setup → import → exam → marks → lock → publish → report cards → SMS.
25. Accessibility pass (keyboard-only grid, focus management in dialogs), error-boundary coverage, Docker/nginx image for the SPA.

### Phase I: Parent portal and analysis (API available)

26. **Parent portal.** Guardian portal-access actions for school admins; parent learner switcher, learner summary, published results history and report-card downloads. Follow §8 and keep parent requests on `/v1/parent/*`.
27. **Analysis dashboard.** Add an exam Analysis tab with class/stream filters, completion counts, class/stream comparisons and subject status/grade/level distributions. Apply `show_mean` and `show_rank` before rendering metrics or fetching ranked data; see §9.
28. **Merit and improvement.** Cursor-paged merit list, positive-improvement view and leaders per class. Preserve published ranks and reset pagination when exam, filters, ordering or publication changes.
29. **Analysis exports.** XLSX/PDF actions, queued/running/failed states, polling of the returned analysis `status_url`, and signed downloads. Cover ranking-disabled exams, stale cursors/exports, permission loss and support sessions in frontend tests.

**Later (waits on the backend):** fees + M-Pesa C2B/STK, SMS wallet top-ups, KEMIS/KNEC exports and consent screens.

## 6. Working with Claude Code

### CLAUDE.md for the frontend repo (starting content)

```markdown
# msingipro-web
React 19 + TS + Vite SPA for the Msingi Pro API (../msingiproapi).

## Commands
- npm run dev | build | test | e2e | gen:api | lint

## Rules
- Never hand-write API types; run `npm run gen:api` and use `src/api/schema.d.ts`.
- All requests go through `src/api/client.ts`. Never call fetch directly.
- Gate UI on permission strings from /v1/me and flags from /v1/me/features, never on role names.
- Errors: switch on problem+json `code`, not `detail`.
- Lists use cursor pagination (`next_cursor`), never page numbers.
- 202 responses → poll with `useJob`.
- Mark-entry route must stay under 300 KB gzipped; no grid/table libraries there.
- Show dates in Africa/Nairobi; send UTC ISO strings.
- Mobile first: every screen must work at 360 px.
- Backend docs: ../msingiproapi/plan.md and prd.md. Read the matching router/schemas before building a screen.
```

### How to run each step

1. **Give Claude the backend as context.** Start sessions in the frontend repo with the API repo added (`claude --add-dir ../msingiproapi`) so it can read `app/modules/<module>/router.py` and `schemas.py` for exact behaviour (permissions, row checks, error codes) that the OpenAPI spec doesn't show.
2. **One step per session, in plan mode.** Example prompt:
   > Step 15 of frontend-plan.md: build the mark-entry grid. Read app/modules/exams/router.py, schemas.py and service.py in ../msingiproapi first. Plan the component structure, keyboard model and autosave queue, then wait for my approval.
3. **Keep the API running** (`docker compose up` in this repo, then `python -m app.cli migrate` and a seeded school) so Claude can regenerate types and test against real responses instead of guessing.
4. **Verify in the browser.** Ask Claude to open the screen with the Chrome integration (or Playwright) at 360 px and desktop widths, go through the flow, and check the console and network tab, especially the save payload size on the grid.
5. **Review before merging.** Run `/code-review` on each branch; `/security-review` on the auth and token steps (4, 5, 22).
6. **When the backend changes**, tell Claude to run `npm run gen:api` and fix the type errors; the compiler finds every affected screen.
7. **Parallel work:** steps inside the same phase that touch different modules (e.g. 18 and 19) can run in separate git worktrees in parallel.

## 7. Backend gaps found while planning

| Gap | Impact on frontend | Suggestion |
| --- | --- | --- |
| No CORS middleware | Dev must proxy; separate frontend domain impossible | Keep same-origin (proxy/LB) or add CORS limited to known origins |
| Refresh token returned in the body | Must be stored in JS-readable storage | Optional: httpOnly, `SameSite=Strict` refresh cookie per subdomain |
| OpenAPI split per host | `gen:api` needs two fetches merged | Optional: an env flag to serve the full spec in development |
| Invite expiry (72 h) not built | Invite screen can't show expiry yet | Finish in backend Phase 1 step 5 |
| Fees, payments and compliance endpoints unavailable | Fee, payment, consent and regulatory export screens remain deferred | Wait for their backend modules; analysis is available (see §9) |

## 8. Phase 3 parent portal handoff

The school host now exposes these endpoints. Regenerate API types before implementing the screens.

| Endpoint | Permission / behaviour |
| --- | --- |
| `POST /v1/guardians/{guardian_id}/portal-account` | `users:manage`; enable/link the parent account, returns `{user_id}`; repeatable |
| `DELETE /v1/guardians/{guardian_id}/portal-account` | `users:manage`; immediately remove the guardian's portal link, preserving their login and staff roles |
| `GET /v1/parent/learners` | `own_learners:read`; cursor-paged linked learners only |
| `GET /v1/parent/learners/{id}` | Learner summary; 404 for unlinked or unknown learners |
| `GET /v1/parent/learners/{id}/results` | Published results history with remarks; `NONE` continues to hide aggregates and ranks |
| `GET /v1/parent/learners/{id}/report-cards?exam_id=...` | Signed links for that learner's cards; only published exams |

All endpoints require `module.parent_portal`. Learner list/detail also require `module.students`, results require `module.exams`, and cards require `module.report_cards`. Parent learner reads reject support sessions. Existing staff endpoints keep their existing permissions; parents must use the new parent routes. Parent responses omit other guardians' contact/ID information.

Add a portal-access action to the guardian area for school admins. New parent accounts log in through the existing OTP request/verify endpoints; existing staff accounts retain their normal login flow. Accounts are linked by the school, never by a parent entering a learner's admission number. Parent-only users do not need to set a password.

Build a learner switcher, results history and report-card downloads on the school host. Gate them on `own_learners:read` and `module.parent_portal`; show an empty state when the school has not linked any learners. Signed PDF links expire after 15 minutes, so refetch when reopening a card. Fees and consent screens still wait for their modules.

After the 45-day trial, the API applies Free entitlements even if the expiry worker is delayed. Active paid schools keep their plan. Plan changes may take up to the existing 60-second tenant cache TTL to appear; feature caches no longer reuse values across plans.


## 9. Exam analysis API handoff

Implementation source: `app/modules/analysis/router.py`, `schemas.py`, `service.py` and `exports.py`. Regenerate school-host OpenAPI types before implementing; use the generated schemas rather than copying the field descriptions below into handwritten DTOs.

### Access and screen entry

All endpoints use the school host and bearer authentication, require `analysis:read`, and check both `module.analysis` and `module.exams`. Analysis is enabled on Standard/Premium by default; use resolved flags rather than testing plan names. Add an Analysis entry to exam detail for permitted users. Only published exams with a result snapshot can be analysed. Support sessions can read analysis, but cannot create exports; hide export actions when `is_support` is true.

The API reads published result rows and placement at publication. Later learner transfers do not move their results into a different stream. Do not compute grades, means, positions or deviation in the browser.

### Endpoints

Paths below are relative to `/v1/exams/{exam_id}/analysis`. Optional filter IDs are UUIDs; omit unset filters.

| Method / path | Inputs | Response / use |
| --- | --- | --- |
| `GET` (base path) | Optional query `grade_level_id`, `stream_id` | `ExamAnalysis`: metadata, display flags, class/stream summaries and subject distributions |
| `GET /merit-list` | Optional query filters, `order=rank` (default) or `improvement`, `limit` (default 50, range 1–200), `cursor` | `{items: MeritRow[], next_cursor}` |
| `GET /leaders` | Optional query filters, `limit` (default 10, range 1–50) | `{top: MeritRow[], most_improved: MeritRow[]}`; limit applies separately to each class |
| `POST /exports` | JSON `format: "xlsx" | "pdf"` (default `xlsx`), optional `grade_level_id`, `stream_id` | HTTP 202 with `ExportOut`; queues a private export for the caller |
| `GET /exports/{job_id}` | No additional inputs | `ExportOut`; owner-only status and a fresh download URL on success |

Example export body (omit filters to export the whole exam):

```json
{"format":"xlsx","grade_level_id":"00000000-0000-4000-8000-000000000001"}
```

### Response fields and presentation

`ExamAnalysis` contains `exam_id`, `exam_name`, `curriculum_code`, `published_at`, `show_mean`, `show_rank`, optional selected filter IDs, and arrays `classes`, `streams`, `subjects`. Show the publication time in Africa/Nairobi.

| Shape | Fields / rendering |
| --- | --- |
| Class/stream group | `grade_level_id`, `grade_level_name`, optional `stream_id`/`stream_name`, `learners`, `complete`, `incomplete`; optional `mean_points`, `mean_pct`, `average_deviation`, `grade_distribution` |
| Subject group | Class/stream identity plus `subject_id`, `subject_code`, `subject_name`, `entries`, `present`, `status_counts`, `grade_distribution`, `level_distribution`; optional `mean_pct`/`mean_points` |
| `MeritRow` | `learner_id`, `admission_no`, `name`, class/stream IDs and names, `complete`; optional means, `mean_grade`, `class_position`, `stream_position`, `deviation`, `previous_exam_id` |
| `ExportOut` | `job_id`, `status`, `status_url`; optional `download_url`, `error` |

Subject rows include both a class subtotal (no `stream_id`) and stream subtotals. Present them in separate views or group levels; summing both counts the same results twice. Counts cover published results, and optional-subject entries cover learners with that subject result. Distributions are code-to-count maps; missing keys do not imply an API failure. Numeric means use eligible non-null values, with subject numeric means restricted to `PRESENT` results. Decimal values serialize as strings; convert only for display/charting and preserve missing values rather than treating them as zero.

Use `show_mean` to control all mean/deviation metrics and overall grade distributions, and `show_rank` to control merit/leader requests and ranking UI. Policy `NONE` disables both: show completion and subject status/grade/level distributions, with no aggregate metrics or rankings. Fields whose values are unavailable are omitted from these responses (`response_model_exclude_none`); never display a missing position as 0.

Merit results are grouped by class, then sorted by published class rank or descending positive deviation. The rank view can include incomplete learners with missing aggregates/positions; the improvement view includes only complete learners with positive deviation and a previous exam. Leaders include complete, ranked learners only. Limits can cut through ties; keep the returned published ranks and order. Filtering a stream does not recalculate class or stream positions. An empty improvement list is a normal state.

### Queries, pagination and downloads

Key analysis queries by exam ID, class ID and stream ID; include order for merit and limit for leaders. Clear the stream filter when changing class. Load summary first and request merit/leaders only when `show_rank` is true. Reset the merit cursor when filters or ordering change, and invalidate analysis after an exam unlock or completed publish/republish job. Cursors are opaque and tied to the exam, publication, filters and ordering; do not decode or construct them.

For exports, poll the returned `status_url` every 2 seconds through the authenticated API client. Use an analysis-specific polling hook (or allow `useJob` to accept this URL), because the generic jobs endpoint does not return this download contract. Stop on `succeeded` or `failed`; show `error` on failure and provide a deliberate retry action that creates a new export. Do not automatically replay export POSTs after an uncertain network result: the endpoint has no idempotency-key contract.

Open `download_url` directly; do not proxy the file through the SPA. URLs expire after the configured storage TTL (15 minutes by default); refetch export status before reopening a download. Status is private to the creator and exam. Successful status reads validate the current publication: unlocking prevents new links, and republishing requires a new export. XLSX/PDF exports include summaries and distributions, plus merit/improvement tables when ranking is enabled; they follow the same visibility policy as the dashboard.

### Errors and acceptance checks

| HTTP / `code` | Frontend behaviour |
| --- | --- |
| 409 `not_published` | Show “Publish this exam to view analysis”; refresh exam state |
| 404 `analysis_ranking_disabled` | Hide ranked views and refresh summary flags; keep non-ranked analysis available |
| 422 `invalid_class` / `invalid_stream` | Clear or correct the invalid filter and reload |
| 400 `invalid_cursor` | Clear accumulated pages and restart from the first page |
| 409 `export_outdated` | Offer a new export for the current publication |
| 404 `job_not_found` | Show export unavailable; do not attempt another user's job |
| 404 `exam_not_found` | Show exam unavailable |
| 403 `forbidden` | Respect permission/support restrictions; refresh caller state as appropriate |

Keep the shared handling for disabled-module 404s and suspended-school errors. A queued export can fail if permission, flags or school status change before the worker runs; display its returned failure instead of waiting indefinitely.

Verify a published exam with multiple classes/streams, a ranking-disabled/NONE exam, incomplete/special-status results, empty improvement data, filter/cursor resets, ties, and both export formats. Check expired download links, unlock/republish invalidation, export ownership, and read-only support sessions. Use responsive tables and accessible distribution charts; provide a table/text equivalent for chart counts.
