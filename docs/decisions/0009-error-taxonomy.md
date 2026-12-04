# 0009. One error taxonomy with a central catalog and origin capture

Date: 2026-12-05
Status: Accepted

## Context

Until phase 2 errors were ad hoc: a handful of `AppError` subclasses
(`NotFound`, `Forbidden`, `Conflict`, ...) took free-text codes such as
`gate_failed` or `last_owner`, validation business checks all shared
`validation_error`, and an unexpected exception became a bare
`internal_error`. Nothing told a client whether to retry, and nothing
told an operator which function or module a failure came from.

The author's rule for phase 3 (background work: workers, queues, outbound
email) is that every failure is traceable to a function, a module or an
external link. Background jobs also need a machine-readable retry
decision, so the taxonomy has to exist before the job runner does.

## Decision

- **Catalog.** Every error is an `ErrorSpec` declared once in
  `core/error_catalog.py`: stable `code`, `kind`, HTTP status, default
  message, owning module (area) and `retryable`. Codes are dotted
  `<area>.<name>` in lower snake case. The catalog is indexed by code and
  a duplicate code raises at import. Raising code constructs
  `AppError(spec, ...)`; there are no per-code subclasses.
- **Kinds.** `validation`, `not_found`, `permission`, `conflict`,
  `internal`, `dependency`, and `rate_limited`. The spec listed the first
  six; `rate_limited` (HTTP 429, retryable, carries `Retry-After`) is an
  amendment so a login lockout is not folded into `permission` or
  `conflict`. Authentication failures (401) use kind `permission`.
- **Retry rule.** `dependency` and `rate_limited` default to
  `retryable=true`; permanent dependency rejections are registered with
  `retryable=false`; every other kind is `retryable=false`.
- **Envelope.** `{"error": {"code", "message", "details", "kind",
  "retryable", "origin": {"module", "function"}, "request_id"}}`. The
  `X-Request-ID` header is set as before.
- **Origin capture.**
    - A raised `AppError` records the innermost `openflow.*` traceback
      frame (the `raise` statement, not the helper that built the error).
    - An error that is never raised (built and handled, e.g. converted
      from a cause) keeps its construction origin.
    - Framework errors (Starlette HTTP errors, request validation) fall
      back to the matched endpoint's module and qualified name.
    - An unknown route has no endpoint: `origin.function` is `null`.
- **Production redaction.** With `EXPOSE_INTERNAL_ORIGIN` false (the
  default), responses for kind `internal` set `origin.function` to
  `null`; the module stays. Other kinds always expose it (they are
  expected, client-addressable failures). The dev environment
  (`nix/dev-env.nix`) and the test settings set it to true. Logs always
  carry the full origin.
- **Logging.** Each error log line carries `code`, `kind`, `retryable`,
  `origin_module`, `origin_function`, `request_id` and `org_id` (null when
  unauthenticated). 5xx logs at error level, 4xx at warning, event name
  `app_error`.
- **Database mapping.** SQLAlchemy `DBAPIError`s are mapped by SQLSTATE in
  one place (`database_error_spec`), shared by the API handler and the
  CLI:
    - no SQLSTATE, class 08 (connection exception), 57P01/57P02/57P03
      (admin or crash shutdown, cannot connect now), 53300 (too many
      connections) or a connection invalidated by the pool:
      `dependency.database_unavailable` (503);
    - 40P01 (deadlock) and 40001 (serialization failure):
      `dependency.database_conflict` (503, not 409: the same request
      succeeds unchanged when retried);
    - 55P03 (lock not available) and 57014 (statement timeout):
      `dependency.database_timeout` (503);
    - anything else, including integrity errors that no service
      translated: `internal.unexpected` (500).

  The mapping applies to `OperationalError` and `InterfaceError` only, in
  the API handlers and the CLI alike; `ProgrammingError`, `DataError` and
  the rest are defects and stay `internal.unexpected`. The health
  endpoint has no handling of its own and goes through the same handler.
