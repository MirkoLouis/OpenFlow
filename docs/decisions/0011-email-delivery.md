# 0011. Email delivery: pluggable backends, sandboxed templates, Mailpit for dev

Date: 2026-12-08
Status: Accepted

## Context

The `send_email` action (ADR 0010) must deliver mail at least once and
tolerate duplicates, fail with the error taxonomy (ADR 0009), and never
let candidate data run as template code or leak into logs. Developers
and demos need to see mail and retries without a real mail provider.

## Decision

- **Backends.** `EMAIL_BACKEND` selects one of three:
  - `smtp`: real delivery with `smtplib` in a worker thread, TLS mode
    `SMTP_TLS` (`none`, `starttls`, `tls`), optional login.
  - `mock_api`: a provider stand-in that deduplicates by idempotency key
    in `email_mock_deliveries`, then hands the message to SMTP.
  - `flaky`: wraps `mock_api` and injects faults.

  A missing or invalid setting makes `openflow worker` exit 1 with
  `config.missing_setting`; the message names variables only, never values.
- **Identity.** The Message-ID is `<sha256(idempotency_key)[:32]@openflow>`,
  so a retry reuses it and receivers can deduplicate. `mock_api` and
  `flaky` also send an `Idempotency-Key` header.
- **mock_api store order.** In its own transaction it records the key,
  sends, then commits. A failed send rolls the record back, so the retry
  delivers. A crash after the SMTP hand-off and before the commit can send
  once more; this is the same window as plain SMTP, and the Message-ID
  stays identical. Mailpit does not collapse duplicates; the store row
  stays unique per key.
- **Flaky faults.** With probability `EMAIL_FLAKY_RATE` one fault is chosen
  uniformly: timeout (the provider never saw the request), 503
  (unavailable), or dropped acknowledgement (the message is delivered, the
  caller sees a timeout). `EMAIL_FLAKY_SEED` makes the sequence
  reproducible; a fixed seed replays the same sequence after a worker
  restart, so tests vary the seed per worker run. The demo leaves it unset.
- **Errors.** SMTP failures map to `dependency.smtp_unavailable`
  (retryable: connection, timeout, TLS, 4xx) or `dependency.smtp_rejected`
  (permanent: 5xx). A malformed address is `email.invalid_recipient` and a
  missing one `email.no_recipient`, both raised before any connection or
  record. The original exception is suppressed because its text can
  contain the address. SMTP auth failures (535) and other permanent 5xx
  replies dead-letter immediately: fix the credentials, then retry the
  dead jobs from Operations. `EMAIL_TIMEOUT_SECONDS` bounds each socket
  operation, not the whole send.
- **Template sandboxing.** Jinja `SandboxedEnvironment` compiles the
  template source only; context values are data and are never compiled.
  HTML is autoescaped, `StrictUndefined` raises on unknown variables, and
  line breaks in the subject collapse to a space so a value cannot inject
  headers. Template errors carry only the part and line and suppress the
  Jinja exception chain, so candidate values never reach logs.
- **Templates are versioned.** `message_templates` rows belong to a
  pipeline version and are immutable. Migration 0004 backfills them for
  existing versions from a frozen copy of the seed templates, so later
  edits to the seed files do not change a migration's result.
- **Audit.** `email.sent` is recorded in the sending transaction without
  the address.
- **Mailpit is dev and demo only.** `nix run .#dev` and `.#demo` run
  Mailpit (SMTP 127.0.0.1:1025, inbox http://localhost:8025) as a
  process; dev uses `smtp`, demo uses `flaky` at 0.3. Mailpit accepts and
  stores everything, so it is an inspection sink, not a delivery path.
  The compose deployment does not include it and requires real SMTP
  settings in `deploy/.env`.

## Consequences

- Retry and duplicate behaviour is demonstrable and tested without a
  provider (the email kill-test runs through the flaky backend).
- Delivery is at least once; a rare duplicate is possible in the crash
  window and carries the same Message-ID.
- Production mail depends on an operator-supplied SMTP relay.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
