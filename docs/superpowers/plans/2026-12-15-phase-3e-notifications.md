# Phase 3e: Notifications and Reminders Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `notify_role` and `remind_after_days` jobs create in-app notifications for the right users, shown by a bell in the app header. This is the last slice of phase 3.

**Architecture:**
- **Recipients.** `services/recipients.py` loads an org's active users as `Principal`s (cached 60 s per org) and keeps those whose scope covers the application, reusing `scope.application_scope_clause`.
- **Handlers.** `actions/notify_role.py` and `actions/remind_after_days.py` insert `notifications` rows and one audit row in the job's savepoint, so they commit with the job outcome (exactly-once).
- **API and UI.** Three `authenticated()` endpoints limited to the caller's own rows, and a bell with an unread badge and dropdown, polled every 30 seconds.

**Tech Stack:** existing only (FastAPI, SQLAlchemy, Alembic, TanStack Query, React Router). No new dependency, so `npmDepsHash` and `uv.lock` don't change.

**Spec:** `docs/superpowers/specs/2026-12-05-phase-3-background-work-design.md`, sections "Notifications and reminders (slice 3e)", "Cache (with 3b)", "Calls settled after the builder check" and "Verification → 3e".

## Decisions made in this plan

- **Latest transition = highest `id`, not latest `at`.** `at` defaults to `now()`, the transaction start, so a move that waited on the row lock can carry an earlier `at` than the move before it. `id` is a uuidv7 generated at insert, after the lock.
- **A reminder takes no lock on the application.** A lock could block a move, which the spec forbids. If a move commits just after the staleness check, the reminder is still sent; it was true when checked.
- **No-op codes.** A handler may return an `AppError` as an outcome note. The runner stores it in the succeeded attempt's `error` column; the job's `last_error` stays `NULL`. The Operations page already renders that column.
- **Nobody to notify is visible.** A job that finds no recipient succeeds with the note `notification.no_recipients` (addition to the spec), so Operations shows why nobody was notified.
- **`read-all` takes `{"up_to": <notification id>}`** (change to the spec, which has no body). Without it, a notification that arrived after the last poll would be marked read unseen.
- **The list returns the newest 30**, with the unread count over all rows. No paging in this phase.
- **Reads are audited.** CLAUDE.md requires an audit row for every service write. `notification.read` and `notification.read_all` are recorded only when a row changed.
- **Second demo evaluator.** `evaluator2@<slug>.test`, on no team, is the negative case the spec asks for.
- **Seeds stay unchanged.** No seed pipeline uses `remind_after_days`, so reminders are proven by tests, not in the demo.

## Global Constraints

- All CLAUDE.md rules: forced RLS, composite same-org FKs, `uuidv7`, `timestamptz`, `CHECK` instead of ENUM, `DbSession`, audit on service writes, parameterized SQL, a comment on every function, loop and conditional, 4-space indent.
- New error codes (add areas `notification` and `reminder` to `AREAS`):

  | Code | Kind | HTTP | Used |
  |---|---|---|---|
  | `reminder.stale` | conflict | 409 | attempt note: the application left the stage |
  | `notification.no_recipients` | not_found | 404 | attempt note: nobody in scope |

- Notification text, exactly:

  | `kind` | `title` | `body` |
  |---|---|---|
  | `stage_entered` | `{candidate} entered {stage}` | `{job title}` |
  | `stage_reminder` | `{candidate} is still in {stage}` | `{job title}: waiting for {days} day` (`days` when not 1) |

- `link` is `/jobs/{job_id}/applications/{application_id}`.
- Commits carry only the `Co-Authored-By` trailer, never a session link.
- Server tests need the project Postgres (`scripts/dev-db.sh start`, run by the owner). Never run two suites at once. Commands below run from `server/` or `web/` inside `nix develop`.

## Review Focus

1. **The application left the stage and came back before the reminder ran.** The old reminder is a no-op; only the one from the new entry fires. Test `test_reminder_is_stale_after_leaving_and_reentering` (Task 3).
2. **A notification arrives between the last poll and "Mark all read".** It stays unread. Test `test_read_all_keeps_newer_notifications_unread` (Task 4).
3. **A user calls `read` on another user's notification in the same org.** 404, and the row stays unread. RLS does not cover this case. Test `test_user_cannot_read_another_users_notification` (Task 4).
4. **The user holds two roles, or was deactivated.** One notification for the first, none for the second. Tests `test_user_with_two_roles_is_notified_once` and `test_inactive_user_is_not_notified` (Task 2).
5. **The notifications request fails.** The header and page keep working, and the dropdown shows the error. Test `shows the error in the panel and keeps the shell usable` (Task 5).

