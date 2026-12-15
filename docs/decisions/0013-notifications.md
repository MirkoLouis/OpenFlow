# 0013. Notifications: worker-written rows, scoped recipients, polled bell

Date: 2026-12-15
Status: Accepted

## Context

Two stage actions (ADR 0010) tell people about an application:
`notify_role` when it enters a stage, and `remind_after_days` when it has
stayed there too long. Only users who may see the application may be told
about it, a retried job must not notify twice, and a reminder must never
block a move.

## Decision

- **Rows written by the worker.** A handler inserts one `notifications`
  row per recipient and one audit row in the job's savepoint, so they
  commit together with the job outcome. That makes the action exactly-once
  in effect. `UNIQUE (created_by_job_id, user_id)` backs it up: one job can
  never give a user two rows.
- **Recipients go through the normal scope rules.** The worker loads the
  org's active users as principals and filters them with the same
  application scope clause the API uses. `notify_role` needs
  `application.view`; a reminder needs `application.move` and one of the
  stage's `allowed_roles` (an empty list allows any role). An evaluator
  who is not on the job's team is not notified.
- **Access is never cached.** Users, roles, grants and job teams are read
  from the database for every job, so a revocation applies from the next
  lookup in every process. This replaces the 60-second cache in the phase
  3 spec, which broke least privilege: someone who had just lost a role
  could still be sent a candidate's name.
- **Access is checked again on every read.** A title names a candidate, so
  the list, the unread count and both read routes include only
  notifications whose application the user may view at that moment. Losing
  access hides them; regaining it shows them again. The application is
  found through the job that wrote the notification, so no extra column is
  needed.
- **Stale reminders are detected, not cancelled.** A reminder is a job
  scheduled `days` ahead. When it runs it compares its own transition with
  the application's latest one. Any later transition makes it stale, even
  one back into the same stage, because that entry queued its own reminder.
- **The latest transition is the highest `id`.** `stage_transitions.at`
  defaults to the transaction start, so a move that waited on the row lock
  can carry an earlier `at` than the move before it. The uuidv7 `id` is
  generated at the insert, after the lock.
- **No lock on the application.** If a move commits just after the
  staleness check, the reminder is still sent. It was true when checked,
  and a reminder is only advice.
- **Outcome notes.** A handler may return an `AppError` instead of raising
  it. The job succeeds, and the note is stored in the attempt's `error`
  column, so Operations shows why nobody was notified: `reminder.stale`
  or `notification.no_recipients`. The job's `last_error` stays empty.
- **Reading.** Every query names the user, because RLS only separates
  orgs. `read-all` takes `up_to`, the newest notification the caller has
  seen, so one created after the last poll is not marked read unseen. Older
  unread ones are included, also those past the newest 30. Reads are
  audited only when a row changed.
- **Delivery to the browser.** The bell polls every 30 seconds and on
  window focus. The list holds the newest 30; the unread count covers all.

## Rejected alternatives

- **WebSocket or server-sent events.** A held connection per user and
  fan-out from the worker to the API processes, to save at most 30 seconds
  on messages nobody waits for.
- **Cancelling the reminder job when the application moves.** The move
  would have to find and update queued jobs, and would wait on a job row
  that the worker holds.
- **Locking the application while reminding.** It closes the small race
  above, but a slow reminder would then block a move.
- **Ordering transitions by `at`.** Wrong under lock waits, as above.
- **Caching principals and invalidating across processes.** A missed or
  late invalidation silently extends access, and the lookup is only one
  query per job in a background worker.
- **Failing a job that has no recipient.** It would retry and dead-letter
  something no retry can fix.

## Consequences

- `notify_role` jobs queued before this change had no handler. The first
  worker that has one runs them all, so an existing database gets those
  notifications once, late.
- No seed pipeline uses `remind_after_days`, so reminders are covered by
  tests and do not appear in the demo.
- Notifications are never deleted and the API has no paging; both are fine
  at this volume and will need a retention rule later.
- Ids are ordered by insert, not by commit. If two jobs notify the same
  user at the same moment and the later id commits first, `read-all` can
  mark the other one read unseen. The window is one job transaction, and
  the row stays in the list, so this is accepted.
- Titles contain the candidate's name as it was when the job ran.
- A notification always needs an application. A later kind that is about
  something else stays hidden until the scope clause covers it.

## AI Assistance

- [x] AI was used to draft parts of this proposal.
- [ ] I validated assumptions, tradeoffs, and final recommendations.
