# ADR-003: In-Place Reconciliation of the Playlist

> [!IMPORTANT]
> **Superseded by [ADR-010](./adr-010-watchlist-as-output.md).** There is no playlist any more, so there is nothing to reconcile in place.
>
> The text below is kept unchanged as the record of the v1 design. **It does not describe the
> current code.**

## Status

Superseded by [ADR-010](./adr-010-watchlist-as-output.md) on 2026-07-25.

## Context

The output of the script is a playlist with one episode per pending show. That set changes almost
every day: watching a single episode or the admin adding a new file is enough. The question is how to
apply the change.

The simplest way to guarantee the exact contents and order is to delete the playlist and create a new
one from the desired set. But recreating it assigns a new `ratingKey`: confirmed in `plexapi` 4.18.2,
`Playlist._create` does a `POST /playlists` and returns a new object, whereas `addItems` and
`removeItems` do `PUT`/`DELETE` on `{playlist.key}/items` and never rewrite the `ratingKey`. If the
user has the playlist pinned to the sidebar or the home screen, the pin points at the old object and
**breaks on every content change** — that is, almost every day. That is the scenario of acceptance
criterion 15 of the spec.

The alternatives considered were:

- **Delete and recreate on every change**: rejected. Simple and deterministic in contents and order,
  but it breaks the pin daily and makes the playlist useless as a shortcut — which is the only reason
  it exists. A tool that forces you to re-pin the shortcut every day is no use.
- **Recreate only when the set changes a lot** (a threshold heuristic): rejected. It keeps the problem
  for the cases that matter and adds an arbitrary criterion nobody can predict. Inconsistent
  behaviour is worse than limited behaviour.
- **Reconcile in place and always reorder with `moveItem`**: rejected for v1. It would solve the loss
  of control over ordering, but it would emit reordering writes on **every** iteration, even with the
  set unchanged, and acceptance criterion 6 (`no changes` and zero writes on the second run) would no
  longer be able to pass. It is recorded as a future alternative, with the caveat that any reordering
  has to be conditional on the set having changed.
- **Incremental in-place reconciliation with `addItems` / `removeItems`**: chosen.

## Decision

The playlist is reconciled **in place**. It is never deleted and recreated because of a content
change.

- The comparison is between **sets of `ratingKey`**: the desired one and the current one. If they
  match, log `no changes` and zero writes.
- The reconciliation step is the **ordered, mutually exclusive** chain of **§4, step 7** of the spec,
  and each branch ends the step. That is the canonical version; the summary below exists for reading,
  not for parallel maintenance: (a) resolve the existing playlist — 0 → `None`, 1 → use it, >1 →
  configuration error and touch none of them; if it exists and is *smart*, configuration error and do
  not touch it; (b) **if the iteration was PARTIAL, abort the reconciliation, WARNING, and leave the
  playlist exactly as it is** — this branch precedes all the others and exists precisely to protect
  the playlist; (c) if the desired set is empty, delete **only if deletion is authorised** (see
  below), otherwise WARNING with the reason and do not touch the playlist; (d) if the playlist does
  not exist and there are desired items, create it with the order from `ORDER`; (e) if the sets are
  equal, log `no changes` and zero writes; (f) otherwise, reconcile in place. Without this precedence,
  the case "desired set empty and playlist non-existent" falls into two branches at once and tries to
  delete a playlist that does not exist, raising `NotFound`.
- **Deletion is conditional.** Deleting is the only irreversible operation and branch (c) is never
  triggered by a single empty read: it requires a successful watchlist read, **and** (a genuinely
  empty watchlist **or** matched > 0 with nothing pending), **and** two consecutive iterations with an
  empty desired set (logging `empty playlist confirmed on the next iteration` on the first), **and**
  the first-adoption safeguard. All four conditions are in
  [ADR-007](./adr-007-error-policy.md) and in §4 of the spec. An implementation that deletes on the
  first empty iteration is the *bug* that v1.1 of the spec fixed.
