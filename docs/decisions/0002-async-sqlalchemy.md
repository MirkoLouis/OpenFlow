# 0002. Async SQLAlchemy with psycopg 3, one transaction per request

Date: 2026-12-01
Status: Accepted

## Context

The API is FastAPI; a worker process arrives later. Both should share one
database access mode. RLS context (`app.org_id`) is set per transaction, so
the transaction boundary must be well defined.

## Decision

- SQLAlchemy 2.x async `AsyncSession` over the psycopg 3 async driver.
- `core/db.py` exposes `DbSession = Annotated[AsyncSession,
  Depends(get_session, scope="function")]`. One transaction per request:
  commit on success, rollback on exception, `set_config('app.org_id', ...,
  true)` once the principal is known.
- `scope="function"` is required. With FastAPI's default request scope the
  dependency's teardown (and so the commit) ran after the response was
  sent, so a client could observe a 2xx before the data was durable, and a
  commit failure could not change the response. This was found in review
  of Task 2.
- A guard test fails if any route or dependency uses `get_session` other
  than through `DbSession`.

## Alternatives

- Sync sessions: rejected; non-idiomatic with FastAPI and would give the
  API and worker different modes.
- psycopg 2 / asyncpg: rejected; psycopg 3 is the maintained psycopg line
  and supports async and server-side parameter binding.
- Commit in a middleware: rejected; harder to combine with per-request
  `set_config` and error mapping.

## Consequences

- The response is sent only after commit; a commit error becomes a 500 with
  the standard error shape.
- Long requests hold a transaction (and a pooled connection) for their
  duration; avoid slow external calls inside handlers.
- CPU-bound work (Argon2 hashing) must not block the event loop; one known
  place where it does is tracked in the phase 1 retro follow-ups.
