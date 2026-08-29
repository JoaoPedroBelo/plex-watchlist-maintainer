# ADR-016: Record the Confirmed Watchlist, Not the Intended One

## Status

Accepted. Refines [ADR-012](./adr-012-never-forget-silently.md) (never forget silently) and
the hand-removal inference of [ADR-011](./adr-011-corroborating-a-hand-removal.md). Neither is
superseded: a hand-removal is still a tombstone, and no verdict still decides nothing. This
ADR fixes the premise both rely on — that the recorded state reflects what is actually on the
watchlist.

## Context

The state file records, per item, whether it is on the watchlist (`in_watchlist`), removed by
the script (`removed_by_script`, eligible to return), or removed by the user
(`removed_by_user`, a tombstone that never returns). Those records drive every decision in
`plan_sync`. In particular, the hand-removal inference is:

> an item recorded `in_watchlist`, now absent from the watchlist, with something still to
> watch, can only have been removed by the user — so tombstone it.

`apply_plan` wrote those records from the *plan*, not from what the writes actually did. But
the writes are not guaranteed to land:

- `addToWatchlist` / `removeFromWatchlist` swallow `BadRequest` as "the desired state already
  holds" (idempotency). A `BadRequest` raised for any *other* reason — a transient 400, a 504
  from `discover.provider.plex.tv` (observed), an item Discover would not add — is
  indistinguishable and is also swallowed.
- So a re-add could be logged as `+ ... (something to watch again)` and recorded
  `in_watchlist`, while the item never actually reached the watchlist.

The next pass then sees that item recorded `in_watchlist` but absent, with something to watch,
and the inference fires: it tombstones the item as a hand-removal. The item never returns.

This happened in production to *Silo*. The [ADR-015](./adr-015-follow-the-most-watched-duplicate.md)
oscillation churned re-adds every week; one of them did not land; the recorded `in_watchlist`
was false; and on 2026-08-25 the pass wrote `~ Silo removed by hand` and a `removed_by_user`
tombstone for a show the user never removed. The counters were correct, the verdict was
correct — the state lied about membership.

CLAUDE.md already warns that "the summary reports the plan, not confirmed writes… to verify a
write actually landed, read the watchlist back." The code did not do that when recording
state.

## Decision

**After performing watchlist writes, re-read the watchlist and record state from the confirmed
membership, not from the intended plan.**

- `run_once`, when it wrote anything (`to_remove` or `to_readd`), re-reads the watchlist and
  passes the confirmed set of GUIDs to `apply_plan`. If that re-read fails, it logs a WARNING
  and falls back to recording the intended outcome (the pre-existing behaviour) — a degraded
  but no-worse case.
- `apply_plan` gains an optional `confirmed` set. When present, reality decides the status:
  - an item actually on the watchlist is `in_watchlist`, whatever bucket it came from —
    including an `abandoned` (tombstone) candidate, which is therefore never tombstoned while
    it is genuinely present;
  - an intended add or keep that is **not** confirmed present is recorded
    `removed_by_script`, not `in_watchlist`, so it is retried next pass instead of becoming a
    false `in_watchlist` that a later pass mistakes for a hand-removal;
  - an intended removal that is still present is recorded `in_watchlist`, so the removal is
    retried;
  - only an item confirmed **absent** that the plan attributed to the user becomes a
    `removed_by_user` tombstone.

The tombstone inference is unchanged in intent; it now runs on confirmed membership, so the
one input it cannot afford to get wrong is no longer taken on trust.

## Consequences

**Positive:**

- **A write that does not land no longer corrupts the state.** A failed re-add stays
  `removed_by_script` and is retried, instead of becoming a false `in_watchlist` that gets
  tombstoned later. The *Silo* data-loss chain is broken at its root.
- **An item is never tombstoned while it is actually on the watchlist.**
- **The state file means what it says** — recorded membership matches real membership as of
  the end of each pass.

**Negative:**

- **One extra watchlist read per pass that writes.** Cheap (one request, only when something
  changed), and the write pass is already the expensive one.
- **A confirm-read failure falls back to trusting intent**, so the old failure mode is still
  reachable on a pass where the writes happen but the confirming read then fails. It is much
  narrower than before (both must happen in the same pass) and is logged.
- **Eventual consistency could momentarily under-report.** If Discover has not yet reflected a
  just-completed add when the confirm read runs, the item is recorded `removed_by_script` and
  re-added next pass — a harmless retry, never a tombstone.