- **The order of the writes is `removeItems` → `reload()` → `addItems` → `reload()` by default**, with
  one **mandatory exception**. The order is *load-bearing*, not incidental, and each of the two has
  its own risk:
  - removing first is safer on the client side, because `removeItems` resolves the `playlistItemID`
    from `playlist.items()`, and over the pre-mutation cache that resolution is reliable;
  - but in a **full replacement** of the set (every current item leaves and others come in, which
    happens when the user finishes several shows at once) removing first would leave the playlist
    transiently empty, and it is not verified whether the server tolerates playlists with zero items
    (spec, Appendix C). If it deletes them automatically, the following `addItems` fails and the pin
    breaks.

  Therefore: by default remove first; **when `to_remove` covers every current item and `to_add` is not
  empty, invert** to `addItems` → `reload()` → `removeItems` → `reload()`. The intermediate `reload()`
  is what makes the inversion safe, because it rebuilds the cache before `removeItems` resolves the
  `playlistItemID`s.
- The diff is computed **exactly once** from `playlist.items()`, and calling `playlist.reload()` after
  each mutation before any new read is mandatory: `items()` is a `cached_data_property` and neither
  `addItems` nor `removeItems` invalidates it. Without the `reload()` between the two mutations,
  `removeItems` resolves the `playlistItemID` over a stale cache and can raise a spurious `NotFound`.
  **It is not an optional optimisation: it is the condition that makes inverting the order safe.**
- `NotFound` on `removeItems` is treated as an **idempotent no-op**: it means the item is no longer
  there, which is the desired state. If the playlist has disappeared midway, log a WARNING and
  recreate it on the next iteration.
- Creation uses `Playlist.create(...)` without `smart=True`, whose default path sends an explicit
  `smart=0`. **Never create smart playlists** and never touch an existing smart playlist: `addItems`
  and `removeItems` raise `BadRequest` on the client side and the case is treated as a configuration
  error ([ADR-007](./adr-007-error-policy.md)).
- `Playlist.create` raises `BadRequest` with an empty list. The case "zero pending and playlist
  non-existent" is a silent no-op, not an error.
- Resolving the playlist by name uses the semantics of `plex.playlist(PLAYLIST_NAME)` — exact equality
  **without** case sensitivity — and never `plex.playlists(title=...)` on its own, which does partial
  matching on the server and would accidentally catch a playlist called "Old pending". In practice
  `plex.playlists(title=name, title__iexact=name)` is used, which is what `plexapi` does internally,
  because `plex.playlist()` returns only the **first** result and the goal here is precisely to count:
  if more than one playlist exists with the exact title, it is a configuration error and none of them
  is touched.
- Every write goes through a **single** reconciliation function, so that changing the destination is a
  local change — see [ADR-008](./adr-008-playlist-as-output.md).

## Consequences

**Positive:**

- The sidebar pin survives every content change. It is this decision that makes acceptance criterion
  15 pass.
- With the set unchanged there are **zero** writes, which makes the script cheap to run and the
  `no changes` line a reliable signal of stability (criterion 6).
- The writes are minimal and proportional to the real change: one watched episode produces one
  addition and one removal, not a rebuild of the list.
- Comparing sets of `ratingKey` is a trivial operation, with no heuristics and no ordering to consider.

**Negative:**

- **The final order of the items is not controlled.** The order from `ORDER` only applies at creation
  time; from then on new items go wherever the server puts them. The order is cosmetic and not worth
  the cost of recreating.
- **The playlist is deleted when there is nothing pending** (after two consecutive empty iterations
  and the remaining deletion conditions), and in that case the pin breaks. It is the only case where
  it breaks, it is rare, and it is unavoidable until it is confirmed that Plex keeps empty playlists.
  It is documented in the README for the user.
- The inversion rule for a full replacement is logic that only runs in a relatively rare case, so it
  is the easiest to have silent regressions in. It is covered by tests that assert the **order** of the
  calls, not just the final result.
- Reconciliation **is not atomic**: killing the container between the `addItems` and the `removeItems`
  leaves the playlist in an intermediate state. Convergence is guaranteed by the next iteration, which
  is exactly what criterion 17 validates — but until then the playlist may have one item too many.
- The obligation to `reload()` between mutations is a trap that is easy to lose in a refactor; it is
  recorded in `.claude/rules/plex-api.md` and in the `plexapi` patterns skill.
