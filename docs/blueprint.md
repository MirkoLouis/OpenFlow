# Configurable ATS — Blueprint
2026-11-16 · @Mark Leo Bagood
Build a workflow engine for hiring, not a hiring app. The steps differ between organizations, but the entities underneath stay the same everywhere. That shared core is what the product ships. Each buyer configures their own steps on top of it.
## What an ATS is
An applicant tracking system records every candidate's path from a job opening to a decision. It also keeps an audit trail of who decided what and why. Every ATS has the same core objects:
| Object | What it is | Why it matters |
| Requisition / job | An approved opening: title, department, headcount, location | Often needs approval before posting; one job can fill several seats |
| Candidate | A person, independent of any job | One person can apply many times; dedup happens here |
| Application | Candidate × job — the thing that moves through stages | Status lives here, not on the candidate |
| Stage | One step of the process for that job | The part that differs between organizations |
| Evaluation | A form filled at a stage: scores, checklist, pass/fail, remarks | What a step actually needs from people |
| Decision / transition | Moving an application between stages, with actor + reason | Audit, time-in-stage, funnel reports |
| Communication / document | Emails, notices, offer letters, generated files | Most of the manual labour in your DepEd build |

The candidate/application split matters most here. Your RSP schema puts `status` on `applicants`, so one person applying to two vacancies becomes two people. Commercial ATSs keep the person and their applications separate.
## How processes differ
The skeleton is mostly the same everywhere: intake, then screening, then assessment, then a decision, then an offer or appointment, then a handoff. What changes is the number of steps, what each step checks, who signs off, and how much volume moves through.
| Organization type | Typical stages | What is distinctive |
| DepEd / government | Vacancy publication → submission → initial evaluation against qualification standards (education, training, experience, eligibility) → assessment → ranking → appointment / assignment | Rules are fixed by regulation; per-criterion qualified/disqualified with reasons; formal notices and reports; publication and posting rules |
| Tech company | Application review → recruiter screen → technical screen / take-home → interview loop (several interviewers) → debrief / hiring committee → offer → negotiation | Structured scorecards per interviewer; many people per stage; offer approval chains; candidate scheduling |
| BPO / high-volume | Walk-in or online apply → initial interview → language / typing assessment → final interview → job offer, often same day → batch start date | Throughput over depth; bulk actions; hiring in "waves" tied to a training class |
| SME / retail | Apply → interview → hire | Two or three steps; one person does everything; needs to be dead simple |
| Healthcare / regulated | Screening → interview → licence / credential verification → background and medical requirements → offer | Document checklists with expiry dates; compliance gates that block progress |

What varies, then: stage count and order; the form attached to each stage; who can act on it; the conditions to move forward (gates); what happens automatically on entering a stage (email, document, task); branching (pass, fail, waitlist, no-show); and volume. Everything else in this blueprint follows from making those seven things data instead of code.
## Core idea: the workflow is data
In RSP, the process is compiled into the schema. `applicants.status` is an 11-value `ENUM` (`PENDING` … `ASSIGNED`, `COMPLETED`). The DepEd scoring criteria are fixed columns (`scoreEducation`, `scorePbet`, `scorePpstCoi`, …). Supporting a different process there means a migration plus code changes. In the configurable version, those become rows that an admin edits.
[embed: configurable pipeline · template → version → job → application ref=node/4affa33d-9042]
The engine is a finite-state machine whose transition table is loaded from the database instead of written in code. The backend is the only place a transition is enforced. On every move it checks four things: the transition is allowed, the gate is satisfied, the actor's role has permission, and the application's version matches. Hiding a button in the UI is only cosmetic.
Design rules that keep this tractable:
  - **Versioning.** Publishing a template creates an immutable version. A job pins one version, so editing the template never changes the process for applicants already in it. Without this, deleting a stage leaves applications pointing at nothing.
  - **Milestones for reporting.** Stage names are free-form, so funnel and time-to-hire reports can't compare "Initial Evaluation" with "Recruiter Screen". Each stage maps to one of a small fixed set of milestones, and reports group by milestone. Greenhouse uses the same pattern: custom stages are mapped to standardized milestones for cross-job comparison.
  - **Declarative gates, no admin code.** Gates are JSON condition trees evaluated by a small interpreter, for example `{"all": [{"form": "initial_eval", "field": "*.status", "eq": "QUALIFIED"}]}`. Never run user-supplied Python or JS. A JSON format such as JsonLogic is enough, and it can be checked on save.
  - **Forms as JSON Schema.** Each stage's evaluation form is a JSON Schema document plus a UI hint schema. The frontend renders it, and the backend validates submissions against it with the same schema, so there is one definition and two enforcement points.
  - **History is the source of truth.** `stage_transitions` is append-only (who, from, to, when, reason). `applications.current_stage` is a cached value derived from it. Time-in-stage, funnel reports and the audit trail all come from the history.
  - **Ship templates, not blank pages.** Seed the install with "DepEd Teacher I", "Tech — Software Engineer", "BPO — Customer Service" and "Simple 3-step". The buyer clones the closest one. This is also how you prove the engine works: one engine, four very different processes, no code changes.
