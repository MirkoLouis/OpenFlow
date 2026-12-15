# Phase 3 retro (background work)

Date: 2026-12-15
Scope: slices 3a-3e, one plan and one pull request each (PRs #5-#8, then
the 3e branch). Server tests: 542 after 3a, 628 after 3b, 697 after 3c,
757 after 3d, 797 after 3e. Web tests: 108.

## What shipped

- **3a, error taxonomy** (ADR 0009): one registry of codes, each with a
  kind, a `retryable` flag and an origin. The worker's retry decisions
  read that flag.
- **3b, outbox and worker** (ADR 0010): a move writes its transition and
  its jobs in one transaction; the worker claims with leases, retries with
  backoff and dead-letters. Operations page with attempts and retry.
- **3c, email** (ADR 0011): sandboxed templates, three backends, and a
  kill test with an unreliable provider.
- **3d, documents** (ADR 0012): DOCX to PDF, stored and previewed in the
  app.
- **3e, notifications** (ADR 0013): `notify_role`, `remind_after_days`,
  the notifications API and the header bell.

## What went well

- Building the taxonomy first paid off in every later slice. No handler
  contains retry logic; it raises a code and the worker decides.
- The kill tests (`SIGKILL` in the middle of a batch) made "no job is
  lost" something a test shows and not something a document claims.
- Each handler was small by 3e, because the context loader, savepoint,
  audit and attempt log already existed.
- Guard tests (`test_error_guards.py`, route coverage, the RLS table map)
  failed as intended when something new was not declared.

## What went wrong / what reviews caught

| Issue | Slice | Fix |
|---|---|---|
| The claim function could lease an exhausted, expired job for one attempt too many | 3b | Re-lease only while `attempts < max_attempts` (`872af0b`) |
| A worker could reclaim its own expired job, so the stale run could finish the newer attempt | 3b | Every status update also checks the attempt number (`b0f8c35`) |
| The health file was touched only between batches, so a long batch looked unhealthy | 3b | Heartbeat task (`a0e551f`) |
| Jinja error messages, and then their exception chain, could carry candidate data into job rows and logs | 3c | Report only part and line, raise `from None` (`09480e6`, `c1b0f9b`) |
| A malformed recipient raised an unclassified error that could contain the address | 3c | `email.invalid_recipient`, permanent (`2e1629e`) |
| SMTP credentials could be sent without TLS to a remote host | 3c | Settings refuse it unless the host is loopback (`bac79d9`) |
| PDF responses had no `Cache-Control` | 3d | `private, no-store` (`6d37130`) |
| A failed conversion could leave `soffice.bin` running | 3d | Kill the process group on every path (`6d37130`) |
| The plan named a pdf.js option that the installed version does not have | 3d | Option removed, checked against the built files (`86b0fc4`) |
| ADR 0013 claimed that `read-all` never marks an unseen notification; two concurrent jobs can break that | 3e | Accepted and documented in the ADR |
| The spec allowed the worker to use roles up to 60 seconds old, so a revoked user could still be notified | 3e | Owner review: cache removed, access read for every job |
| A notification kept showing the candidate's name after its reader lost access to the application | 3e | Need-to-know check on every read |

## Deviations from the spec

- `POST /api/notifications/read-all` takes `up_to`; the spec has no body.
  Without it, a notification that arrived after the last poll would be
  marked read unseen.
- A job with no recipient succeeds with the note
  `notification.no_recipients`, so Operations explains the silence.
- The latest transition is found by `id`. The spec does not say how, and
  ordering by `at` would be wrong after a lock wait.
- The role-holder lookup is not cached. The spec's 60-second cache broke
  least privilege.

## Follow-ups

- No seed pipeline uses `remind_after_days`, so reminders are not visible
  in the demo.
- Nothing removes old notifications, jobs, documents or orphaned PDFs.
- Notifications have no paging past the newest 30.
- A failed "mark read" on a single notification is not shown to the user.
- Only logout clears the browser's query cache. After a session expires,
  another user signing in on the same tab can briefly see cached data.
- Missing access controls: multi-factor authentication, just-in-time
  elevation, and separation of duties between evaluating and deciding.
- CD, and a fuller CI with it, is the project's last task.

## Interview story: at least once, and exactly once

A stage move has to change the database and cause effects outside it: an
email, a PDF, a message. Doing both in the request means one of them can
succeed without the other.

OpenFlow writes the effects down first. The move and its jobs commit in
one transaction (the outbox), and a worker runs the jobs afterwards. From
there the guarantee depends on where the effect lives:

| Effect | Guarantee | How |
|---|---|---|
| Notification, document row, audit row | Exactly once | Written in the same transaction as the job's outcome |
| PDF file | Exactly once in effect | A crash can leave an unreferenced file, never a second document |
| Email | At least once | The provider is outside the transaction; a stable Message-ID and idempotency key let the receiver deduplicate |

Two bugs are worth telling. A lease based only on worker identity is not a
fence, because the same worker can reclaim its own expired job; the
attempt number has to be part of the check. And a timestamp is not an
order: `now()` is when the transaction started, so a move that waited for
a lock looks older than the one it waited for.
