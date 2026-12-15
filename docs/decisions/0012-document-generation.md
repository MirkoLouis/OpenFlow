# 0012. Document generation: docxtpl + LibreOffice, files on a volume

Date: 2026-12-11
Status: Accepted

## Context

The `generate_document` action (ADR 0010) produces an appointment document
for an application. HR must be able to edit the template in Word later, the
result must be a PDF candidates and staff can preview, the work must be
exactly-once in effect, and candidate data must never run as template code.

## Decision

- **Pipeline.** The template is a DOCX stored as a `document` kind template row of the
  pipeline version (the same templates table as e-mail). The
  worker renders it with docxtpl, converts it to PDF with headless
  LibreOffice (`soffice --convert-to pdf`) and writes the PDF to file
  storage. The `documents` row records the relative path.
- **docxtpl + LibreOffice over HTML-to-PDF (WeasyPrint).** The spec fixes
  DOCX as the template format so HR can edit templates in Word later.
  HTML-to-PDF would need a second template format and a conversion from
  Word. LibreOffice is the only widely available headless DOCX renderer.
- **Template representation.** The row's `content` holds the DOCX as base64
  (`docx_base64`) in JSON, like the other versioned templates. This keeps
  one storage shape and one transaction for forms, e-mail and documents,
  at the price of about a third more bytes; templates are small.
  Rejected: a `bytea` column on `message_templates` (a nullable column plus
  a kind/column `CHECK` for one ~15 KB value per version) and per-format JS
  renderers such as docx-preview or SheetJS (uneven fidelity, one library
  per format).
- **Sandboxed rendering.** docxtpl runs on a Jinja2 `SandboxedEnvironment`
  with `StrictUndefined` and autoescape on. Only these top-level names
  exist: `candidate.full_name`, `job.title`, `job.department`, `org.name`,
  `stage.name`, `application.id`, `issued_on`. The seed loader rejects any
  other name. A syntax error, undefined variable or sandbox violation is
  `document.template_error`.
- **Conversion isolation.** Each conversion gets its own
  `-env:UserInstallation` profile directory, so concurrent runs never share
  LibreOffice's lock files. The subprocess starts in its own session
  (`start_new_session=True`); on timeout the whole process group gets
  `SIGKILL` and is reaped, because `soffice` forks `soffice.bin`. An
  `asyncio.Semaphore` caps concurrency at `LIBREOFFICE_MAX_CONCURRENT`
  (default 2): one conversion takes seconds and a few hundred MiB. Failures
  are `dependency.libreoffice_failed` (retryable); stderr is logged
  truncated, never stored in job rows. The group is killed in a `finally`,
  so a non-zero exit or a lingering `soffice.bin` is reaped too. The
  worker's job lease (120 s) is renewed by a background task every
  lease/3 (40 s) while the job is in flight, so a conversion up to the
  60 s timeout is safe against the lease.
- **Atomic write.** The PDF is written to a temporary file in the target
  directory, flushed, renamed into place and the directory entry flushed. A
  reader never sees a partial file. Every path goes through
  `resolve_inside`, which asserts the resolved path stays under the base
  directory.
- **Exactly-once in effect.** The `documents` row is inserted in the job's
  savepoint with `created_by_job_id`, so the row, the audit record and the
  job outcome commit together. A retry after a crash finds either the whole
  result or none of it.
- **Orphans.** A crash between the rename and the commit leaves a PDF with
  no row. It is harmless: nothing references it, the retry writes a new
  file under a new document id, and the path layout
  `<org_id>/<application_id>/<document_id>.pdf` cannot collide. No sweeper
  exists yet; disk use grows only by crash-window leftovers. A sweeper is a
  follow-up.
- **Download.** `documents` is append-only for `openflow_app`
  (`SELECT, INSERT`). The download name is
  `<template_key>-<application_id>.pdf`; a missing file or an escaping
  `storage_path` is `document.file_missing`.
- **Preview rule.** Every generated document keeps a PDF rendition, and the
  client previews it with pdf.js, rendered to canvas only. pdfjs-dist
  6.5.438 has no `isEvalSupported` option and no eval code path (checked by
  grep of the built files), so the client calls `getDocument({ data })`
  with no flag. When upgrading pdf.js, re-check for an eval path.
  Rejected: an `<iframe>`/`<object>` with the browser's PDF viewer (differs
  per browser, poor on mobile, and needs relaxed framing headers), and
  server-side page images (more storage, a second conversion step).
- **Storage.** `FILE_STORAGE_DIR` is required by both the API and the
  worker. Dev uses `$PWD/.files`, the demo `$PWD/.demo-data/files`, Compose
  a `files` volume at `/var/lib/openflow/files` mounted in `server` and
  `worker`. The image creates that directory owned by 1000:1000, so a fresh
  named volume inherits the ownership.

## Image size

LibreOffice and DejaVu fonts go into the server image. Measured with
`nix path-info -Sh` on `.#serverImage` (the gzip-compressed image archive):

| State | Size |
|---|---|
| Before (HEAD, no LibreOffice) | 128.4 MiB |
| After (libreoffice-stable, dejavu_fonts, fontconfig) | 977.5 MiB |

The image grows about 7.6 times. Alternatives: a separate converter
container (more moving parts and a network hop for a single-host
deployment) and a LibreOffice-free renderer (breaks the DOCX decision).
If the size matters, the worker can later move to its own image; both
services share one image today (ADR 0005).

## Consequences

- HR can edit templates in Word; output fidelity is LibreOffice's.
- Document generation is retryable and exactly-once in effect, with a
  known harmless orphan window.
- The image is much larger and conversion needs memory; concurrency is
  capped.
- Documents are never deleted yet; retention is a follow-up.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