- **Schedule rule.** `closes_at` before `opens_at` is `job.invalid_schedule`
  when only one date is in a patch and the other is stored. When both
  dates are in one request body, the Pydantic schema validator rejects it
  first and the client sees `request.validation_error`. Both are
  `validation`/422; clients should handle both.
- **CLI.** Failures print `Error [<code>]: <message>` to stderr and exit
  by kind: validation 2, not_found 3, permission 4, conflict 5,
  dependency 6, rate_limited 7, internal 1. Unexpected exceptions print
  the exception type only, never its text. Every CLI error is also
  logged as one JSON `app_error` line on stderr (stdout stays clean for
  results such as the org id), with the origin and, for server side
  failures, the cause's traceback. Exit 2 for validation collides with
  the exit code Click/Typer use for command line usage errors (unknown
  option, missing argument); the `Error [<code>]` prefix tells them
  apart.
- **Known limits.**
    - A failure after the response has started (streaming or a
      `FileResponse` failing mid-send) cannot be turned into an error
      envelope and produces no `app_error` line.
    - `origin.function` is exposed in production for every kind except
      `internal`; this is deliberate (expected, client-addressable
      failures).
    - `engine/` is outside the raise guard on purpose: it is a pure
      module whose exceptions are converted to `AppError` at the service
      and CLI boundary.
    - The guard tests are static and have known bypasses (a string held
      in a variable passed to `AppError`, re-raising a lowercase
      variable); meta-tests prove they fire on the direct violations.
- **Guard tests** (`tests/test_error_guards.py`) keep the taxonomy from
  eroding: no raw string codes passed to `AppError`, no raises outside
  the taxonomy in `services/`, `api/`, `repositories/`, `core/` and
  `cli.py` (deliberate re-raises and helpers annotated `-> AppError` are
  allowlisted), every catalog spec is used and belongs to a declared
  area, every HTTP status 100-599 maps to a catalog member, and the CLI
  error format and exit codes are checked end to end. The code pattern
  and duplicate codes are enforced when the catalog is built. Engine exceptions (`SeedError`, Pydantic
  `ValidationError`) are converted to `AppError` at the service/CLI
  boundary.

### Old to new codes

Generated from `CATALOG`; the "Replaces" column is the code the old API
returned. All `http.*` codes are for plain status errors raised by
Starlette/FastAPI (unknown routes, wrong methods, oversize bodies).