## Building the hiring steps (buyer side)
Buyers build their process by dragging stages into an ordered list and filling in a settings panel written in plain sentences. They never see JSON. The pipeline definition from the core idea is what this screen saves. It is also a separate product surface with its own phase in the roadmap.
[embed: pipeline builder · library, pipeline list, stage settings ref=node/fe7ad25d-5a7e]
**Layout.** A stage library sits on the left, the pipeline as a vertical list of stage cards in the middle, and the selected stage's settings on the right. Reordering and inserting both use `@dnd-kit/sortable`. Its keyboard sensor lets someone without a mouse pick up a card with Space and move it with the arrow keys. A "+" button between cards does the same as a drag, for people who don't think to drag.
**Why a list and not a flowchart canvas.** Almost every real process is a straight line with standard exits. Branches are handled per stage with "Can also go to" checkboxes (skip, waitlist, back to a previous stage). A free-form graph editor lets buyers draw loops and dead ends that they then have to debug. A list makes those mistakes impossible to draw.
**What the buyer can't break.**
  - Applied is the locked start. Hired, Not selected and Withdrawn are locked outcomes. Every stage can always reach Not selected and Withdrawn.
  - Every stage must have a milestone (picked from a dropdown) so reports keep working.
  - A rule can only reference fields on forms in earlier stages. The dropdowns offer nothing else.
**The settings panel, in sentences.**
| Section | What the buyer does | What is saved |
| Basics | Name, milestone, text shown to the applicant on their status page | Stage key, milestone, i18n strings |
| Form | Drag fields from a field palette: short text, number, date, dropdown, file upload, 1–5 score, pass/fail + reason, checklist | JSON Schema + UI schema |
| Moving on | "Allow moving forward when [all / any] of [criteria] [are] [Qualified]", or "[average score] [≥] [3.5]" | Condition tree for the gate |
| Can also go to | Checkboxes of other stages + waitlist | Allowed transitions |
| When an applicant enters | "Send [email template]", "Generate [document template]", "Notify [role]", "Wait [n] days then remind" | Action list for the queue |
| Who can act | Which roles may evaluate / move here | Stage-level permission filter (see Roles) |

**Before publishing.** A **Check** panel lists problems in plain words, each linking to the stage it's about. Examples: "Ranking has no way to continue", "Email 'Notice of Qualification' uses {score}, which this stage's form doesn't have". **Test run** walks a fake applicant through the draft, filling the forms and firing the emails into a preview inbox, and saves nothing. **Publish** creates the new version. If jobs are still on the old version, the buyer chooses "keep them on v3" or "move them to v4". Moving them opens a mapping screen that pairs each old stage with a new one for applicants already in progress.
Also needed: autosave of drafts, undo/redo (keep the draft as an immutable value and push snapshots), and starting from a template gallery instead of a blank page.
**Templates buyers make themselves.** Buyers can make templates at three levels. Every level works the same way: a right-click "Save as template" on something already built, and it appears in the matching library.
| Level | Example | Saved from | Appears in |
| Field set | "DepEd QS criteria": education, training, experience, eligibility, each pass/fail + reason | A group of fields selected in the form builder | Field palette, beside the single field types |
| Stage | "Panel interview": form, 1–5 scorecard, gate "average ≥ 3.5", invite email, interviewers notified | A stage card's menu | Stage library, under "Your stages" above the built-in ones |
| Pipeline | "Teacher I — Division standard" | The pipeline header menu, or any published version | Template gallery when creating a job or a new pipeline |

