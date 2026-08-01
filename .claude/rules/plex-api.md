---
globs: **/*.py
---

# Plex API rules (python-plexapi 4.18.2)

These are the domain invariants. Violating any of them destroys the user's data — the watchlist is
this program's output, and there is no undo and no automatic backup.

> **The watchlist is written to.** The v1 design kept it read-only with the output in a separate
> playlist; that was replaced. See
> [ADR-010](../../docs/decisions/adr-010-watchlist-as-output.md). There is no playlist code, no
> `addItems`/`removeItems`, no smart-playlist check and no episode selection. If you find a document
> describing any of that, it is superseded.

- **Read the watchlist with `account.watchlist()`, passing neither `libtype` nor `maxresults`.**
  `watchlist` only sends a `type` parameter when `libtype` is truthy (`myplex.py:961-962`), so omitting
  it returns Movies *and* Shows (`myplex.py:925`) — passing `libtype="show"` is what made every film on
  the watchlist invisible ([ADR-013](../../docs/decisions/adr-013-movies-are-watchlist-items-too.md)).
  `maxresults` is the only way to truncate the list by accident (`base.py:341-342`). Pagination is
  internal and transparent (100 items per request).
- **Write with `account.addToWatchlist(item)` / `account.removeFromWatchlist(item)`, one item at a
  time.** Both are idempotent in effect: adding a show already present and removing one already gone
  raise `BadRequest`, which means the desired state already holds. Catch it and log at DEBUG.
- **Match by exact GUID only**, with `plex.library.search(guid=item.guid, libtype=item.type)`, then
  **filter by `librarySectionID`** against the sections configured for *that item type* (`TV_LIBRARY`
  for shows, `MOVIE_LIBRARY` for movies). `Library.search` walks `/library/all`, which is
  server-global (`library.py:162-179`) — without the filter an item that exists in two libraries can
  come from the wrong one, and sharing one set of ids across both types lets a movie be satisfied by a
  TV section. `item.type` comes straight from the payload (`video.py:61`).
- **Never match by title.** Titles collide, have regional variants and get reordered. The GUID is the
  only stable key. Judging the wrong item is how a watchlist entry gets removed for something someone
  else watched.
- **The verdict is "is anything unwatched", not "which episode is next".** For a show, use `leafCount`
  and `viewedLeafCount`, counters the server keeps on the show itself, so it costs no extra request.
- **A movie is judged by `isPlayed`**, which is `viewCount > 0` (`mixins/played_unplayed.py:5-7`) and
  already on the search result. It has no `leafCount`, so any tiebreak or log line reading that
  attribute needs a movie branch. `INCLUDE_SPECIALS` is about season 0 and never applies to a movie.
- **With specials excluded the counters cannot be trusted** — they include season 0, so a show whose
  only unwatched episode is a special would look unfinished. In that case read `show.unwatched()` and
  filter `seasonNumber != 0`.
- **Use `ep.seasonNumber`, never raw `ep.parentIndex`** — `parentIndex` is `None` when seasons are
  hidden on the show (`video.py:1178-1185`), and comparing `None` with `int` raises `TypeError`.
- **Neither `watched()` nor `unwatched()` sorts.** Both delegate to `episodes()` over `/allLeaves`
  with no `sort` (`video.py:739-741`). If order matters, sort explicitly.
- **An item that does not match is normal**, not an error: it is simply not on the server, or its
  library type is not configured. It gets no verdict, and **no verdict never causes a write.**
- **A read failure never removes anything.** If an item fails evaluation after retries, abandon the
  whole plan with a WARNING and leave the watchlist untouched.
- **`Unauthorized` before `BadRequest` in `except` clauses** — `Unauthorized` is a subclass of
  `BadRequest` (`exceptions.py:26`). Inverted, the order swallows every authentication error and
  destroys the error policy. `TwoFactorRequired` descends from `Unauthorized` (desired).
  **`NotFound` does not descend from `BadRequest`** and needs its own clause.
- **`isPlayed`, not `isWatched`** — `isPlayed` is the canonical name. (`isWatched` exists as an alias
  in `mixins/played_unplayed.py:23-26`; the preference is stylistic, not because it was removed.)
- **Retries: 3 attempts with 5/15/45 s backoff** on every idempotent read (connection, watchlist,
  GUID lookup, `unwatched`). Watchlist writes are wrapped individually and are safe to retry because
  they are idempotent.
- **The wait after a 401 is its own constant** (`AUTH_BACKOFF_SECONDS = 6 * 60 * 60`), independent of
  `INTERVAL_MINUTES`, even though the default happens to coincide.
- **Every iteration redoes everything.** No caching of `MyPlexAccount` / `PlexServer` / `Show` /
  `Movie` objects between iterations: `viewCount`, `viewedLeafCount` and `isPlayed` would be frozen at
  fetch time.
  Only the HTTP session and the auth notification flag survive.
- **The watch check between passes is deliberately not retried** and never fatal. It is an
  optimisation: if it fails, the loop falls back to waiting out `INTERVAL_MINUTES`. See
  [ADR-009](../../docs/decisions/adr-009-watch-check.md).
- **Verify before asserting** — any new claim about `plexapi` behaviour goes through the
  `plexapi-verifier` agent and cites `file:line`. The original spec contained wrong claims about this
  API more than once.
