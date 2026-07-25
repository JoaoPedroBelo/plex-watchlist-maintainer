# ADR-005: Choosing the Next Episode — On Deck Validated by Numbering

> [!IMPORTANT]
> **Superseded by [ADR-010](./adr-010-watchlist-as-output.md).** No episode is chosen any more. The only question asked of a show is whether anything is unwatched.
>
> The text below is kept unchanged as the record of the v1 design. **It does not describe the
> current code.**

## Status

Superseded by [ADR-010](./adr-010-watchlist-as-output.md) on 2026-07-25.

## Context

For every matched show, the script has to choose **one** episode: the one that represents the user's
point of progress in that show. It is the central product decision and the one the original spec
handled contradictorily.

The [spec, §5.1](../specs/spec-plex-pending.md) mandates using `show.onDeck()` — the On Deck episode
computed *by the server*, the same one the user sees in Continue Watching — and, as a fallback when it
returns `None`, the first element of `show.unwatched()` sorted by (season, episode). The stylistic
justification is strong: it eliminates the "highest-numbered watched episode" logic, which was the
most fragile part of the spec, and guarantees consistency with what Plex shows.

But §6 requires "never return an episode earlier than the last watched one", and two acceptance
criteria make that requirement concrete:

- **criterion 11** — a show where season 1 was skipped and season 2 was watched: it has to choose an
  episode from season 2, never from season 1. With the fallback as it was written, a sorted
  `unwatched()` returns S01E01 and the criterion fails.
- **criterion 16** — a show watched up to season 5, rewatching an episode from season 1: it has to
  keep pointing at season 5. Plex's On Deck is known to **go backwards** in this scenario (it is
  exactly the recurring complaint "On Deck went back to season 1"): the server returns the next
  episode of S1, `onDeck()` is not `None`, the fallback never runs, and the criterion fails even with
  the fallback corrected.

The alternatives considered were:

1. **`onDeck()` only, with no fallback** — rejected: the server's On Deck is subject to the
   admin-configured window in weeks (16 by default). Shows idle for more than four months fall outside
   the window and return `None`, which is precisely the original complaint that motivated this script.
   Without a fallback, the script does nothing better than the native Continue Watching. It also fails
   criterion 16 through the backwards jump described above.
2. **Sorted `unwatched()` only, with no notion of the last watched episode** — rejected: it fails
   criteria 11 and 16, because it always returns the first unwatched episode by numbering, regardless
   of where the user is.
3. **Sorting by view date** (`lastViewedAt` of the most recent episode) — rejected: it fails criterion
   16 by construction. Someone on season 5 who revisits an episode from season 1 would see the list
   start pointing at season 1, which is the behaviour being corrected.
4. **`onDeck()` as a suggestion validated by numbering, with a numbering-based fallback** — chosen.

The tiebreaker went in favour of the acceptance criteria: 11 and 16 are observable product
requirements and they override the stylistic preference of §5.1 not to write "last watched by
numbering" logic. The real cost of the decision: one extra call to `show.watched()` per show (~30
shows), which §10 already requires anyway for the DEBUG field "highest watched episode".

## Decision

The last watched episode by **numbering** is computed **always**, and the result of `onDeck()` becomes
a **validated suggestion**, not an authority.

1. `last_watched = max((e.seasonNumber, e.index))` over `show.watched()`, excluding season 0 if
   `INCLUDE_SPECIALS` is `false`. It may be `None` if nothing has been watched.
2. `episode = show.onDeck()`. It is accepted only if it passes two validations: not being from season
   0 when `INCLUDE_SPECIALS` is `false`, and its `(season, episode)` tuple being **strictly greater**
   than `last_watched`. If either fails, it is discarded and the numbering-based path is followed.
3. Numbering-based path: choose the first of `show.unwatched()`, sorted by `(season, episode)`, whose
   tuple is **strictly greater** than `last_watched`.
4. If `last_watched` is `None` (nothing watched), choose the first of a sorted `unwatched()`.
5. If there is no unwatched episode above `last_watched`, the show **does not enter** the playlist and
   the reason is logged at DEBUG: `no pending episodes above the last watched one`.

Implementation notes that are part of the decision:

- Use the **`seasonNumber`** property, never raw `parentIndex`: `parentIndex` is `None` when seasons
  are hidden on the show (`skipParent`), and comparing `None` with `int` inside `max()` or `sorted()`
  raises `TypeError`.
- Explicit sorting is **mandatory**: neither `watched()` nor `unwatched()` sorts its results — both
  delegate to `Show.episodes()`, which reads `/allLeaves` with no sort parameter. There is no
  contractual guarantee whatsoever about the order they arrive in.
- `unwatched()` filters by `viewCount=0` and `watched()` by `viewCount > 0`. An episode left halfway
  (`viewOffset > 0`, `viewCount == 0`) is in `unwatched()` and **not** in `watched()`, so
  `last_watched` never swallows an episode that is still pending. No extra logic is needed for
  `viewOffset`.
- **The numbering rule wins over the "half-watched episode".** A half-watched episode counts as
  pending and is the one chosen **provided** its numbering is above the last watched one; a
  half-watched episode below the watched maximum (for example, watched up to S05E10 with S02E05 left
  halfway) is ignored, and the reason is logged at DEBUG. Without this precedence declared, criteria 10
  and 16 come into direct conflict.
- The **reason for exclusion** at DEBUG is the most important field in the log: without it, "my show
  does not show up" forces you to read code.

## Consequences

**Positive:**

- Criteria 11 and 16 pass, and they pass by the same rule — a single invariant ("never below the
  watched maximum") explains both.
- The primary path is still the server's, so in the overwhelming majority of cases the choice
  coincides with Continue Watching, which is what the user expects to see.
- On Deck going backwards when old episodes are rewatched — the complaint that motivated the script —
  stops affecting the playlist.
- Shows outside the server's 16-week window get a correct choice again, which is the added value over
  the native Continue Watching.
- The rule is testable without a server: the algorithm operates over `(season, episode)` tuples and is
  validated with *stubs*.

**Negative:**

- Two extra calls per show (`watched()` and `unwatched()`) on every iteration, always — not just in the
  fallback. With ~30 shows that is acceptable, but it is three times the calls of the naive path.
- The choice may **diverge** from what Plex shows in Continue Watching. That is deliberate, but it is a
  possible surprise for the user and has to be documented in the README.
- A half-watched episode below the watched maximum never appears in the playlist. If the user wants to
  finish that rewatch, they have to find it through Continue Watching.
- Shows with irregular numbering on the server (double episodes, absolute anime numbering, badly named
  files) can produce a misleading `last_watched` and exclude legitimate episodes. The reason is left at
  DEBUG, but there is no automatic correction.
- The claim in §5.1 that "cases such as skipped seasons or rewatched shows become the server's problem"
  is false and was removed from the body of the revised spec.