---

### Task 1: `notifications` table, model and repository

**Files:**
- Create: `server/alembic/versions/0006_notifications.py`, `server/openflow/models/notification.py`, `server/openflow/repositories/notifications.py`
- Modify: `server/openflow/models/__init__.py`; `server/tests/conftest.py` (`seed_engine_rows` adds one row per org, id key `notification`); `server/tests/test_rls.py` (`ORG_SCOPED_TABLES`, `INSERT_FOR_OTHER_ORG`, `NO_DELETE_TABLES`)
- Test: `server/tests/test_notifications_schema.py`

**Interfaces:**
- Produces, in `repositories/notifications.py`:
  - `insert_notifications(session, *, org_id: UUID, user_ids: Sequence[UUID], kind: str, title: str, body: str, link: str, created_by_job_id: UUID) -> None`
  - `list_for_user(session, user_id: UUID, limit: int) -> Sequence[Notification]` (by `id` descending)
  - `count_unread(session, user_id: UUID) -> int`
  - `find_for_user(session, user_id: UUID, notification_id: UUID) -> Notification | None`
  - `mark_read(session, user_id: UUID, notification_id: UUID) -> bool` (`True` only when it was unread)
  - `mark_read_up_to(session, user_id: UUID, up_to: UUID) -> int` (rows changed)

**Table** (follow `0005_documents.py` for `rls_statements` and `run_all`):

```sql
CREATE TABLE notifications (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    org_id uuid NOT NULL REFERENCES orgs (id),
    user_id uuid NOT NULL,
    kind text NOT NULL,
    title text NOT NULL,
    body text NOT NULL,
    link text NOT NULL,
    created_by_job_id uuid NOT NULL,
    read_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT notifications_kind_valid CHECK (kind IN ('stage_entered', 'stage_reminder')),
    CONSTRAINT notifications_link_is_app_route CHECK (link LIKE '/%' AND link NOT LIKE '//%'),
    UNIQUE (created_by_job_id, user_id),
    UNIQUE (org_id, id),
    FOREIGN KEY (org_id, user_id) REFERENCES users (org_id, id),
    FOREIGN KEY (org_id, created_by_job_id) REFERENCES background_jobs (org_id, id)
);
CREATE INDEX ix_notifications_org_user ON notifications (org_id, user_id, id DESC);
CREATE INDEX ix_notifications_org_created_by_job ON notifications (org_id, created_by_job_id);
GRANT SELECT, INSERT, UPDATE ON notifications TO openflow_app;
```

