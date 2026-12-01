# 0008. Fixed milestones map custom stages to reporting categories

Date: 2026-12-01
Status: Accepted

## Context

Stage names and counts differ per process: DepEd has initial evaluation,
ranking and appointment; a tech pipeline has recruiter screen, take-home
and interview loop. Anything that must compare processes (a funnel, a
time-to-hire figure) cannot rely on stage keys.

## Decision

- Each stage declares a `milestone` from a fixed set defined in code
  (`Milestone` in `engine/definition.py`): `applied`, `screening`,
  `assessment`, `interview`, `decision`, `offer`, `hired`,
  `not_selected`, `withdrawn`.
- The set is a Pydantic `Literal` validated when a definition is parsed
  and published. It is not a database ENUM or CHECK: the milestone lives
  inside the `definition` jsonb of an immutable version, and the project
  rule is no ENUM types.
- System stages are implicit and reserved: `applied` (start) and the
  terminals `hired`, `not_selected`, `withdrawn`. Their milestone equals
  their key. Pipelines may not reuse these keys, and every non-terminal
  stage can always reach `not_selected` and `withdrawn`.
- The job board returns each column's `milestone` next to its stage key
  and name. A waitlist is an ordinary stage with milestone `decision`.

## Alternatives

- Free-text milestones per org: rejected; nothing could be compared across
  processes.
- Database ENUM or CHECK constraint: rejected; milestones are not columns,
  and adding a value would need a migration for an app-level concept.
- Milestone derived from stage key naming: rejected; brittle and
  unvalidated.

## Consequences

- Adding a milestone is a code change and a deploy; existing versions stay
  valid because they are immutable and only use the old values.
- Only the board consumes milestones in phase 2. Cross-process reports
  that group by milestone are future work; this ADR fixes the vocabulary
  they will use.
- The validator checks that a milestone is in the set, not that the
  author's choice is sensible.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
