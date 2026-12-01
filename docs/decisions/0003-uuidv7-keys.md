# 0003. UUIDv7 primary keys

Date: 2026-12-01
Status: Accepted

## Context

Identifiers appear in URLs and in exported templates that may be imported
into other installs. They must not be enumerable and must not collide
across installs.

## Decision

Every primary key is `uuid DEFAULT uuidv7()`, using the native function in
PostgreSQL 18. No application-side generation is required (the CLI
generates an org id up front only because RLS needs it before the insert).

## Alternatives

- `bigint` identity: rejected; enumerable, and collides on template
  export/import across installs.
- UUIDv4 (`gen_random_uuid()`): rejected; random order fragments B-tree
  indexes. UUIDv7 is time-ordered, so inserts stay index-local.
- Application-generated UUIDv7: rejected; needs a library and gives no
  benefit now that Postgres 18 has the function.

## Consequences

- Requires PostgreSQL 18 or newer (dev shell and `postgres:18` image).
- The embedded millisecond timestamp is visible in the id; acceptable, as
  creation time is not secret.
- 16-byte keys and foreign keys cost more space than `bigint`.
