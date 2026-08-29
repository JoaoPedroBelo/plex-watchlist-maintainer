# ADR-015: Follow the Most-Watched Copy of a Duplicated Item

## Status

Accepted. Refines [ADR-004](./adr-004-matching-by-guid.md) (matching by GUID); does not
supersede it — the GUID lookup and the `librarySectionID` filter are unchanged. This ADR
only decides which copy wins when the lookup returns more than one.

## Context

A show or movie can exist in more than one configured library — separate HD, 4K and Remux
sections are common. `match_item` filters the GUID lookup down to the configured sections of
the item's type and, when several remain, has to pick one to judge.

The original rule picked `max(candidates, key=_episode_count)` — the copy with the most
episodes (`leafCount`) — and only logged a `WARNING` when the picked copy carried *less*
watch progress than another copy. Its stated assumption (ADR-004 and the docstring) was that
"Plex syncs watch state by GUID across libraries, so the copies normally agree and the choice
cannot change the outcome."

That assumption is false in production. Observed with the show *Silo*, present in both
`TV Shows` (ratingKey 2025978, section 3) and `TV Shows Remux` (ratingKey 2027140, section 7)
with **diverging** watch progress: the copies do not agree, and `max(_episode_count)` has two
further problems:

- **It ignores where the user actually watched.** The user's progress lives on one copy; the
  copy with more episodes is not necessarily that one. Judging the wrong copy produces a
  wrong verdict.
- **`max` on a tie is not deterministic across passes.** When the episode counts are equal
  (the common case once both libraries hold the full run), the winner depends on the search
  result order, which is not stable. So the verdict flips pass to pass.

The production logs show exactly this: *Silo* cycling weekly — `+ Silo (something to watch
again)` then, days later, `~ Silo left the watchlist already finished` — as the picked copy
alternated between one that looked finished and one that looked pending. That churn is what
set up the data-loss described in [ADR-016](./adr-016-confirm-watchlist-writes.md): a re-add
that did not land, later read as a hand-removal and tombstoned.

## Decision

**When the lookup returns more than one copy, follow the one with the most watch progress,
deterministically.**

```python
chosen = max(candidates, key=lambda c: (_watched_count(c), -c.ratingKey))
```

- `_watched_count` (`viewedLeafCount` for a show, `viewCount` for a movie) is the best proxy
  for the copy the user actually watches, so the verdict tracks their real state instead of
  an arbitrary library.
- The `-ratingKey` tie-break makes the choice stable across passes when progress is equal
  (both copies agree, so the choice is harmless — it just must not oscillate).

Logging: a divergence in watch progress among the copies is a `WARNING` that names the
followed copy and states the others lag (it flags a genuine library inconsistency the user
may want to resolve). When the copies agree it is a `DEBUG` line. Both still list every
ratingKey and section, so "why that copy?" stays answerable from one log line.

The `max(_episode_count)` selection and the old "picked the lesser copy" warning are gone:
the choice can no longer be the lesser copy, because the most-watched copy is exactly what is
chosen.

## Consequences

**Positive:**

- **The verdict follows the user's real progress**, not whichever library happened to sort
  first, so a duplicated item is judged correctly.
- **The choice is stable across passes.** The weekly add/remove churn on duplicated items
  stops, which removes the precondition for the ADR-016 data-loss chain.
- **Diverging libraries are surfaced** as a WARNING the user can act on.

**Negative:**

- **A copy with new episodes the user has not started can be masked** if another copy carries
  more total watch progress (e.g. the user finished copy A, copy B just gained a new season
  they have not touched). This is the deliberate trade: follow where they watch. It is rarer
  than the oscillation it removes, and surfaces as the divergence WARNING.
- **The tie-break is arbitrary** (lowest ratingKey). It is chosen for stability, not meaning;
  when progress is equal the copies agree, so it changes nothing the user can see.