**Copy on use, not linked.** Dropping a stage template into a pipeline copies its definition. Editing the template later doesn't silently change pipelines already built from it. That matches the frozen-version rule: a running process never changes underneath its applicants. The copy keeps a note of where it came from ("from Panel interview v3"). When the template has a newer version, the builder shows "Update available" with a side-by-side diff, and the buyer chooses whether to apply it.
**Templates are versioned and permissioned.**
  - Templates use the same draft → publish flow as pipelines.
  - Who can create or publish them is controlled by `template.manage` (add this to the Process setup row of the permission catalog).
  - Built-in templates are read-only. To change one, "Duplicate" it first.
**Sharing between installs.** Each buyer runs their own server, so there's no central marketplace. Instead, templates export to a JSON file and import on another install. A division office could send its standard pipeline to every school this way. An imported template can refer to things that don't exist in the receiving install, such as roles, email templates or document templates. Import then shows a mapping step ("Evaluator → which of your roles?") and refuses to publish until every reference is resolved. The file carries a schema version so older installs can reject files they don't understand.
## Roles and permissions
Roles are buyer-defined: a name plus a checklist of permissions. The install ships six preset roles to clone, and only Owner is fixed. Permissions themselves are defined in code, because each one corresponds to a check in the backend. Buyers combine permissions into roles, but they can't invent new ones. This is standard role-based access control (RBAC) with roles stored as data.
**How "every action" stays true.** Every FastAPI route declares its permission, for example `Depends(require("application.move"))`. A test walks `app.routes` and fails the build if any route has none. The checklist UI is generated from the same registry, with each permission's label and description. So adding a feature without adding its checkbox breaks CI.
**A checkbox alone isn't enough: add a scope.** "Can view applications" means different things for an HR admin and for an interviewer. Each granted permission therefore also carries a scope: **All** (whole organization), **Assigned jobs** (jobs where the user is on the hiring team), or **Own** (records the user created or was assigned to). Without scopes, buyers end up creating one role per department.
**Permission catalog** (draft; the registry in code is the authority):
| Area | Permissions |
| Jobs | `job.view` · `job.create` · `job.edit` · `job.publish_posting` · `job.close_reopen` · `job.delete` · `job.manage_team` |
| Candidates | `candidate.view` · `candidate.view_sensitive` (contact details, IDs, salary expectation) · `candidate.create` · `candidate.edit` · `candidate.merge` · `candidate.delete` · `candidate.import` · `candidate.export` |
| Applications | `application.view` · `application.move` · `application.reject` · `application.reopen` · `application.withdraw_on_behalf` · `application.bulk_action` · `application.override_gate` (logged with a required reason) |
| Evaluations | `evaluation.submit` · `evaluation.view_own` · `evaluation.view_others` · `evaluation.edit_after_submit` |
| Communication | `message.send` · `message.bulk_send` · `message_template.manage` |
| Documents | `document.view` · `document.upload` · `document.generate` · `document.delete` · `document_template.manage` |
| Process setup | `pipeline.view` · `pipeline.edit_draft` · `pipeline.publish` · `pipeline.migrate_jobs` · template.manage · `form.manage` · `custom_field.manage` |
| Reports | `report.view` · `report.export` |
| Administration | `user.view` · `user.invite` · `user.deactivate` · `role.manage` · `org.settings` · `integration.manage` · `audit_log.view` · `backup.run` · `data_retention.manage` |

`evaluation.view_others` is worth separating out. Withholding it from interviewers until they submit their own scorecard prevents anchoring on colleagues' scores, which is a standard structured-interview practice.
**Preset roles** (cloneable; only Owner is locked):
| Preset | Covers | Default scope |
| Owner | Everything; cannot be edited or deleted | All |
| HR Admin | Everything except billing-level org settings and backups | All |
| Recruiter | Jobs, candidates, applications, messages, documents, reports | All or Assigned jobs |
| Hiring manager | View + move + evaluate, approve offers | Assigned jobs |
| Evaluator / Interviewer | View candidate (no sensitive fields), submit own evaluation | Assigned jobs, Own |
| Viewer / Auditor | Read-only on everything incl. audit log, except the user list and background jobs; nothing else | All |

