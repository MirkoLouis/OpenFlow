# 0007. Form definitions are versioned with the pipeline

Date: 2026-12-01
Status: Accepted

## Context

A submission must be validated against the form as it was when the
application entered its pipeline. If an admin could change a form or a
published pipeline in place, applications in flight and past decisions
would silently change meaning. The job pins `pipeline_version_id`, so the
form set should travel with that version.

## Decision

- `form_definitions` rows belong to one `pipeline_version_id`
  (`UNIQUE (pipeline_version_id, key)`). The form for a stage is found
  through the application's pinned version, and the service takes a
  submission's `form_definition_id` from it (no DB constraint; enforced in
  the service).
- `pipeline_versions` and `form_definitions` are immutable. The app role
  has SELECT and INSERT only, and a `forbid_mutation()` trigger raises
  `immutable_row` on UPDATE and DELETE for every role including the
  owner. A statement-level trigger blocks TRUNCATE, which row triggers do
  not see (migration `0002_engine.py`). A change is a new version.
- Seed pipelines are installed as per-org copies when an org is created
  (`create_org`, as `openflow_owner`). A later seed change never alters an
  existing org's versions. Seed files live in the package at
  `server/openflow/seeds/` so the built image ships them.
- A form is a JSON Schema (draft 2020-12, validated with
  `Draft202012Validator`) plus a `ui_schema` mapping property to widget,
  label and order. Widgets: `text`, `number`, `date`, `select`,
  `score_1_5`, `pass_fail_reason`, `checklist`. `file` is deferred.
- `pass_fail_reason` is one shared subschema under `$defs`, referenced
  with `$ref`: `{status: QUALIFIED|DISQUALIFIED, reason}`, and a
  non-blank `reason` is required when DISQUALIFIED. `check_form_definition`
  requires such properties to be exactly that `$ref`, requires
  `score_1_5` to be integer 1..5, and rejects unresolvable `$ref`s at
  publish time.
- Validation errors are returned as plain-English field messages.

## Alternatives

- Forms as independently versioned entities: rejected; a pipeline version
  would need a second table to say which form versions it accepts.
- Mutable forms with a "current" pointer: rejected; breaks the frozen
  version rule.
- A custom field DSL instead of JSON Schema: rejected; JSON Schema gives
  validation for free and the SPA renders the same document.
- Application-level immutability only (no trigger): rejected; the trigger
  also covers the owner role and manual SQL.

## Consequences

- The `$defs` block for `pass_fail_reason` is duplicated across seed form
  files; accepted, since each form document must be self-contained.
- Per-org copies cost storage, and a seed fix reaches an org only as a new
  version, never as an edit.
- Because TRUNCATE is blocked for every role, the test cleanup fixture
  disables the `*_no_truncate` triggers for its own transaction scope.
- Cross-version consistency (application, job and submission pointing at
  the same version) is a service rule, not a constraint.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
