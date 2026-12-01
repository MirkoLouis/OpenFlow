# 0001. Cookie sessions with hashed opaque tokens

Date: 2026-12-01
Status: Accepted

## Context

OpenFlow is a self-hosted, browser-only ATS. Authentication must support
instant revocation (deactivated user, logout, role change) and should not
need a client-side refresh flow.

## Decision

- Server-side sessions. The session token is 32 random bytes, sent as an
  opaque value in the `openflow_session` cookie. Postgres stores only its
  SHA-256 hash, so a database read does not yield usable tokens.
- Cookie attributes: `HttpOnly`, `SameSite=Lax`, `Path=/`, `Secure`
  controlled by `COOKIE_SECURE` (default true; false only for plain-http
  development). Lifetime is `SESSION_TTL_HOURS` (default 12).
- CSRF: an unsafe-method request (everything except GET, HEAD, OPTIONS) carrying the session cookie must send an `Origin`
  header listed in `ALLOWED_ORIGINS`. A missing `Origin` is rejected.
  `ALLOWED_ORIGINS` is required (no default) so the check cannot fail open.
- Login rate limiting: an in-process limiter keyed by email and client IP.
  `try_acquire` is an atomic check-and-reserve (no await between check and
  reserve); a successful login clears both keys. It returns `Retry-After`.
- `X-Forwarded-For` is deliberately not trusted, because trusting it without
  a known proxy allows spoofing the IP key.

## Alternatives

- JWT access + refresh tokens: rejected. Revocation needs a deny-list or
  short expiry plus a refresh flow, which is complexity without benefit for
  a same-origin browser app.
- CSRF tokens (double submit): rejected in favour of the Origin check,
  which needs no client cooperation; SameSite=Lax is defence in depth.
- Redis-backed rate limiter: rejected for phase 1 to avoid another service.

## Consequences

- Revocation is a row delete; every request resolves the session in the
  database (via a SECURITY DEFINER function, see ADR 0004) and updates
  `last_seen_at`.
- The limiter is per process. With several replicas the effective limit
  multiplies by the replica count.
- Behind a reverse proxy or NAT every client shares one IP key, so one
  client can lock out the per-IP bucket for all. Document in deploy docs;
  revisit with a trusted-proxy setting or a shared store.
- Non-browser API clients must send an allowed `Origin` on writes.