| Code | Kind | Status | Retryable | Module | Replaces |
|---|---|---|---|---|---|
| `auth.not_authenticated` | permission | 401 | no | auth | `not_authenticated` |
| `auth.invalid_credentials` | permission | 401 | no | auth | `invalid_credentials` |
| `auth.too_many_attempts` | rate_limited | 429 | yes | auth | `too_many_requests` |
| `authz.missing_permission` | permission | 403 | no | authz | `missing_permission` |
| `authz.out_of_scope` | permission | 403 | no | authz | `out_of_scope` |
| `authz.stage_role_not_allowed` | permission | 403 | no | authz | `stage_role_not_allowed` |
| `authz.unknown_permission_key` | internal | 500 | no | authz | (bare ValueError, surfaced as `internal_error`) |
| `request.bad_origin` | permission | 403 | no | request | `bad_origin` |
| `request.validation_error` | validation | 422 | no | request | `validation_error` |
| `resource.not_found` | not_found | 404 | no | resource | `not_found` |
| `move.gate_failed` | validation | 422 | no | move | `gate_failed` |
| `move.version_conflict` | conflict | 409 | no | move | `version_conflict` |
| `move.transition_not_allowed` | validation | 422 | no | move | `transition_not_allowed` |
| `move.override_reason_required` | validation | 422 | no | move | `override_reason_required` |
| `move.reason_required` | validation | 422 | no | move | `reason_required` |
| `submission.invalid` | validation | 422 | no | submission | `invalid_submission` |
| `submission.stage_has_no_form` | validation | 422 | no | submission | `stage_has_no_form` |
| `submission.stage_not_current` | validation | 422 | no | submission | `stage_not_current` |
| `job.unknown_pipeline_version` | validation | 422 | no | job | `unknown_pipeline_version` |
| `job.invalid_status_transition` | validation | 422 | no | job | `invalid_status_transition` |
| `job.invalid_schedule` | validation | 422 | no | job | `validation_error` |
| `job.unknown_users` | validation | 422 | no | job | `unknown_users` |
| `application.job_not_open` | validation | 422 | no | application | `job_not_open` |
| `application.duplicate` | conflict | 409 | no | application | `duplicate_application` |
| `candidate.duplicate` | conflict | 409 | no | candidate | `duplicate_candidate` |
| `role.last_owner` | conflict | 409 | no | role | `last_owner` |
| `role.self_lockout` | conflict | 409 | no | role | `self_lockout` |
| `org.invalid_name` | validation | 422 | no | org | `validation_error` |
| `org.invalid_slug` | validation | 422 | no | org | `validation_error` |
| `org.invalid_email` | validation | 422 | no | org | `validation_error` |
| `org.password_too_short` | validation | 422 | no | org | `validation_error` |
| `org.slug_taken` | conflict | 409 | no | org | `slug_taken` |
| `org.email_taken` | conflict | 409 | no | org | `email_taken` |
| `demo.exists` | conflict | 409 | no | demo | `demo_exists` |
| `pipeline.seed_invalid` | internal | 500 | no | pipeline | (engine `SeedError`, uncaught) |
| `board.unknown_stage` | internal | 500 | no | board | (bare log event `board_card_unknown_stage`) |
| `config.missing_setting` | internal | 500 | no | config | (none, new) |
| `internal.unexpected` | internal | 500 | no | internal | `internal_error` |
| `dependency.database_unavailable` | dependency | 503 | yes | dependency | `database_unavailable` |
| `dependency.database_conflict` | dependency | 503 | yes | dependency | (none, new) |
| `dependency.database_timeout` | dependency | 503 | yes | dependency | (none, new) |
| `http.bad_request` | validation | 400 | no | http | `bad_request` |
| `http.unauthorized` | permission | 401 | no | http | `unauthorized` |
| `http.forbidden` | permission | 403 | no | http | `forbidden` |
| `http.not_found` | not_found | 404 | no | http | `not_found` |
| `http.method_not_allowed` | validation | 405 | no | http | `method_not_allowed` |
| `http.conflict` | conflict | 409 | no | http | `conflict` |
| `http.payload_too_large` | validation | 413 | no | http | `payload_too_large` |
| `http.unsupported_media_type` | validation | 415 | no | http | `unsupported_media_type` |
| `http.validation_error` | validation | 422 | no | http | `validation_error` |
| `http.too_many_requests` | rate_limited | 429 | yes | http | `too_many_requests` |
| `http.error` | validation | 400 | no | http | `http_error` |
| `http.server_error` | internal | 500 | no | http | `http_error` (5xx) |

## Alternatives

- Per-module exception hierarchies (`MoveError`, `AuthError`, ...):
  rejected; one class plus a catalog gives the same traceability through
  `origin.module` and the code prefix, without a class per code, and the
  retry/status/kind decision stays in one table instead of scattered
  across subclasses.
- Numeric error codes (`E1042`): rejected; they need a lookup to read in a
  log line or a bug report, and nothing in the stack needs a compact
  code. Dotted names are self-describing and greppable.
- Keeping the `NotFound`/`Forbidden`/`Conflict` subclasses with free-text
  codes: rejected; this is how kind, status and retryability drifted
  apart, and a typo in a string code compiled fine.

## Consequences

- The wire format changes. The frontend and any other API client must
  switch to the new codes (the web client reads the new envelope and
  codes in the same slice); clients that matched `gate_failed`,
  `version_conflict` and friends must match the dotted names.
- Every new error is registered in the catalog first, and the guard tests
  fail if a raise bypasses it, which adds a small step to each feature.
- `retryable` and `kind` give phase 3's job runner its retry decision
  without inspecting messages.
- `origin.function` is only as useful as the traceback: errors raised
  through a shared helper show the raising frame, not the caller that
  triggered it.
- Hiding `origin.function` for `internal` errors in production trades a
  little client-side debuggability for not leaking code structure on
  unexpected failures; logs keep the full origin.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
