# 0004. Forced row-level security with owner, app and auth roles

Date: 2026-12-01
Status: Accepted

## Context

OpenFlow is multi-tenant in one database. Tenant isolation must hold even
if application code forgets a filter, and unset context must fail closed.

## Decision

- Every org-scoped table has `org_id uuid NOT NULL REFERENCES orgs(id)`,
  `ENABLE` and `FORCE ROW LEVEL SECURITY`, and one policy `org_isolation`
  with identical `USING` and `WITH CHECK` expressions (`orgs` is checked on
  `id`).
- Roles: `openflow_owner` owns tables and runs migrations and the CLI;
  `openflow_app` gets DML grants only (`INSERT, SELECT` on append-only
  tables) and is `NOBYPASSRLS`.
- Implementation-time additions:
  1. Third role `openflow_auth` (`NOLOGIN BYPASSRLS`) owns the two
     `SECURITY DEFINER` functions (`auth_find_user`,
     `auth_resolve_session`; fixed `search_path`, `EXECUTE` revoked from
     PUBLIC and granted to `openflow_app`). It has `SELECT` on `users` and
     `sessions` only. FORCE RLS subjects the table owner to the policies,
     so owner-owned definer functions would see zero rows without an org
     context, which the original spec design overlooked. A narrow
     BYPASSRLS role keeps the bypass minimal; giving BYPASSRLS to the owner
     was rejected as broader.
  2. The policy expression is
     `org_id = NULLIF(current_setting('app.org_id', true), '')::uuid`.
     After a transaction-local `set_config`, a pooled connection reads `''`
     rather than NULL, and `''::uuid` raises an error instead of failing
     closed. `NULLIF` restores the NULL (match nothing) behaviour.
  3. Composite same-org foreign keys `(org_id, x_id)` referencing
     `(org_id, id)` on sessions, user_roles, role_grants and audit_log.
     FK checks bypass RLS, so a plain `x_id` FK would let a row in org A
     reference a row in org B. Phase 2 tables must follow the same pattern.
  4. `openflow_owner` is a member of `openflow_auth`, so migrations can
     `ALTER FUNCTION ... OWNER TO openflow_auth`. Accepted: the owner can
     already disable RLS on its own tables, so membership adds no
     meaningful privilege.
- `db/bootstrap.sql` (shared by the dev shell and compose) creates roles
  and databases idempotently.

## Alternatives

- Application-level `WHERE org_id` only: rejected; a single missed filter
  leaks data.
- `NOBYPASSRLS` owner with `BYPASSRLS` on the owner role: rejected as
  broader than needed.
- Plain FKs plus application checks for same-org references: rejected;
  not enforced by the database.
- Not forcing RLS on owner-owned tables: rejected; the owner role runs the
  CLI, and isolation there should also be explicit.

## Consequences

- Every transaction must set `app.org_id` before touching org tables; login
  and session resolution go through the two definer functions.
- Tests run migrations on `openflow_test` and assert that the set of RLS
  tables equals `pg_policies`, so a new table without a policy fails CI.
- Composite FKs need a `UNIQUE (org_id, id)` on each referenced table.
- A compromise of `openflow_owner` credentials defeats RLS (see ADR 0005
  for where those credentials live).
- Audit scope: the per-request `sessions.last_seen_at` heartbeat UPDATE is
  deliberately not audited (it is not a business event), and failed logins
  are not audited either (the login rate limiter covers them).