A DepEd install would clone these into RSP's three roles (Superadmin, Admin, Evaluator), plus others it needs, such as School Head.
**Role editor UX.** Permissions are grouped by area, with a select-all checkbox per group, a scope dropdown per row, and a search box. Dependencies are ticked automatically: ticking `application.move` also ticks `application.view`. A **Preview as this role** button shows what the role can see. Each change shows how many users it affects before saving.
**Two layers of checks.** The role grants a permission globally, and a stage's "Who can act" setting can narrow it. Moving an application at the Ranking stage requires both `application.move` in scope and the user's role being listed on that stage. Neither layer can widen the other.
**Guardrails.**
  - At least one active Owner must exist at all times.
  - A user can't remove `role.manage` from their own last role.
  - Every role and permission change goes to `audit_log`.
  - Optionally, block the same user from both submitting an evaluation and approving the final decision on that application (separation of duties). Government buyers tend to need this.
## Domain model
The stable entities are ordinary relational tables. The parts that vary per buyer are JSON documents that sit inside a few of them. Every table carries `org_id`, even in a self-hosted single-organization install. A division office hosting several schools, or a later hosted offering, then needs no schema change.
| Table | Holds | Notes |
| `orgs`, `users`, `roles`, `role_grants` | Organizations, accounts, RBAC | Roles are data: role_grants rows of (role, permission key, scope); the permission keys come from a registry in code, not a table buyers edit |
| `pipeline_templates` | Editable draft of a process | Owned by an org; built-in rows are read-only. Same table holds stage templates and field sets (a kind column), each with versions and a source pointer |
| `pipeline_versions` | Immutable published definition (`definition jsonb`) | Stages, milestones, gates, transitions, actions; validated on publish |
| `form_definitions` | Versioned JSON Schema + UI schema | Referenced by stage key from a pipeline version |
| `field_definitions` | Custom fields on candidates / jobs | Type, label, required, options; values in `custom jsonb` on the owning row |
| `jobs` | Vacancy / requisition, `pipeline_version_id` | Headcount, status (draft, open, closed), posting dates |
| `candidates` | The person | Unique-ish on normalized email/phone; dedup candidates via trigram similarity |
| `applications` | Candidate × job, `current_stage_key`, `pipeline_version_id` | Unique (`job_id`, `candidate_id`) |
| `stage_transitions` | Append-only move log | `from_stage`, `to_stage`, `actor_id`, `reason`, `at`; feeds reports |
| `form_submissions` | One evaluator's filled form at a stage (`data jsonb`) | Validated against its schema version; several per stage for panel interviews |
| `files` | Uploaded / generated documents | Blob on disk or S3-compatible storage; metadata here |
| `message_templates`, `outbound_messages` | Email/SMS templates and sent log | Outbox pattern: rows written in the same transaction as the move |
| `jobs_queue` | Background work | `FOR UPDATE SKIP LOCKED` workers; attempts, `run_after`, dead-letter state |
| `audit_log` | Every write by every user | Required for government buyers and for any data-privacy request |

