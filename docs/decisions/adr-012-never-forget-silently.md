# ADR-012: Never Forget Silently

## Status

Accepted. Supersedes [ADR-011](./adr-011-corroborating-a-hand-removal.md).

## Context

ADR-011 narrowed rule 3 of [ADR-010](./adr-010-watchlist-as-output.md): a show absent from the
watchlist is only a hand-removal if it still had something left to watch. **That change never ran.**

`run_once` built the set of shows to judge as the watchlist plus everything recorded as
`removed_by_script`. A show recorded as `in_watchlist` and missing from the watchlist was in neither
group, so it was never looked up. `plan_sync` reads verdicts out of a dict with `.get()`, and a key
that was never asked for is indistinguishable from a verdict of `None`. The new branch tested for
`pending is False`, which the pipeline could not produce for exactly the shows the branch existed to
save. The unit tests passed because they supplied `False` directly.

So the defect survived its own fix, and would have gone on doing so silently. That is the real lesson
here, and it generalises past this one bug:

- **An unasked question looks exactly like an unanswerable one.** Any rule keyed on a verdict is
  unreachable if the caller forgets to request that verdict, and nothing anywhere reports it.
- **Deleting the evidence removes the only way to notice.** The show was erased from the state file,
  so after the fact there was nothing to audit, no count, and no way to tell a correct call from a
  wrong one. It was found by a person noticing a missing show, six days later.
- **The inference can never be perfect.** The script cannot observe the user pressing Remove. It sees
  an absence and guesses at a cause. Any such guess will sometimes be wrong, so the guess must not be
  the last word.

Patching the inference again would leave that shape intact. The decision below attacks the
irreversibility instead, so that being wrong stops being fatal.

## Decision

Three changes, together.

**1. Every tracked show is judged.** The set of shows needing a verdict moves out of `run_once` and
into `sync.shows_needing_a_verdict`, where it is a decision with tests rather than four inline lines.
It returns the watchlist plus every tracked show, excluding only tombstones. The rule from ADR-011
now actually reaches the shows it was written for.

**2. A hand-removal is recorded, not erased.** A third status, `removed_by_user`, replaces deleting
the entry. What the user sees does not change: the show does not come back on its own, and rule 3
stands. What changes is that the call is written down with its date, so it can be audited and undone.
Tombstones are skipped when building the verdict set, so they cost nothing per pass and the state file
grows only by the shows the user actually removes.

**3. No verdict means no decision.** A tracked show that is out of the watchlist and cannot be judged
is *deferred*: the record is left exactly as it is and the question is asked again next pass. This
reverses the ADR-011 position, which forgot the show on the grounds that failing to read the library
says nothing about the user's intent. That reasoning is sound and is still not the point — the show is
already out of the watchlist, so deferring costs no write and delays nothing the user can see, while
guessing costs a show. The case resolves by itself as soon as a verdict exists.

The three outcomes are counted separately in the summary line — `dropped`, `left_finished`,
`deferred` — because a single number for "a show vanished" is what hid the original defect.

## Consequences

**Positive:**

- **No silent, irreversible loss remains.** Every decision is made on evidence, and every decision is
  recorded rather than erased. A wrong call is now visible in the state file and reversible.
- **The state file becomes an audit log** of what left the watchlist and when.
- **Verdict coverage is a tested property** rather than an implicit assumption of the caller.

**Negative:**

- **The state file grows** by one entry per hand-removal, permanently. Small, but unbounded over
  years, and nothing prunes it.
- **`tracked` in the summary now counts tombstones**, so it no longer equals the number of shows being
  watched for changes. `matched` is the figure to compare against `watchlist`.
- **A downgrade is now a breaking change.** A state file containing `removed_by_user` read by 1.1.0 or
  earlier raises `StateError` and stops the loop, because the status is not in its `VALID_STATUSES`.
  Rolling back means editing the state file by hand.
- **One extra GUID lookup per pass** for each show that has left the watchlist but is not yet
  resolved. In steady state that is zero or one; a show only stays in that limbo while it has no
  verdict.
- **Shows forgotten before this version are still gone.** Deletion left nothing to migrate from. They
  come back only by being added to the watchlist again.
