# ADR-001: The Plex Watchlist as a Read-Only Input

> [!IMPORTANT]
> **Superseded by [ADR-010](./adr-010-watchlist-as-output.md).** The watchlist is no longer read-only: it is now the output. The ambiguity this ADR could not solve is settled by recording every removal in a state file.
>
> The text below is kept unchanged as the record of the v1 design. **It does not describe the
> current code.**

## Status

Superseded by [ADR-010](./adr-010-watchlist-as-output.md) on 2026-07-25.

## Context

The script has to know which shows the user follows at any given moment. The product requirement is
rigid and comes from the [spec, §1](../specs/spec-plex-pending.md): the user never edits configuration
files to manage shows, and the only gesture available is adding to or removing from the Plex
watchlist. Adding means "I am following this"; removing means "I have stopped following this, for
good".

The problem is deciding whether the script may also **write** to that same list. At first glance it
is tempting: a show with no pending episodes would leave the watchlist and come back when a new
episode arrived, and the watchlist would become both input and output, with no playlist at all.

The alternatives considered were:

- **Writing to the watchlist with a date-and-removal-count heuristic**: rejected. If the script
  removes shows, it becomes impossible to tell "the user removed it because they gave up" from "the
  script removed it because there was nothing pending". That ambiguity has no reliable solution —
  only heuristics based on removal date and removal count, which fail in real and frequent cases:
  finishing a show and giving up on it in the same minute, binges interrupted halfway, episodes the
  admin adds to the server days late. A wrong heuristic here deletes shows the user wanted to follow,
  silently, with no way to recover them. It is also exactly the kind of intent inference that spec
  §11 forbids.
- **A followed-shows file in the repository or on a volume** (`SHOWS=...`): rejected. It forces the
  user to edit configuration and restart the container to follow a new show, which contradicts the
  central requirement of §1. It duplicates a list that already exists in Plex and that goes out of
  sync immediately. It introduces persistent domain state, forbidden by
  [ADR-002](./adr-002-stateless-script.md).
- **Server collections as the input**: rejected. Collections in Plex are per **server**, not per
  user — changing them would change the library for every member. On top of that, the user of this
  project is not the server admin and cannot create them. Playlists, by contrast, are per user (spec,
  Appendix C).
- **A read-only watchlist, with the output in a separate playlist**: chosen.

## Decision

The Plex watchlist is the **only input** to the system and is **read-only**. The script never writes
to it, under any circumstances.

- Reading is done with `account.watchlist(libtype="show")`, without passing `maxresults` — `plexapi`
  already paginates internally until the results are exhausted, and `maxresults` is the only way to
  truncate the list by accident.
- Input and output live in distinct objects: the watchlist comes in, the `PLAYLIST_NAME` playlist
  goes out. The choice of that output destination is recorded in
  [ADR-008](./adr-008-playlist-as-output.md) and the mechanics of the write in
  [ADR-003](./adr-003-in-place-reconciliation.md).
- If reading the watchlist fails, the iteration is abandoned and the playlist is **left untouched**
  (see [ADR-007](./adr-007-error-policy.md)). An out-of-date playlist is acceptable; a playlist
  destroyed by a `timeout` is not.
- The script is indifferent to the server's `Sync Watch State and Ratings` setting, precisely because
  it never writes to the watchlist. If Plex removes something of its own accord, the script stops
  showing it and the user adds it back; no corruption is possible.
- Watchlist shows that do not exist in the library are normal and expected: log INFO, never ERROR.
- Reading the watchlist is the only operation that goes through Plex's *Discover* service, which is
  not publicly documented. Because it is read-only, the worst case is the script stopping updating
  and warning about it.

## Consequences

**Positive:**

- The "I gave up" vs "I finished it" ambiguity disappears by construction, with no heuristics and no
  state.
- The user's only gesture remains the watchlist, exactly as §1 requires.
- No failure of the script can destroy the list of followed shows, because the script has no write
  permission over it in its own logic.
- The fragile point of the design (the undocumented *Discover* endpoint) is confined to an idempotent
  read, whose failure has defined and harmless handling.
- It makes the behaviour predictable for the user: what they put in the watchlist stays there until
  they take it out.

**Negative:**

- The watchlist accumulates finished shows. Nothing removes them automatically, and the user has to
  clean them out by hand if they want a short list — the script merely stops showing them in the
  playlist.
- Marking a show as watched **by hand** at show level removes it from the watchlist (user report, not
  Plex documentation; see spec, Appendix C). In that case the show leaves the playlist and the user
  has to add it back. That is a Plex limitation, not a limitation of the script.
- There is now a second object to maintain (the output playlist), with its own reconciliation rules,
  instead of a single list serving as both input and output.
- The watchlist lives on `plex.tv` and requires an account token; the library and the playlist live
  on the server. That is two different authentication surfaces in a single script.
