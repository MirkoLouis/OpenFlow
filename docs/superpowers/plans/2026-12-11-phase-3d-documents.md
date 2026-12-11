# Phase 3d: Documents Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `generate_document` jobs produce real files. A DepEd move into `appointment` renders the `appointment_paper` DOCX template for the candidate, converts it to PDF with headless LibreOffice, stores it under `FILE_STORAGE_DIR`, and the application panel lists it with a download link. Generation is exactly-once per job.

**Architecture:**
- **Templates.**
  - DOCX templates are seed files (`seeds/<slug>/documents/<key>.docx`), produced by a committed generator script so the binary is reproducible and reviewable as code.
  - Seed install writes them into the existing immutable `message_templates` table with `kind = 'document'`. A migration backfills existing DepEd versions.
  - Rendering uses `docxtpl` with a Jinja2 `SandboxedEnvironment` (`StrictUndefined`, autoescape on, so values are XML-escaped). The template bytes are cached in `OrgCache`.
- **Conversion.** `soffice --headless --convert-to pdf` runs as a subprocess with an argument array, its own temporary profile directory, its own process group and a timeout. A semaphore caps parallel conversions per worker.
- **Storage.** The PDF is written to a temporary file in the target directory, fsynced, and renamed into place. The `documents` row is inserted in the job's transaction, so the row and the job outcome commit together. An orphaned file from a crash before commit is harmless.
- **Handler.** `openflow/actions/generate_document.py`. The application/candidate/stage loading that `send_email` does is extracted into a shared `openflow/actions/context.py` that both handlers use.
- **API and UI.** `GET /api/applications/{id}/documents` and `GET /api/documents/{id}/download` under `document.view` with application scope. The panel gets a Documents section with a download link and an in-app preview.
- **Preview rule (owner's requirement, applies beyond 3d).** Every document the system generates, whatever its format (DOCX, spreadsheets, PDF), must be previewable in the client. The server always keeps a PDF rendition, and the client renders it with pdf.js (`pdfjs-dist`) onto canvases in a modal. In 3d the stored file is the PDF itself, so the rendition is the file.

**Tech Stack:**
- `docxtpl` (new runtime dependency; it brings `python-docx` and `lxml`), Jinja2 (already present);
- LibreOffice `libreoffice-still` from the flake's nixpkgs (26.8.3.1 at plan time), plus fonts, in the dev shell, the flake check and the server image;
- pytest with the real `soffice` binary, and a stub binary for timeout and crash cases;
- `pdfjs-dist` (new web dependency, lazy-loaded) for the preview, and Vitest with pdf.js mocked (jsdom has no canvas).

**Spec:** `docs/superpowers/specs/2026-12-05-phase-3-background-work-design.md`. Relevant sections: "Documents (slice 3d)", "Cache (with 3b)" (DOCX bytes), "Run and deploy" (LibreOffice in the image, `files` volume), "Calls settled after the builder check" (backfill, `actor_id = NULL`), and "Verification → 3d". Builds on 3b (ADR 0010) and 3c (ADR 0011, plan `2026-12-08-phase-3c-email.md`).

## Decisions made in this plan (left to the builder by the spec)

- **Preview contract (owner's decision, 2026-12-11):**
  - Preview means a PDF rendition rendered by pdf.js. Iframes and the browser's own viewer were rejected: they behave differently across browsers, and mobile often only downloads. Per-format JS renderers (docx-preview, SheetJS) were rejected for uneven fidelity and one library per format.
  - `documents.media_type text NOT NULL CHECK (media_type IN ('application/pdf'))`. A later slice that stores another format must add a NOT NULL PDF rendition column in the same migration; the ADR states this rule.
  - `DocumentOut` carries `media_type`, `download_url` and `preview_url`; for a PDF, both URLs point at the download endpoint.
  - 3d keeps the PDF only, with no source DOCX (owner's decision).
- **Document template representation:** `message_templates.content` for `kind = 'document'` is `{"docx_base64": str}`. No schema change to `message_templates`; the 3c repository is reused unchanged. A bytea column was rejected: it would need a nullable column plus a kind/column CHECK for one ~15 KB value per version.
- **The DOCX seed is generated, not hand-made:** `server/scripts/build_document_templates.py` builds `appointment_paper.docx` with `python-docx` (a docxtpl dependency). The binary and the script are both committed; the script is the reviewable source.
- **Template variables, exactly:** the 3c set (`candidate.full_name`, `job.title`, `job.department`, `org.name`, `stage.name`, `application.id`) plus `issued_on` (an ISO date string, `YYYY-MM-DD`, the job's run date in UTC). The seed loader rejects any other top-level name.
- **Shared action context:** `EmailContext` becomes `TemplateContext` in `openflow/actions/context.py`, and the application lookup and stage-name lookup move there. `openflow/email/templates.py` imports it. No behaviour change for email.
- **`documents` is append-only** for `openflow_app` (`SELECT, INSERT`), in `APPEND_ONLY_TABLES`. `document.delete` stays unimplemented (phase 4+).
- **Storage layout:** `<FILE_STORAGE_DIR>/<org_id>/<application_id>/<document_id>.pdf`. `storage_path` in the row is the relative part only. The document id is generated in Python (`uuid.uuid7()`, Python 3.14) so the path is known before the insert.
- **Conversion concurrency:** at most `LIBREOFFICE_MAX_CONCURRENT` (default 2) conversions per worker process, via an `asyncio.Semaphore`.
- **Settings:** `FILE_STORAGE_DIR` is required for both the API (`Settings.file_storage_dir`) and the worker (`DocumentSettings`). Fail fast, like `ALLOWED_ORIGINS`; dev and demo set it in `nix/dev-env.nix`.
- **Download:** `Content-Disposition: attachment; filename="<template_key>-<application_id>.pdf"`, `Content-Type: application/pdf`, `X-Content-Type-Options: nosniff`. Downloads are reads and write no audit row.
- **Audit:** a generated document records `document.generated` with `actor_id = NULL`, entity `application`, `data = {"job_id", "document_id", "template", "sha256"}`.
- **UI refresh:** the documents query refetches on window focus, after a move, and every 10 seconds while the panel is open (generation is asynchronous; no websocket this phase).

## Global Constraints

- All CLAUDE.md rules: forced RLS, composite same-org FKs, `uuidv7`, `timestamptz`, `CHECK` instead of ENUM, `DbSession`, `require(...)` on every route, audit on service writes, parameterized SQL, comments on every function/loop/conditional, 4-space indent, taxonomy errors only. The error guard tests walk `openflow/documents/` too; add it to the walked set.
- Error codes (add the area `document` to `AREAS`):

  | Code | Kind | HTTP | Retryable | Raised when |
  |---|---|---|---|---|
  | `document.template_missing` | internal | 500 | no | no `document` row for (version, key) |
  | `document.template_error` | internal | 500 | no | Jinja syntax error, undefined variable, sandbox violation, unreadable DOCX |
  | `document.file_missing` | internal | 500 | no | download: row exists, file absent, or `storage_path` escapes the base dir |
  | `dependency.libreoffice_failed` | dependency | 503 | yes | timeout, non-zero exit, crash, no PDF produced, binary not found |
  | `dependency.file_storage_failed` | dependency | 503 | yes | `OSError` writing or renaming the PDF |

  Error details never contain candidate data or LibreOffice's stdout; stderr is logged truncated to 2,000 characters, never put in job rows.
- Environment variables (`DocumentSettings`, worker; read from env):
  - `FILE_STORAGE_DIR`: required, absolute after resolve; created if missing.
  - `SOFFICE_PATH`: default `soffice`.
  - `LIBREOFFICE_TIMEOUT_SECONDS`: default `60`, > 0.
  - `LIBREOFFICE_MAX_CONCURRENT`: default `2`, ≥ 1.

  A missing or invalid setting is `config.missing_setting` (exit 1).
- Subprocess: `asyncio.create_subprocess_exec(soffice, f"-env:UserInstallation=file://{profile_dir}", "--headless", "--norestore", "--convert-to", "pdf", "--outdir", out_dir, docx_path, start_new_session=True)`. On timeout, `os.killpg(pid, SIGKILL)` and reap. Never a shell string.
- Paths: every read and write goes through `storage.resolve_inside(base, relative) -> Path`, which resolves and asserts `is_relative_to(base.resolve())`.
- Dev `FILE_STORAGE_DIR` is `$PWD/.files` (git-ignored); demo is `$PWD/.demo-data/files`; Compose is `/var/lib/openflow/files` on a `files` volume mounted in both `server` and `worker`.

## Review Focus

1. **A candidate name with XML specials or template syntax**, such as `Ana <b>&amp; {{ 7*7 }}`. The DOCX must stay valid XML, the value renders literally, and the PDF is produced. Test `test_render_escapes_xml_and_treats_values_as_data` (Task 4).
2. **The worker dies after the PDF is renamed into place, before commit.** The retry produces exactly one `documents` row whose file exists; the orphan stays on disk unreferenced. Test `test_failure_after_file_write_retries_to_one_document` (Task 5).
3. **LibreOffice hangs.** The whole process group is killed at the timeout, no `soffice` child survives, the job retries with backoff, and then it dead-letters with `dependency.libreoffice_failed`. Tests `test_timeout_kills_process_group` (Task 4) and `test_libreoffice_timeout_retries_then_dead_letters` (Task 5).
4. **A user downloads a document of an application outside their scope**, or of another org. Out-of-scope gives `authz.out_of_scope` (403), another org gives `resource.not_found` (404), and neither streams bytes. Test `test_download_respects_scope_and_org` (Task 6).
5. **The preview fetch fails**: the session expired (401), the file is missing (500 `document.file_missing`), or the network dropped. The dialog shows the `ApiError` message, not a blank canvas or an endless spinner, and it still closes. Test `shows the error when the preview cannot load` (Task 7).

A `storage_path` that escapes the base dir is blocked by a table CHECK; the service-level confinement is still tested (`test_download_refuses_path_outside_base`, Task 6).

---

### Task 1: Seed DOCX template, generator and loader validation

**Files:**
- Create: `server/scripts/build_document_templates.py`, which writes `server/openflow/seeds/deped_teacher_1/documents/appointment_paper.docx`.
- Create: the generated `appointment_paper.docx` (committed).
- Modify: `server/openflow/engine/seeds.py`. Add `SeedDocument` and `SeedPipeline.documents`, plus `_load_documents`. The loader reports a seed problem when:
  - a `generate_document` action's template file is missing;
  - docxtpl's `get_undeclared_template_variables(jinja_env=SandboxedEnvironment())` raises (syntax error);
  - it returns a name outside `DOCUMENT_VARIABLES = {"candidate", "job", "org", "stage", "application", "issued_on"}`.
- Modify: `server/pyproject.toml`, `uv.lock` (`uv add docxtpl`).
- Test: `server/tests/engine/test_seeds.py`

**Interfaces:**
- Produces:
  - `SeedDocument` (frozen dataclass): `key: str`, `docx: bytes`;
  - `SeedPipeline.documents: dict[str, SeedDocument]`;
  - `DOCUMENT_VARIABLES: frozenset[str]` in `openflow/engine/seeds.py`, which Task 4 imports.

**Template wording** (the builder owns the details; keep the variables exact):
- An "Appointment" heading with `{{ org.name }}`.
- "Date: `{{ issued_on }}`" and "Reference: `{{ application.id }}`".
- A body that says `{{ candidate.full_name }}` is appointed to the position of `{{ job.title }}`{% if job.department %}, `{{ job.department }}`{% endif %}, effective on acceptance.
- A signature line. Plain paragraphs only: no images and no tables. The script writes each Jinja tag inside a single run so Word's run-splitting can't break the tags.

- [ ] **Step 1: Write failing tests:**
  - `test_deped_seed_has_appointment_paper_document`: `documents["appointment_paper"].docx` starts with `b"PK"`;
  - `test_missing_document_template_is_a_seed_problem`: tmp seeds copy with the docx removed; the `SeedError` lists `deped_teacher_1: generate_document template 'appointment_paper' is missing`;
  - `test_document_template_syntax_error_is_a_seed_problem`: generate a docx containing `{{ candidate.full_name ` (unclosed);
  - `test_document_template_unknown_variable_is_a_seed_problem`: a docx containing `{{ candidate_email }}`.
- [ ] **Step 2:** Run `nix develop -c bash -c 'cd server && uv run pytest tests/engine/test_seeds.py -q'`. Expected: FAIL.
- [ ] **Step 3:** Run `uv add docxtpl`, write the generator, run it, and implement the loader.
- [ ] **Step 4:** Run the full suite, `ruff check`, `ruff format --check` and `pyright`. Expected: pass. If docxtpl ships without type information, wrap it in one module (`openflow/documents/docx.py` in Task 4, or a local `_docxtpl` import in seeds) with typed signatures; no blanket `# type: ignore`.
- [ ] **Step 5:** Run `nix build .#server` (uv2nix must build `lxml`). Expected: success. If it fails, add the build-system override in `nix/packaging.nix` and record it in the commit body.
- [ ] **Step 6: Commit** `feat(engine): ship the appointment paper docx with seeds and validate it`.

### Task 2: Shared action context (refactor)

**Files:**
- Create: `server/openflow/actions/context.py`
- Modify: `server/openflow/actions/send_email.py`, `server/openflow/email/templates.py`, and the 3c tests that import `EmailContext`.
- Test: `server/tests/actions/test_context.py`

**Interfaces:**
- Produces:
  - `TemplateContext` (frozen): `candidate_full_name`, `candidate_email: str | None`, `job_title`, `job_department: str | None`, `org_name`, `stage_name`, `application_id: UUID`, `pipeline_version_id: UUID`;
    - `as_template_variables() -> dict[str, dict[str, object]]`, the same mapping 3c renders, with no email address in it.
  - `async load_template_context(session, ctx: JobContext) -> TemplateContext`. It raises `resource.not_found` for a missing application or source transition, exactly as `send_email` does today.
- `send_email.run` keeps its order: load the context, then `email.no_recipient`, then render and send.

- [ ] **Step 1: Write failing tests:** `test_context_variables_exclude_email`, and `test_context_stage_name_from_source_transition`, which uses a DepEd move into `initial_eval` and expects the `initial_eval` stage name read from the loaded seed definition (not a hard-coded string).
- [ ] **Step 2:** Run `uv run pytest tests/actions -q`. Expected: the new tests FAIL and the old ones pass.
- [ ] **Step 3:** Implement and move the code; delete the moved helpers from `send_email.py` (no duplicates left).
- [ ] **Step 4:** Run the full suite, ruff and pyright. Expected: pass, including every 3c email test unchanged in assertions.
- [ ] **Step 5: Commit** `refactor(actions): share the template context between action handlers`.

### Task 3: `documents` table, repository, catalog codes and backfill

**Files:**
- Create:
  - `server/alembic/versions/0005_documents.py`;
  - `server/openflow/models/document.py` (`Document`);
  - `server/openflow/repositories/documents.py`.
- Modify:
  - `server/openflow/services/pipelines.py`: `install_seed_pipelines` inserts one `message_templates` row per seed document (`kind='document'`, `content={"docx_base64": ...}`);
  - `server/openflow/core/error_catalog.py`: the `document` area and every code in Global Constraints;
  - `server/tests/test_rls.py`: `documents` in `ORG_SCOPED_TABLES`, `INSERT_FOR_OTHER_ORG` and `APPEND_ONLY_TABLES`.
- Test: `server/tests/test_documents_schema.py`

**Migration content:**
- `documents`:
  - columns: `id uuid PK DEFAULT uuidv7()`, `org_id`, `application_id uuid NOT NULL`, `template_key text NOT NULL`, `storage_path text NOT NULL`, `media_type text NOT NULL CHECK (media_type IN ('application/pdf'))`, `size bigint NOT NULL CHECK (size > 0)`, `sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$')`, `created_by_job_id uuid NOT NULL UNIQUE`, `created_at timestamptz NOT NULL DEFAULT now()`;
  - `FOREIGN KEY (org_id, application_id) REFERENCES applications (org_id, id)`;
  - `FOREIGN KEY (org_id, created_by_job_id) REFERENCES background_jobs (org_id, id)` (confirm `background_jobs` has `UNIQUE (org_id, id)`; 0003 added it for attempts);
  - `UNIQUE (org_id, id)`, `CHECK (storage_path NOT LIKE '%..%' AND storage_path NOT LIKE '/%')`;
  - indexes on `(org_id, application_id)` and `(org_id, created_by_job_id)`;
  - FORCE RLS and `org_isolation`; `openflow_app` gets `SELECT, INSERT` only.
- **Backfill:** a frozen base64 constant of the generated `appointment_paper.docx` lives in the migration (`APPOINTMENT_PAPER_DOCX_BASE64`), the same pattern as 0004. For every `pipeline_versions` row whose definition contains a `generate_document` action with template `appointment_paper`, insert the document row `ON CONFLICT DO NOTHING`. It reuses 0004's `NO FORCE`/`FORCE` wrapper (copy the helper; migrations never import each other or app code).
- Downgrade drops `documents` and deletes `message_templates` rows with `kind = 'document'`, with the immutability trigger disabled for that statement, as 0004's downgrade does.

**Interfaces:**
- Produces:
  - `repositories.documents.insert_document(session, *, id, org_id, application_id, template_key, storage_path, media_type, size, sha256, created_by_job_id) -> None`;
  - `list_for_application(session, application_id) -> list[Document]`, newest first;
  - `get_document(session, document_id) -> Document | None`.
  - Catalog constants `DOCUMENT_TEMPLATE_MISSING`, `DOCUMENT_TEMPLATE_ERROR`, `DOCUMENT_FILE_MISSING`, `DEPENDENCY_LIBREOFFICE_FAILED`, `DEPENDENCY_FILE_STORAGE_FAILED`.

- [ ] **Step 1: Write failing tests:**
  - `test_seed_install_writes_document_template`: a row with `kind='document'` whose decoded bytes equal the seed file;
  - `test_documents_are_append_only` (UPDATE and DELETE raise permission errors as `openflow_app`);
  - `test_cross_org_application_fk_rejected` and `test_cross_org_job_fk_rejected`;
  - `test_one_document_per_job` (second insert with the same `created_by_job_id` raises `IntegrityError`);
  - `test_storage_path_check_rejects_traversal`;
  - `test_backfilled_version_document_template` (run `BACKFILL_DOCUMENT_TEMPLATES_SQL` twice after deleting org A's document rows; exactly one row, bytes equal to the frozen constant);
  - `test_rls` entries.
- [ ] **Step 2:** Run the new tests plus `tests/test_rls.py`. Expected: FAIL.
- [ ] **Step 3:** Implement. If you edit the migration after running it, downgrade `openflow_test` only and re-upgrade.
- [ ] **Step 4:** Run the full suite, ruff, pyright, and a `downgrade 0004` → `upgrade head` round trip on `openflow_test`. Expected: pass.
- [ ] **Step 5: Commit** `feat(db): add documents and backfill the appointment paper template`.

### Task 4: Render, convert and store

**Files:**
- Create:
  - `server/openflow/documents/__init__.py`;
  - `config.py` (`DocumentSettings`);
  - `render.py` (`load_template_bytes`, `render_docx`);
  - `convert.py` (`Converter`);
  - `storage.py` (`resolve_inside`, `write_atomic`).
- Modify: `nix/dev-env.nix` (add `pkgs.libreoffice-still` and a font package such as `pkgs.dejavu_fonts` to `packages`) and `nix/packaging.nix:154` (the same two in the pytest check inputs).
- Modify: `server/tests/test_error_guards.py`, adding `documents/` to the walked set.
- Test: `server/tests/documents/__init__.py`, `test_render.py`, `test_convert.py`, `test_storage.py`; `server/tests/documents/stub_soffice.py`, a fixture that writes executable stub scripts to `tmp_path`: `hang` (sleeps 600 s and spawns a sleeping child), `crash` (exits 1), and `no_output` (exits 0 and writes nothing).

**Interfaces:**
- Consumes: `TemplateContext` (Task 2), `DOCUMENT_VARIABLES` (Task 1), the catalog codes (Task 3).
- Produces:
  - `DocumentSettings` (pydantic-settings): `file_storage_dir: Path`, `soffice_path: str = "soffice"`, `libreoffice_timeout_seconds: float = 60` (> 0), `libreoffice_max_concurrent: int = 2` (≥ 1); `load_document_settings() -> DocumentSettings` raises `config.missing_setting`.
  - `TEMPLATE_BYTES_CACHE: OrgCache[bytes]` (maxsize 64, `ttl=None`), with `async load_template_bytes(session, org_id, pipeline_version_id, key) -> bytes`, which raises `document.template_missing`.
  - `render_docx(template: bytes, context: TemplateContext, issued_on: date) -> bytes`. It uses `DocxTemplate(BytesIO(template)).render(variables, jinja_env=SandboxedEnvironment(undefined=StrictUndefined), autoescape=True)`. Any `jinja2.TemplateError`, or an invalid zip/XML, becomes `document.template_error` with `details={"line": ...}` only (never Jinja's message), raised `from None`.
  - `Converter(settings)` with `async to_pdf(docx: bytes) -> bytes`:
    - it runs inside `semaphore`, in a `tempfile.TemporaryDirectory` holding `profile/`, `in.docx` and `out/`;
    - it calls `render_docx` via `asyncio.to_thread` in the handler, not here;
    - failures map to `dependency.libreoffice_failed` with `details={"reason": "timeout"|"exit_code"|"no_output"|"not_found", "exit_code": int | None}`.
  - `resolve_inside(base: Path, relative: str) -> Path` raises `document.file_missing` when the resolved path leaves `base`.
  - `write_atomic(base: Path, relative: str, data: bytes) -> None`: mkdir the parents, write `.<name>.tmp`, fsync, `os.replace`, fsync the directory. `OSError` → `dependency.file_storage_failed`.

- [ ] **Step 1: Write failing tests:**
  - `test_render_fills_all_variables`: extract `word/document.xml` from the output and assert each value is present;
  - `test_render_escapes_xml_and_treats_values_as_data` (Review Focus 1): name `Ana <b>&amp; {{ 7*7 }}`; the output parses as a zip with valid XML, and the text contains the literal name;
  - `test_render_undefined_variable_is_template_error`;
  - `test_render_corrupt_docx_is_template_error` (input `b"not a zip"`);
  - `test_template_bytes_cached_per_org` (spy on the repository; the second load makes no read);
  - `test_converts_seed_template_to_pdf` (real `soffice`: output starts with `b"%PDF-"`);
  - `test_concurrent_conversions_use_separate_profiles` (two `to_pdf` in `asyncio.gather` both succeed);
  - `test_timeout_kills_process_group` (Review Focus 3): `hang` stub with timeout 1 s raises `libreoffice_failed`/`timeout`, and afterwards the stub's child pid (it writes it to a file) is gone;
  - `test_crash_and_no_output_are_retryable_dependency_errors`;
  - `test_missing_binary_is_libreoffice_failed` (`SOFFICE_PATH=/nonexistent/soffice`);
  - `test_resolve_inside_rejects_traversal_and_absolute`;
  - `test_write_atomic_leaves_no_temp_file`;
  - `test_write_failure_is_file_storage_failed` (a read-only directory);
  - `test_settings_missing_storage_dir_is_config_error`.
- [ ] **Step 2:** Run `uv run pytest tests/documents -q`. Expected: FAIL. Real-`soffice` tests must fail, not skip, when `soffice` is missing from PATH.
- [ ] **Step 3:** Implement. Check `soffice --version` inside `nix develop` and record it in the commit body.
- [ ] **Step 4:** Run the full suite, ruff and pyright. Expected: pass. Run `tests/documents` 3 times; no flakes.
- [ ] **Step 5: Commit** `feat(documents): render docx templates, convert to pdf and store atomically`.

### Task 5: `generate_document` handler and worker wiring

**Files:**
- Create: `server/openflow/actions/generate_document.py`
- Modify:
  - `server/openflow/worker/handlers.py`: `build_handlers(email: EmailBackend | None, documents: Converter | None = None, storage_dir: Path | None = None)`; `generate_document` is registered only when both are given;
  - `server/openflow/cli.py`: the worker loads `DocumentSettings` next to `EmailSettings`; a config error exits 1 with `Error [config.missing_setting]`.
- Test: `server/tests/actions/test_generate_document.py`

**Interfaces:**
- Consumes: `load_template_context` (Task 2), `load_template_bytes`, `render_docx`, `Converter`, `write_atomic` (Task 4), `insert_document` (Task 3).
- Produces: `generate_document.run(session, ctx, *, converter: Converter, storage_dir: Path) -> None`, bound with `functools.partial`.
- Order inside `run`:
  1. load the context;
  2. load the template bytes for `payload["action"]["template"]`;
  3. `render_docx` in `asyncio.to_thread`, with `issued_on` = today in UTC;
  4. `converter.to_pdf`;
  5. `document_id = uuid7()`, `relative = f"{org_id}/{application_id}/{document_id}.pdf"`, then `write_atomic`;
  6. `insert_document` with `media_type="application/pdf"` and the PDF's size and sha256;
  7. `audit.record(action="document.generated", actor_id=None, ...)`.

- [ ] **Step 1: Write failing tests:**
  - `test_deped_move_to_appointment_produces_one_pdf` (spec 3d):
    1. move a DepEd application along to `appointment` via the API (use the existing test helpers that walk gates, or seed the transition directly the way 3c tests do);
    2. `Worker.drain()` with `build_handlers(None, Converter(settings), tmp_storage)`;
    3. assert exactly one `documents` row for the application, the job `succeeded`, and the file at `storage_path` starts with `%PDF-` with matching size and sha256;
    4. assert a `document.generated` audit row with `actor_id` NULL.
  - `test_libreoffice_timeout_retries_then_dead_letters` (spec 3d, Review Focus 3): the `hang` stub with timeout 1 s and `max_attempts=3`; force `run_at` due between drains. Assert 3 `failed` attempts with `dependency.libreoffice_failed`, the job `dead`, and no `documents` row.
  - `test_failure_after_file_write_retries_to_one_document` (Review Focus 2): monkeypatch `insert_document` to raise a retryable `AppError` once. After two drains, assert one row, its file exists, and exactly one extra unreferenced `.pdf` sits in the application directory.
  - `test_missing_template_dead_letters_template_missing` (delete the version's document row as owner with the trigger disabled).
  - `test_unhandled_until_wired`: `build_handlers(None)` leaves `generate_document` queued.
  - `test_worker_cli_requires_file_storage_dir`: subprocess without `FILE_STORAGE_DIR` exits 1 with `config.missing_setting`.
- [ ] **Step 2:** Run `uv run pytest tests/actions -q`. Expected: FAIL.
- [ ] **Step 3:** Implement. Update `server/tests/worker/process_helpers.py` to pass `FILE_STORAGE_DIR`/`SOFFICE_PATH` through `extra`, so the 3b and 3c kill-tests keep starting.
- [ ] **Step 4:** Run the full suite, ruff and pyright. Run `tests/worker` and `tests/actions` 3 times. Expected: pass.
- [ ] **Step 5: Commit** `feat(worker): generate appointment pdfs for generate_document jobs`.

### Task 6: Document API

**Files:**
- Create:
  - `server/openflow/api/routers/documents.py`;
  - `server/openflow/schemas/documents.py` (`DocumentOut`);
  - `server/openflow/services/documents.py`.
- Modify:
  - `server/openflow/api/routers/applications.py`, adding `GET /{application_id}/documents`;
  - `server/openflow/api/__init__.py` (router registration);
  - `server/openflow/core/config.py`, adding `file_storage_dir: Path` (required);
  - `server/tests/conftest.py`: set `FILE_STORAGE_DIR` to a per-session tmp dir;
  - `server/tests/test_route_coverage.py`, if the known-`/api`-routes assertion lists routes explicitly.
- Test: `server/tests/test_documents_api.py`

**Interfaces:**
- Produces:
  - `DocumentOut`: `id`, `application_id`, `template_key`, `media_type`, `size`, `created_at`, `download_url` (`/api/documents/{id}/download`), `preview_url` (the same URL while `media_type` is PDF). It never exposes `storage_path` or `sha256`.
  - `services.documents.list_documents(session, principal, application_id) -> list[DocumentOut]`, which calls `assert_application_in_scope(..., "document.view")`.
  - `services.documents.open_document(session, principal, document_id, base: Path) -> tuple[Document, Path]`, which loads the row (`resource.not_found`), checks the application scope, then calls `resolve_inside` and `is_file()` (else `document.file_missing`).
  - Routes, both `require("document.view")` with `DbSession`: `GET /api/applications/{id}/documents` returns `list[DocumentOut]`; `GET /api/documents/{id}/download` returns `FileResponse(path, media_type="application/pdf", filename=...)` with `X-Content-Type-Options: nosniff`.

- [ ] **Step 1: Write failing tests:**
  - `test_list_documents_newest_first`;
  - `test_download_streams_pdf_with_attachment_headers`;
  - `test_download_respects_scope_and_org` (Review Focus 4): a hiring manager not assigned to the job gets 403 `authz.out_of_scope`; org B's owner gets 404; an evaluator without `document.view` gets 403 from `require`;
  - `test_download_refuses_path_outside_base`: the table's CHECK already blocks such rows, so this tests the second layer. Monkeypatch `repositories.documents.get_document` to return a row with `storage_path="../../etc/passwd"`, and put a sentinel file at that resolved location under `tmp_path`. Expect 500 `document.file_missing`, and the response body must not contain the sentinel;
  - `test_download_missing_file_is_file_missing`.
- [ ] **Step 2:** Run `uv run pytest tests/test_documents_api.py tests/test_route_coverage.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the full suite, ruff and pyright. Expected: pass.
- [ ] **Step 5: Commit** `feat(api): list and download application documents`.

### Task 7: Documents list and pdf.js preview in the application panel

**Files:**
- Create:
  - `web/src/components/Dialog.tsx`: the app's first modal, as a shared component (cross-cutting). It uses the native `<dialog>` with `showModal()`, closes on Escape and on the close button, labels itself with `aria-labelledby`, and restores focus to the opener;
  - `web/src/features/documents/queries.ts`: `DocumentItem` (mirrors `DocumentOut`), and `useApplicationDocuments(applicationId, enabled)` with query key `["application", id, "documents"]`, `refetchOnWindowFocus: true` and `refetchInterval: 10_000`;
  - `web/src/features/documents/DocumentList.tsx`: the panel section;
  - `web/src/features/documents/PdfPreview.tsx`: the pdf.js renderer, lazy-loaded with `React.lazy` so pdf.js stays out of the main bundle.
- Modify:
  - `web/src/lib/apiClient.ts`: add `getBytes(path: string): Promise<Uint8Array>`, built on the same `request` path (cookies, `ApiError` on non-2xx, `network` on fetch failure). No second fetch call site;
  - `web/src/features/application/ApplicationPanel.tsx`: a "Documents" section after History, only when `me.permissions["document.view"]`. The move mutation in `features/application/queries.ts` invalidates the documents query;
  - `web/src/features/application/fixtures.ts`, and `web/src/lib/errorCodes.ts` if it maps codes to messages;
  - `web/package.json` (`npm install pdfjs-dist`; use the latest major and record the version in the commit).
- Test: `web/src/components/Dialog.test.tsx`, `web/src/features/documents/DocumentList.test.tsx`, `web/src/features/documents/PdfPreview.test.tsx`, `web/src/lib/apiClient.test.ts`

**Interfaces:**
- Consumes: `DocumentOut` (Task 6).
- Produces:
  - `<Dialog open onClose title>{children}</Dialog>`;
  - `<PdfPreview url: string />`:
    1. `apiClient.getBytes(url)`;
    2. `getDocument({ data, isEvalSupported: false })`;
    3. one `<canvas>` per page, scaled to the container width × `devicePixelRatio`;
    4. destroy the loading task and document on unmount.
  - The worker comes from `import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url"` assigned to `GlobalWorkerOptions.workerSrc`. Check the installed version's file name and its `RenderParameters` (`canvas` vs `canvasContext`) in `node_modules/pdfjs-dist/types` before writing the render call.
  - States: loading ("Loading preview…"), error (the `ApiError` message, through the existing `QueryStatus`/error presentation if it fits), and pages.

**UI:**
- Each item shows a label (the title-cased key, e.g. "Appointment paper"), the created date, the size in KB, a "Preview" button that opens the `Dialog` with `PdfPreview` for `preview_url`, and a plain `<a href={download_url} download>Download</a>`.
- The empty state reads "No documents yet."

- [ ] **Step 1: Write failing tests** (pdf.js mocked with `vi.mock("pdfjs-dist", ...)`; jsdom has no canvas, so stub `HTMLCanvasElement.prototype.getContext`):
  - `getBytes returns the body and throws ApiError on 401` (apiClient);
  - `dialog closes on Escape and restores focus`;
  - `renders documents with preview and download` (the `href` is `/api/documents/<id>/download`);
  - `hides the documents section without document.view`;
  - `shows the empty state`;
  - `preview renders one canvas per page with eval disabled`: `getDocument` is called with `isEvalSupported: false` and `data` from `getBytes`; a mocked 3-page document gives 3 canvases;
  - `shows the error when the preview cannot load` (Review Focus 5): `getBytes` rejects with `ApiError(401, ...)`; the dialog shows its message, and the close button still closes;
  - `destroys the pdf document on unmount`.
- [ ] **Step 2:** Run `nix develop -c bash -c 'cd web && npm test -- --run'`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `npm test -- --run`, `npm run lint` (if defined) and `npm run build`. Expected: pass, and the build output shows pdf.js and its worker in separate chunks, not the entry chunk.
- [ ] **Step 5: Commit** `feat(web): list generated documents and preview them with pdf.js`.

### Task 8: Run, image, deploy and docs

**Files:**
- Modify:
  - `nix/dev-env.nix` `appEnv`: `FILE_STORAGE_DIR` for dev; `demoEnv` overrides it for demo. Put `SOFFICE_PATH` nowhere (the default `soffice` is on PATH in both apps).
  - `nix/apps.nix`: LibreOffice and the fonts on PATH for both apps; create the storage dir at start.
  - `.gitignore`: add `.files/`.
  - `nix/packaging.nix` `serverImage`:
    - add `pkgs.libreoffice-still`, the font package and `pkgs.fontconfig` to `contents`;
    - set `FONTCONFIG_FILE` if `soffice --convert-to pdf` warns about fonts inside the image;
    - in `fakeRootCommands`, run `mkdir -p var/lib/openflow/files && chown 1000:1000 var/lib/openflow/files`, so a fresh named volume inherits the ownership.
  - `deploy/compose.yaml`: a `files` volume mounted at `/var/lib/openflow/files` in `server` and `worker`; both get `FILE_STORAGE_DIR: /var/lib/openflow/files` as a literal (it is a container path, not a secret).
  - `README.md`: where the PDFs live, the Documents section, and the image size note.
- Create: `docs/decisions/0012-document-generation.md`. It covers:
  - docxtpl plus LibreOffice versus alternatives (WeasyPrint/HTML-to-PDF rejected: the spec fixes DOCX so HR can edit templates in Word later);
  - the sandboxed, autoescaped environment;
  - per-conversion profiles, the process-group kill and the semaphore;
  - atomic write and exactly-once through `created_by_job_id` and the shared commit;
  - why an orphan is harmless, and that no sweeper exists yet;
  - the image size growth (record the measured before and after with `nix path-info -Sh`);
  - the base64 template representation;
  - the preview rule: every generated document keeps a PDF rendition, rendered client-side with pdf.js (eval disabled, canvas only); the alternatives rejected and why.

  End it with the `## AI Assistance` boxes.
- Modify: `AI_DISCLOSURE.md`, adding this session's row.

- [ ] **Step 1:** Validate both process-compose files with `process-compose up -f <file> --dry-run`, and `deploy/compose.yaml` with podman-compose `config` via `distrobox-host-exec`. Report success only; never print `deploy/.env`.
- [ ] **Step 2:** Build the image (`nix build .#serverImage`, or the attribute name in `flake.nix`). Load it on the host with podman and run `podman run --rm --entrypoint soffice openflow:<v> --headless --version`, then a real conversion of the seed docx inside the container. Expected: a `%PDF-` file. Record the image size before and after.
- [ ] **Step 3:** Run `nix flake check`. Expected: pass.
- [ ] **Step 4: Commit** `chore: ship libreoffice and file storage in dev, demo and deploy; add adr 0012`.
- [ ] **Step 5 (user):** In `nix run .#demo`, move a DepEd applicant to `appointment`, then preview and download the PDF from the panel (desktop and a mobile-width window). Check Operations for the `generate_document` job. A screenshot of the preview dialog goes in `docs/screenshots/phase-3d-preview.png` for the PR.

---

## Final verification

- `cd server && uv run pytest -q` (including `tests/documents`, `tests/actions` and both kill-tests), `uv run ruff check`, `uv run ruff format --check`, `uv run pyright`.
- `cd web && npm test -- --run && npm run build`.
- `nix flake check`.
- Run the `spec-reviewer` subagent on the branch diff against this plan and the spec's 3d sections.
