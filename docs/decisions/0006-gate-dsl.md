# 0006. Declarative JSON gate DSL

Date: 2026-12-01
Status: Accepted

## Context

A stage can require conditions before an application moves on (for
example "every criterion QUALIFIED", "panel average at least 3.5"). The
rules differ per process and are stored in the pipeline definition, which
is data an admin will eventually edit. The condition must therefore be
data too: safe to store, validate at publish time, and explain to a user
when it fails.

## Decision

- A gate is a JSON tree (`engine/definition.py`, `engine/gates.py`):
  `{"all": [...]}`, `{"any": [...]}`, `{"not": cond}`, a leaf
  `{"form", "field", <op>: value}` or an aggregate
  `{"agg": "avg"|"min"|"max"|"count", "form", "field", <op>: value}`.
  Operators are `eq ne gt gte lt lte in`; exactly one per leaf or
  aggregate. Unknown keys are rejected by the Pydantic models.
- Paths are dot-separated and rooted at the submission's `data`. `*`
  matches every key of an object or every item of an array, so
  `criteria.*.status` reads each criterion.
- A leaf evaluates over all submissions of its form. It is true only if at
  least one value matched and every matched value satisfies the operator,
  so with several evaluators all must agree. An aggregate reduces the
  numeric values over all submissions; `count` counts submissions.
- No submissions for the form means false (reason "No submissions for
  form ..."). Incomparable types (including bool against number) are
  false, never an exception.
- `evaluate_gate` is a pure function: no I/O, no `eval`. It returns
  `GateResult(passed, failures)` where each failure is a plain-English
  reason, surfaced as `details.reasons` of the 422 `gate_failed` error.
  The service loads only the forms a gate references and passes them in.
- The publish validator rejects a gate that references a form of a later
  stage (a gate may use its own stage's form and earlier ones).
- A stage's gate is its exit condition, evaluated on forward moves.

## Alternatives

- Embedded expression language or `eval`: rejected; input would become
  code (project security rule), and failure reasons could not be derived
  from an opaque expression.
- JsonLogic: rejected in the design spec; it does not express "all
  criteria of form X" or aggregates directly, and does not map one to one
  onto the phase 4 sentence builder.
- Python plugins per process: rejected; they cannot be stored in a
  versioned definition or edited by an admin, and they run user-supplied
  code.
- Hard-coded per-process rules, as in RSP: rejected; supporting another
  process needs a code change and a deploy.

## Consequences

- `not` over a form with no submissions passes, because the inner
  condition fails; this is intended ("absent" satisfies "not X") and
  commented in the interpreter.
- An aggregate over a field with no numeric values fails with its own
  reason rather than raising.
- The grammar is small by design. Anything beyond comparison and
  aggregation (cross-form arithmetic, date maths) needs a new node type
  and a new ADR.
- Failure messages widen the rounding of an average so a failing value is
  never shown as passing (3.46 against "at least 3.5").

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
