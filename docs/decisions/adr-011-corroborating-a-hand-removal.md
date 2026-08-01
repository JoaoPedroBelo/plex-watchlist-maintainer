# ADR-011: Corroborating a Hand-Removal Against the Verdict

> [!WARNING]
> **Superseded by [ADR-012](./adr-012-never-forget-silently.md).** The decision below was correct in
> principle and **never ran**: the caller never requested a verdict for the shows it applies to, so
> the branch was unreachable in production. ADR-012 fixes that, and reverses the no-verdict row of the
> table. Kept unedited as the record of the first attempt.

## Status

Superseded by [ADR-012](./adr-012-never-forget-silently.md) on 2026-08-01.

## Context

Rule 3 of [ADR-010](./adr-010-watchlist-as-output.md) says a show the user removed by hand is
forgotten permanently. The script cannot observe the removal itself — it only sees that a show it had
recorded as `in_watchlist` is no longer in the watchlist — so it has to infer intent from that
absence.

The implementation inferred it from the recorded status alone:

```python
if show.status == STATUS_IN_WATCHLIST:
    abandoned.append(guid)
```

**The recorded status is only true as of the pass that wrote it.** It says "when this show was last
seen, it was in the watchlist with something left to watch". The moment the user finishes the show,
that record is stale, and nothing rewrites it until the next pass notices and removes the show.

ADR-010 already listed the resulting hole among its consequences: marking a show watched at show level
makes Plex drop it from the watchlist by itself, which reads as a hand-removal. The consequence was
recorded and accepted, with "re-add it by hand" as the remedy.

It stopped being acceptable when it happened. On 2026-07-25 *Silo* was finished, left the watchlist
without the script's involvement, and was forgotten. Season 3 landed with an episode unwatched, and
the show could not come back — the state file no longer knew it existed. The loss is silent by
construction: the entry is deleted, so afterwards there is nothing to audit. It was found six days
later only because the user noticed the show missing.

Two properties made it worse than an ordinary bug:

- **It is irreversible.** `MAX_REMOVALS_PER_RUN` caps removals, but forgetting is not a removal and is
  not capped. There is no undo and nothing left to inspect.
- **It contradicted the stated invariant.** `CLAUDE.md` requires *both* conditions — the show was in
  the watchlist **and it had something left to watch**. The second was never checked. The code comment
  asserted it anyway.

## Decision

**A hand-removal must be corroborated by the verdict.** When a tracked show is absent from the
watchlist, the recorded status is no longer sufficient on its own:

| Recorded status | Verdict            | Conclusion                                       |
| --------------- | ------------------ | ------------------------------------------------ |
| `in_watchlist`  | nothing left       | Finished. Record as `removed_by_script`.         |
| `in_watchlist`  | something left     | Hand-removal. Forget it, as before.              |
| `in_watchlist`  | no verdict         | Hand-removal. Forget it, as before.              |

A finished show that is already out of the watchlist is **indistinguishable in outcome** from one this
script removed itself, so it is recorded as exactly that: `removed_by_script`, no watchlist write, and
eligible to return when it gains an episode. This is the `already_removed` bucket in `SyncPlan`.

The no-verdict row is deliberately unchanged. It was a considered decision, pinned by
`test_an_unjudged_show_absent_from_the_watchlist_is_still_abandoned`: failing to read the library says
nothing about what the user did, and the show is gone from the watchlist either way. Revisiting it is
a separate question from this one, and this ADR does not touch it.

The two cases are also separated in the log, because conflating them is what hid the defect for six
days. `dropped` counts shows forgotten forever; the new `left_finished` counts shows kept.

## Consequences

- **A show finished outside the script now comes back.** Marking a show watched at show level, or any
  other cause of Plex dropping a finished show, no longer costs the user that show. This closes the
  consequence ADR-010 recorded at its lines 116-118.
- **The summary line gained a field**, `left_finished`, between `dropped` and `duration`. Anything
  parsing that line positionally breaks; grep by key does not.
- **Rule 3 of ADR-010 stands, narrowed.** Hand-removals are still permanent. What changed is what
  counts as one — the inference now requires corroboration rather than assuming it.
- **The stale-status class of bug is not fully closed.** The verdict corroborates the *finished* case
  only. A show removed by hand while unjudgeable is still forgotten, by the decision above.
- **No migration.** Shows already forgotten are gone from the state file and cannot be recovered by
  code; they come back only when the user adds them to the watchlist again. *Silo* was re-added by
  hand on 2026-07-31.