The core of a move, so you can see where the transaction boundary sits:
```
BEGIN;
-- lock the application so two evaluators can't move it at once
SELECT current_stage_key, pipeline_version_id
  FROM applications WHERE id = $1 AND org_id = $2 FOR UPDATE;
-- (app code: load version definition, check transition + gate + role)
INSERT INTO stage_transitions (application_id, from_stage, to_stage, actor_id, reason)
  VALUES ($1, $3, $4, $5, $6);
UPDATE applications SET current_stage_key = $4, updated_at = now() WHERE id = $1;
INSERT INTO jobs_queue (kind, payload) VALUES ('on_enter_actions', jsonb_build_object('application_id', $1, 'stage', $4));
COMMIT;
```
The on-enter actions (emails, document generation) go through the queue instead of running inline. A slow SMTP server then can't hold the transaction open, and a failed email can't roll back a decision. This replaces the chunking and SSE workarounds you built in RSP for bulk email timeouts.
The Philippine Data Privacy Act (RA 10173) applies to applicant data. Plan per-org retention settings, purge or anonymisation of rejected applicants after N months, and consent capture on the application form from the start.
## Database: PostgreSQL, not MySQL or NoSQL
Use PostgreSQL. A document store adds nothing here, and MySQL lacks three features this design depends on.
**Why not NoSQL.** The variable parts (forms, custom fields, pipeline definitions) are a small set of documents. Everything around them is strongly relational and needs multi-row transactions: a move writes a transition, updates the application, and enqueues work atomically. Postgres `jsonb` handles the documents inside the relational database, with GIN indexes and containment queries (`data @> '{"status":"QUALIFIED"}'`). MongoDB would make the relational 80% harder to save the document 20%, which is already solved. Redis isn't needed either, because the queue lives in Postgres.
| Need in this design | PostgreSQL | MySQL 8.x |
| Variable-shape data (forms, custom fields) | `jsonb` + GIN index, containment and path queries | `JSON` type; index only through generated columns / functional indexes per path |
| Authorization in the data layer (org isolation) | Row-Level Security policies | No RLS — every query must remember `WHERE org_id = ?` |
| Fuzzy duplicate detection on import | `pg_trgm` similarity + trigram GIN index | No built-in equivalent (`SOUNDEX` only) |
| Search across applicants | `tsvector` full-text with ranking and weights | InnoDB `FULLTEXT` — workable, fewer controls |
| Migrations that fail cleanly | Transactional DDL — a failed Alembic migration rolls back | DDL commits implicitly — a failed migration can leave the schema half-applied |
| Queue on the database | `FOR UPDATE SKIP LOCKED` | `FOR UPDATE SKIP LOCKED` (8.0+) |
| Partial indexes (e.g. only open applications) | Yes | No |
| Matches the job posting | Named explicitly ("PostgreSQL mastery") | No |

Transactional DDL matters a lot for a self-deployable product. Buyers run your migrations unattended on their own servers when they upgrade. A half-applied migration on a customer's machine is a support call you can't fix remotely.
Your MySQL experience transfers: indexing, `FOR UPDATE` locking, normalization. What's new is RLS, `jsonb`, and isolation levels, which is what the posting is testing.
## Stack, deployment and Nix
Use React + TypeScript with FastAPI. Ship it as a server that buyers run with Docker Compose on either Windows or Linux. Nix builds everything, but buyers never need Nix.
| Layer | Choice | Why |
| Frontend | React + TypeScript, Vite, TanStack Query (server state), React Hook Form | Vue 3 would work just as well technically, but the posting names React/TS |
| Pipeline editor | Ordered stage list with drag-and-drop first (dnd-kit); a graph canvas (React Flow / xyflow) only if branching needs it | Most real processes are linear with reject/waitlist exits; a graph editor is a big UI project of its own |
| Form builder / renderer | Render from JSON Schema (react-jsonschema-form or a small custom renderer) | Same schema validated server-side with Pydantic / `jsonschema` |
| Backend | FastAPI, Pydantic, SQLAlchemy 2.x, Alembic | Named in the posting; Pydantic doubles as the gate/definition validator |
| Worker | Separate Python process polling `jobs_queue` with `SKIP LOCKED` | No Redis or Celery to deploy; one fewer service for a self-hoster |
| Documents | `docxtpl` / python-docx templates + LibreOffice headless for PDF | Same approach as your docxtemplater setup in RSP, moved server-side |
| Database | PostgreSQL | See above |
| File storage | Local volume by default; S3-compatible (MinIO, AWS S3) optional | Self-hosters often have no object store |

**What "targets Windows and Linux" means for a server app.** The buyer installs a server, and their staff use a browser. Three ways to ship it, in order of effort:
  - **Docker Compose bundle** (Postgres + API + worker + Caddy serving the built frontend). Runs on Linux natively and on Windows through Docker Desktop with WSL2. Images are built by Nix `dockerTools`, which fits your existing workflow. Make this the primary deliverable.
  - **NixOS module** (`services.ats.enable = true`), which comes almost for free from the flake and suits Linux self-hosters.
  - **Native Windows installer** (bundled Python runtime, PostgreSQL binaries, a Windows service). It's possible, but it's the most work and the most fragile part, so leave it until the end and build it on your Windows boot. Nix can't produce it.