- [ ] **Step 1: Write failing tests** (insert as `app_conn` with org A's context):
  - `test_cross_org_user_rejected` and `test_cross_org_job_rejected`: `IntegrityError` matching `foreign key`;
  - `test_one_notification_per_job_and_user`: the same pair twice raises `IntegrityError`;
  - `test_link_must_be_an_app_route`: `https://evil.test` and `//evil.test` each raise `IntegrityError`;
  - `test_app_role_cannot_delete_notifications`: `permission denied`.
- [ ] **Step 2:** `uv run pytest tests/test_notifications_schema.py -q`. Expected: FAIL, relation `notifications` does not exist.
- [ ] **Step 3:** Write the migration, model, repository and the `test_rls.py`/`conftest.py` entries.
- [ ] **Step 4:** `uv run pytest tests/test_notifications_schema.py tests/test_rls.py -q`. Expected: all pass.
- [ ] **Step 5:** Commit `feat(notifications): add the notifications table and repository`.

### Task 2: Recipients, outcome notes and the `notify_role` handler

**Files:**
- Create: `server/openflow/services/recipients.py`, `server/openflow/services/notifications.py`, `server/openflow/actions/notify_role.py`
- Modify:
  - `server/openflow/repositories/roles.py`: `list_active_user_access`
  - `server/openflow/repositories/applications.py`: `EmailSubject.job_id`
  - `server/openflow/actions/context.py`: `TemplateContext.job_id`, not exposed to templates
  - `server/openflow/worker/handlers.py`, `server/openflow/worker/runner.py`: outcome notes
  - `server/openflow/core/error_catalog.py`: both codes and areas
  - `server/openflow/services/orgs.py`, `server/openflow/services/demo.py`: cache invalidation
- Test: `server/tests/actions/test_notify_role.py`, `server/tests/worker/test_runner.py`

**Interfaces:**
- Consumes: `insert_notifications` from Task 1.
- Produces:
  - `Handler = Callable[[AsyncSession, JobContext], Awaitable[AppError | None]]`. `None` means plain success. `record_success(session, job, note: AppError | None)` stores `error_record(note)` in the attempt.
  - `roles.list_active_user_access(session, org_id: UUID) -> list[UserAccess]`, where `UserAccess(user_id: UUID, role_keys: list[str], grants: list[tuple[str, str]])` covers every user with `is_active`.
  - `recipients.active_principals(session, org_id: UUID) -> tuple[Principal, ...]`, through `PRINCIPALS_CACHE = OrgCache("notification_principals", maxsize=256, ttl=60)`, built with `authz.combine_grants`.
  - `recipients.invalidate(org_id: UUID) -> None`, called by `create_org` and `create_demo_users` after their role and user writes.
  - `recipients.in_application_scope(session, principals: Sequence[Principal], permission: str, application_id: UUID) -> list[Principal]`. It selects one labelled `application_scope_clause` column per principal in a single query, in batches of 500 (Postgres allows 1,664 columns per SELECT).
  - `notifications.notify(session, ctx: JobContext, recipients: Sequence[Principal], *, kind: str, title: str, body: str, link: str) -> AppError | None`. It inserts the rows and one audit row, or returns the `notification.no_recipients` note and writes nothing.
  - `notifications.application_link(job_id: UUID, application_id: UUID) -> str`
- Audit row: `action="notification.created"`, `actor_id=None`, entity `application`, `data={"job_id", "kind", "user_ids"}`.
- `build_handlers` always registers `notify_role`; it needs no settings.

- [ ] **Step 1: Write failing tests.** Setup: put `evaluator` on the Tech job's team, seed a Tech application in `tech_screen` with a passing submission, move it to `interview_loop`, then drain a worker.
  - `test_evaluator_on_team_gets_one_notification`: one row for that user with `kind == "stage_entered"`, `title == "<candidate> entered Interview loop"`, the exact `link`, and `read_at is None`; one `notification.created` audit row listing exactly that user id; a second `drain()` returns 0 and adds no row;
  - `test_evaluator_off_team_gets_none`: a second evaluator off the team has no row;
  - `test_user_with_two_roles_is_notified_once`: the team evaluator also holds `hiring_manager`;
  - `test_inactive_user_is_not_notified`: `is_active = false` before the drain;
  - `test_other_org_is_never_notified`: org B has no rows;
  - `test_no_recipients_succeeds_with_a_note`: empty team; job `succeeded`, `last_error is None`, attempt `error["code"] == "notification.no_recipients"`, no audit row;
  - `test_failure_after_insert_leaves_no_notification`: wrap the handler to raise after it ran; zero rows after the first attempt, and exactly one after a successful retry;
  - `test_principals_are_cached_until_invalidated`: a role assigned after the first lookup appears only after `recipients.invalidate(org_id)`.

  In `test_runner.py`, `test_handler_note_is_stored_on_the_succeeded_attempt`: outcome `succeeded`, `error["code"]` equals the note's code, job `last_error is None`.
- [ ] **Step 2:** `uv run pytest tests/actions/test_notify_role.py tests/worker/test_runner.py -q`. Expected: FAIL on the missing modules.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Rerun, adding `tests/actions tests/test_error_guards.py tests/test_orgs.py`. Expected: all pass.
- [ ] **Step 5:** Commit `feat(notifications): notify in-scope role holders from the worker`.

### Task 3: `remind_after_days` handler

**Files:**
- Create: `server/openflow/actions/remind_after_days.py`
- Modify: `server/openflow/repositories/transitions.py`, `server/openflow/worker/handlers.py`
- Test: `server/tests/actions/test_remind_after_days.py`

**Interfaces:**
- Consumes: `recipients`, `notifications.notify` and outcome notes from Task 2; `moves.principal_holds_stage_role` and `moves.MOVE_PERMISSION` (existing).
- Produces: `transitions.get_latest_transition_id(session, application_id: UUID) -> UUID | None`, ordered by `id` descending.
- Order of work: staleness check first (return the `reminder.stale` note), then recipients. A recipient holds `application.move`, is in that permission's scope for the application, and passes `principal_holds_stage_role` for the stage.

- [ ] **Step 1: Write failing tests.** Queue the job with `outbox.enqueue_stage_actions` and a stage carrying `{"type": "remind_after_days", "days": 3}`, as `test_outbox.py` does. Make it due by updating `run_at`.
  - `test_reminder_is_not_claimed_before_it_is_due`: `drain()` returns 0 before `run_at` is changed;
  - `test_due_reminder_notifies_who_can_act`: DepEd `initial_eval` (allowed roles `hr_admin`, `evaluator`); exactly `hr_admin` is notified. `owner` and `recruiter` lack the stage role, and `evaluator` lacks `application.move`. Title `<candidate> is still in <stage name>`, body ends `waiting for 3 days`;
  - `test_empty_allowed_roles_notifies_every_mover_in_scope`: DepEd `assessment`; owner, hr_admin, recruiter and the team's hiring_manager; not evaluator or viewer;
  - `test_stale_reminder_is_a_noop`: the application moved on; job `succeeded`, attempt `error["code"] == "reminder.stale"`, no notification;
  - `test_reminder_is_stale_after_leaving_and_reentering`: a later transition enters the same stage; the old job is stale;
  - `test_latest_transition_ignores_the_at_column`: the newer transition has an earlier `at`; the newer id is returned.
- [ ] **Step 2:** `uv run pytest tests/actions/test_remind_after_days.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement and register the handler.
- [ ] **Step 4:** Rerun with `tests/actions tests/worker tests/test_outbox.py`. Expected: all pass.
- [ ] **Step 5:** Commit `feat(notifications): remind whoever can act on a stalled stage`.

### Task 4: Notifications API

**Files:**
- Create: `server/openflow/schemas/notifications.py`, `server/openflow/api/routers/notifications.py`
- Modify: `server/openflow/services/notifications.py`, `server/openflow/main.py`, `server/tests/test_route_coverage.py` (only if it lists known routes explicitly)
- Test: `server/tests/test_notifications_api.py`

**Interfaces:**
- `NotificationOut`: `id`, `kind`, `title`, `body`, `link`, `read_at: datetime | None`, `created_at`.
- `NotificationListOut`: `items: list[NotificationOut]`, `unread_count: int`.
- `ReadAllIn`: `up_to: UUID`.

| Route | Answer |
|---|---|
| `GET /api/notifications` | 200 `NotificationListOut`, newest 30 |
| `POST /api/notifications/{id}/read` | 204; `resource.not_found` (404) unless the row is the caller's |
| `POST /api/notifications/read-all` | 204 |

All three use `authenticated()` and filter on `principal.user_id`.

- [ ] **Step 1: Write failing tests:**
  - `test_list_is_own_newest_first_with_unread_count`: 31 own rows and one of another user give 30 items, newest first, and `unread_count == 31`;
  - `test_read_marks_once_and_audits_once`: two calls both answer 204, `read_at` keeps its first value, one `notification.read` audit row;
  - `test_user_cannot_read_another_users_notification`: 404 and the row stays unread;
  - `test_other_org_notification_is_not_found`: 404;
  - `test_read_all_keeps_newer_notifications_unread`: `up_to` is the second newest; only the newest stays unread;
  - `test_read_all_leaves_other_users_unread`;
  - `test_anonymous_is_rejected`: 401 on all three routes.
- [ ] **Step 2:** `uv run pytest tests/test_notifications_api.py -q`. Expected: FAIL with 404s.
- [ ] **Step 3:** Implement and register the router.
- [ ] **Step 4:** Rerun with `tests/test_route_coverage.py`. Expected: all pass.
- [ ] **Step 5:** Commit `feat(notifications): add the notifications API`.

### Task 5: Bell in the app shell

**Files:**
- Create: `web/src/features/notifications/queries.ts`, `web/src/features/notifications/NotificationBell.tsx`
- Modify: `web/src/routes/AppShell.tsx` (bell before the user name); `web/src/routes/AppShell.test.tsx` (switch `mockFetch` to `mockFetchRoutes`, because the bell adds a request)
- Test: `web/src/features/notifications/NotificationBell.test.tsx`

**Interfaces:**
- `useNotifications()`: key `["notifications"]`, `refetchInterval: 30_000`, `refetchOnWindowFocus: "always"` (the default `staleTime` would skip a focus within 30 s).
- `useMarkRead()` and `useMarkAllRead()`: mutations that invalidate `["notifications"]`.
- `NotificationBell()`: no props.

**Behaviour:**
- Button label `Notifications, 3 unread`, or `Notifications` when there are none; `aria-expanded`; badge capped at `99+`.
- The panel lists each item as a `Link` with title, body and time; unread items are visually distinct.
- Clicking an item marks it read if unread, closes the panel and navigates.
- "Mark all read" appears only with unread items and sends `up_to: items[0].id`.
- Escape and a click outside close the panel; Escape returns focus to the button.
- Empty state: `No notifications yet`.

- [ ] **Step 1: Write failing tests:**
  - `shows the unread count on the bell`;
  - `caps the badge at 99+`;
  - `opens an item, marks it read and navigates to its link`;
  - `does not mark an already read item again`;
  - `mark all read sends the newest id`;
  - `closes on Escape and on an outside click`;
  - `shows the empty state`;
  - `shows the error in the panel and keeps the shell usable`.
- [ ] **Step 2:** `npm test -- NotificationBell`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `npm test && npm run lint && npm run typecheck`. Expected: all pass.
- [ ] **Step 5:** Commit `feat(web): show notifications in a header bell`.

### Task 6: Demo data, docs and whole-slice verification

**Files:**
- Modify: `server/openflow/services/demo_data.py`, `server/openflow/services/demo.py`, `server/tests/test_e2e_pipelines.py`, `web/src/features/auth/DevQuickLogin.tsx` (add "Evaluator 2") and its assertions in `LoginPage.test.tsx`, `README.md`, `AI_DISCLOSURE.md`
- Create: `docs/decisions/0013-notifications.md`, `docs/decisions/phase-3-retro.md`

**Interfaces:**
- `demo_data.TEAM_ROLES_BY_SEED = {DEPED_SLUG: ("evaluator", "hiring_manager"), TECH_SLUG: ("evaluator",)}` replaces `DEPED_TEAM_ROLES`; `open_job` uses it for every seed.
- `create_demo_users` also creates `evaluator2@<slug>.test` ("Evaluator 2", role `evaluator`); `seed_demo_org` returns its email too.

- [ ] **Step 1: Update and add failing tests** in `test_e2e_pipelines.py`:
  - `test_seed_demo_runs_once`: `job_team` has 3 rows per org, one of them on the Tech job;
  - `test_demo_tech_team_evaluator_is_notified`: seed, drain a worker built with `build_handlers(None)`; in `demo-a`, `evaluator` has one notification (Yuki Tanaka) and `evaluator2` has none.
- [ ] **Step 2:** Run both. Expected: FAIL.
- [ ] **Step 3:** Implement the demo change and correct the two "tech job has no team" comments in `demo_data.py`.
- [ ] **Step 4:** Write the docs:
  - ADR 0013: the decisions above, rejected alternatives (websocket, ordering by `at`, locking the application) and the AI Assistance section with the second box unticked;
  - phase 3 retro, in the format of `phase-2-retro.md`;
  - README: a Notifications section, the `evaluator2` login, and the outdated "until then only `test_noop` runs" line;
  - AI_DISCLOSURE: one row for this session, covering the CI workflow (PR #9) and phase 3e.
- [ ] **Step 5:** `nix flake check --keep-going --print-build-logs --max-jobs 1`. Expected: `all checks passed!`.
- [ ] **Step 6:** Run the `spec-reviewer` subagent on the branch diff against this plan and the spec; fix blocking gaps.
- [ ] **Step 7:** Commit `feat(demo): put an evaluator on the tech team` and `docs: add adr 0013 and the phase 3 retro`.

## Manual check (owner)

Existing demo data predates the new team, so reset it first. `rm -rf .demo-data` deletes the demo database and its PDFs.

1. `rm -rf .demo-data`
2. `nix run .#demo`, then open http://localhost:8080.
3. Sign in as `evaluator@demo-a.test`: the bell shows 1 unread, "Yuki Tanaka entered Interview loop". Clicking it opens the application.
4. Sign in as `evaluator2@demo-a.test`: the bell shows nothing unread.
5. Send a screenshot of the open dropdown for `docs/screenshots/phase-3e-bell.png`.

## Risks

- **Backlog.** `notify_role` jobs queued since 3b have had no handler. The first worker with this code runs them all, so an existing database gets late notifications once.
- **Stale recipients.** Role or user changes reach the worker up to 60 seconds late (accepted by the spec).
- **Rollback.** Revert the PR and downgrade to revision 0005, which drops `notifications`. Jobs of both kinds then stay queued again.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
