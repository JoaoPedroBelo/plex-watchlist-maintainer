# ADR-010: The Watchlist Is the Output

## Status

Accepted. Supersedes [ADR-001](./adr-001-watchlist-somente-leitura.md),
[ADR-002](./adr-002-script-stateless.md), [ADR-003](./adr-003-reconciliacao-in-loco.md),
[ADR-005](./adr-005-escolha-do-episodio.md) and [ADR-008](./adr-008-destino-playlist-vs-lists.md).

## Context

Version 1 kept the watchlist strictly read-only and maintained a separate playlist holding the next
unwatched episode of every show on it. ADR-001 made that call, and it was the right call given what
it knew. Two things about it did not survive contact with daily use.

**The watchlist still had to be curated by hand.** ADR-001 listed this as an accepted negative: "the
watchlist accumulates finished shows. Nothing removes them automatically, and the user has to clean
them up by hand". In practice that is the whole problem. A watchlist of 177 shows where 133 are
finished is not a list anyone reads — and the user's only gesture, the one the design was built
around, was buried under it.

**The playlist was the wrong object.** A playlist of next-unwatched-episodes is a reimplementation
of Continue Watching, which is what the project set out to work around rather than to rebuild. It
also meant a second object with its own reconciliation rules, its own failure modes, and a
`ratingKey` that must never change or the user's sidebar pin breaks (ADR-003). All of that
complexity existed to avoid writing to the watchlist.

The reason ADR-001 refused to write to the watchlist is the real question, and it was a good one:

> If the script removes shows, it becomes impossible to distinguish "the user removed it because
> they gave up" from "the script removed it because there was nothing pending".

ADR-001 considered only heuristics as the answer — removal dates, removal counts — and rejected them
correctly, because they fail on ordinary cases: finishing a show and abandoning it in the same
minute, interrupted binges, episodes the admin adds days late.

What ADR-001 did not consider is that the ambiguity disappears entirely if the script **records what
it removed**. That is not a heuristic and not an inference of intent. It is a fact the script knows
at the moment it acts, written down. It does require persistent state, which ADR-002 forbade — so
that decision had to go too.

Alternatives considered:

- **Keep the playlist and additionally prune the watchlist**: rejected. Two written objects, twice
  the failure surface, and the playlist still duplicates Continue Watching.
- **Write to the watchlist with no state, using a marker** (a Plex label, a collection, a rating):
  rejected. Labels and collections on a shared server are server-wide, not per-user, and this user
  is not the admin (the same reason ADR-001 rejected collections as an input). Ratings are user data
  and would be visible, destructive noise.
- **Write to the watchlist, recording removals in a state file**: chosen.

## Decision

The watchlist is both the input and the **output**. Three rules define everything:

1. A show with nothing left to watch comes **out** of the watchlist.
2. A show that gains something to watch goes **back in**.
3. A show the user removed by hand is **forgotten**, and never returns until the user adds it again.

Rule 3 is what the state file buys, and rule 2 is why the state file must exist at all: to put a
show back, the script has to keep evaluating shows that are no longer in the watchlist, so the
watchlist cannot be the record of what to track.

- State lives in one JSON file at `STATE_PATH` (`/data/state.json`), keyed by Discover GUID, with a
  status per show: `in_watchlist` or `removed_by_script`. It is written atomically, via a temporary
  file and a rename, because a half-written state file reads back as corrupt and stops the loop.
- A corrupt state file **raises** rather than starting empty. Starting empty would silently reclassify
  every script-removed show as a hand-removal, and those shows would never come back.
- The decision itself is pure and lives in `sync.py`: it takes the watchlist, a verdict per GUID and
  the current state, and returns a plan. It performs no I/O, so every rule above is tested against
  plain data structures with no Plex server involved.
- "Does this show have anything left to watch?" is answered from `leafCount` / `viewedLeafCount`,
  counters the server already keeps on the show, so it costs no extra request. With specials
  excluded those counters cannot be trusted (they include season 0) and the episodes are read.
- There is **no episode selection any more**. The question is no longer "which episode comes next"
  but "is anything unwatched", which is why [ADR-005](./adr-005-escolha-do-episodio.md) is
  superseded rather than amended.
- Writes are per show and idempotent by nature: adding a show already present and removing one
  already gone both answer `BadRequest`, which means the desired state already holds.

Because the output is now the user's own curated list, three guards are not optional:

- **No verdict, no write.** A show that cannot be evaluated — not on the server, or a failed read —
  maps to `None`, and `None` never causes a removal.
- **A partial failure abandons the whole plan.** If any show fails to be evaluated after retries,
  the iteration raises and nothing is written. A read failure must never cause a removal.
- **A brake on removals.** `MAX_REMOVALS_PER_RUN` (default 25) caps how many shows one pass may
  remove, and a plan that would remove *every* show in the watchlist is refused outright regardless
  of that setting.

## Consequences

**Positive:**

- The watchlist now means one thing: there is something here to watch. That is the product the
  project was trying to build, and it needs no second object to express it.
- The playlist, its in-place reconciliation, its `ratingKey` fragility, its smart-playlist and
  homonym checks, and the entire next-episode selection all disappear. A large amount of the most
  delicate code in v1 is simply gone.
- "Gave up" versus "finished" is settled by a record instead of a heuristic, so it is correct rather
  than usually correct.
- The user's only gesture is still the watchlist, and now it also reflects reality without curation.

**Negative:**

- **The script writes to the user's curated list.** A bug here destroys data that took years to
  accumulate. This is a genuinely worse failure mode than v1 had, and it is why the brake, the
  dry-run mode and the no-verdict-no-write rule exist.
- **There is no automatic backup.** The brake and `DRY_RUN` are the only safety net. Anyone running
  this for the first time should export their watchlist by hand first.
- **The state file is load-bearing.** It is not a cache. Lose it and every show the script removed is
  indistinguishable from a hand-removal, so those shows never come back. It needs a volume, which
  means the project is no longer stateless and no longer trivially portable.
- **`Sync Watch State and Ratings` now matters.** ADR-001 could be indifferent to it precisely
  because it never wrote. Now the script removes shows based on watch state, so if watch state does
  not sync, it removes the wrong things.
- Marking a show as watched manually at show level removes it from the watchlist as a side effect of
  Plex's own behaviour. Under rule 3 that reads as a hand-removal, so the show is dropped and will
  not return on its own.
- The summary line reports the size of the plan, not confirmed writes, and a removal that fails with
  `BadRequest` is logged at DEBUG. A failed removal is therefore indistinguishable from a successful
  one at `LOG_LEVEL=INFO`.