**Nix scope, and one correction.** `nix develop` as the only prerequisite holds on Linux, WSL2 and macOS. As far as I know, Nix still has no supported native Windows mode (unverified for late 2026), so on your Windows boot you would work inside WSL2. Windows-specific artifacts need Windows tooling. The flake should expose:
```
# flake.nix outputs (sketch)
devShells.default   # python + uv/poetry deps, node, postgresql, process-compose
packages.api        # backend as a Python app
packages.web        # static frontend build
packages.image-api  # dockerTools.buildLayeredImage
packages.image-web
nixosModules.default
checks              # pytest against a throwaway Postgres, eslint, tsc
```
In the dev shell, run Postgres from the project directory (`initdb` into `./.pgdata` in a `shellHook`, managed with `process-compose`) instead of the apt-installed copy in your distrobox. Every clone then gets the exact same Postgres version.
Self-deployment work that tutorials skip, which buyers will hit:
  - First-run setup wizard (create org, admin account, SMTP settings)
  - Migrations on container start, with a pre-upgrade `pg_dump`
  - Backup/restore commands (your RSP backup tab, done at the database level)
  - Config only through environment variables and a single `.env`
  - A health endpoint and structured JSON logs
## Roadmap
Build the engine against two hard-coded seed templates first, and build the editor after that. If the editor comes first, you end up designing a UI for a data model that hasn't proven itself yet. Each phase ships something that runs, and each ends with a short retro note.
  - **Foundation.** Flake dev shell, Compose, Alembic, auth, orgs, RLS on every table, the permission registry with the route-coverage test, and the preset roles (role editor UI comes in phase 4). Exit: a test proves org A cannot read org B's rows even with a hand-written query.
  - **Engine with seeded pipelines.** Pipeline versions, jobs, candidates, applications, transitions, gates, and form submissions. The "DepEd Teacher I" and "Tech — Software Engineer" templates go in as seed JSON. Build a minimal React board: a column per stage, cards per application, and a form panel. Exit: both processes run end to end on the same code, and invalid moves are rejected by the API.
  - **Background work and failure handling.** Job queue, worker, on-enter actions, email via a deliberately flaky fake SMTP/API, retries with backoff, idempotency keys, dead-letter view, structured logs. Exit: kill the worker mid-batch and nothing is lost or sent twice.
  - **Security.** Multi-factor sign-in with authenticator app codes, separation of duties between evaluating and deciding, and just-in-time access. Passkeys wait for the packaging phase, because they need HTTPS and a domain name. Exit: a password alone never opens a privileged account.
  - **Configurability UI.** The drag-and-drop pipeline builder, form builder and sentence-style rule builder from "Building the hiring steps". Also: check panel, test run, the publish/migrate flow, and the role editor with scopes and "preview as role". Exit: a non-developer builds the "Simple 3-step" process without touching JSON.
  - **Data operations.** CSV import with dedup (`pg_trgm`), search and filters (`tsvector`), and milestone-based reports: funnel, time-in-stage, time-to-hire, source.
  - **Candidate portal.** Public job board, application form rendered from the job's schema, status page, document uploads. This is the equivalent of your `rsp-portal`.
  - **Design and frontend.** A phase only for the look and feel, once the main screens exist. Until then, screens stay plain and are built from shared components, so a redesign changes each component once.
  - **Self-deploy packaging.** Setup wizard, migrate-on-start, backup/restore, NixOS module, release images via GitHub Actions, and an upgrade guide in `RUNBOOK.md`.
  - **Agent and cloud (posting extras).** A LangGraph screening step as a stage action, with a human-approval gate and Pydantic validation of its output. Then a hosted demo on AWS (RDS, S3, ECS or EC2, CloudWatch).
Keep the habits from the earlier plan: issues and PRs even when working solo, `docs/decisions/`, phase retros, and a log of LLM errors you caught. Phase 2 gives you a strong interview story already. You turned an 11-value ENUM into a pipeline engine, and you can explain why, from having built RSP the hard-coded way.
## Sources
  - [Greenhouse — Interview plan overview](https://support.greenhouse.io/hc/en-us/articles/115002194903-Interview-plan-overview) (interview plans are made of stages and interviews)
  - [Greenhouse — Milestones](https://support.greenhouse.io/hc/en-us/articles/208319943-Milestones) (custom stages mapped to standardized milestones for cross-job comparison)
  - [MirkoLouis/Recruitment-Selection-Process](https://github.com/MirkoLouis/Recruitment-Selection-Process) — `rsp-dashboard/seeders/database.sql` (status ENUM, fixed score columns)