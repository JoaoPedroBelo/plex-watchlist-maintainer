# ADR-004: Matching Watchlist ↔ Library by GUID

## Status

Accepted.

## Context

Items returned by `account.watchlist()` live in Plex's *Discover* service and carry a global identity
(`plex://show/...`). A library item's `ratingKey` is local to the server and has no relationship to
that identity. To ask whether a show still has anything to watch, the **local** object is needed — so
the two have to be mapped.

The mapping has to be **exact**. Judging the wrong show is worse than judging none: it removes a
watchlist entry because of episodes somebody else watched, and there is no undo.

Alternatives considered:

- **Matching by title and year**: rejected, and explicitly forbidden. Titles and years are fuzzy
  (translations, subtitles, remakes, a different `titleSort`) and can return the wrong show. The
  decisive argument is that the cases where a title fallback would be needed are precisely those where
  the library uses a legacy or third-party metadata agent — and in those the watchlist does not bring
  server content at all. It is a fallback for an impossible scenario.
- **Downloading the whole library and comparing in memory**: rejected. It does O(library) work to
  answer O(watchlist) questions, and `plexapi` offers a server-side filter for exactly this.
  Downloading the library on every pass of an indefinitely running script is not acceptable.
- **`LibrarySection.getGuid(guid)`**, which is already restricted to one section: considered and
  rejected as the primary route. Internally it calls `self.search(guid=guid)`, but raises `NotFound`
  instead of returning an empty list, and for guids that are not `plex://` it makes two extra calls per
  section. It forces a loop over sections with exception handling where a single query suffices.
- **A GUID query through `plex.library.search()`, filtered by section afterwards**: chosen. It is the
  method `plexapi` documents itself: the `watchlist()` docstring says the returned objects come from
  Plex's online metadata and that, to get the corresponding item on a server, you should search by
  guid — with the example `plex.library.search(guid=item.guid, libtype=item.type)`.

One detail the original specification did not handle: `Library.search()` builds `/library/all`, which
is **global to the server** and walks every section. That collides with restricting the search to the
libraries configured in `TV_LIBRARY`. If the same show exists in two libraries and only one is
configured, the wrong one can come back.

## Decision

Matching is done with a **server-side GUID query**, filtered by section afterwards.

- The canonical call: `plex.library.search(guid=item.guid, libtype=item.type)`.
- Results are filtered by `librarySectionID in section_ids`, where `section_ids` is the set of
  `LibrarySection.key` values of the configured sections. That is the same idiom `plexapi` uses
  internally in `LibrarySection._validateItems` to check that an item belongs to a section.
- `TV_LIBRARY` accepts a **comma-separated list** (for example `"TV Shows,Anime"`, for anyone keeping
  anime in a separate library); names are compared trimmed and case-insensitively. When it is not set,
  every section of type `show` is autodetected.
- A name that does not exist is a **configuration error** (ERROR, notify, exit code 4): it is a typo
  and it has to be visible. Zero sections of type `show` during autodetection is equally a
  configuration error. Both are only classified as such **after** the connection to the server
  succeeded — an unreachable server is transient and never produces exit code 4. See
  [ADR-007](./adr-007-error-policy.md).
- If more than one library item matches the same GUID (genuine duplicates, in the same section or in
  different ones), pick the one with **more episodes**. This is normal on servers keeping separate HD,
  4K and Remux libraries, so it is logged at DEBUG — with one exception: if the copy picked has **less**
  watch progress than another candidate, that is a WARNING, because only then can the choice change the
  verdict and remove a show the user has not finished.
- Shows that do not match (not on the server yet) are normal: they get **no verdict**, and no verdict
  never causes a write. At DEBUG each show logs its title, GUID, match method and `ratingKey`.
- If **no** show matches and the watchlist is not empty, emit an explicit WARNING pointing at the likely
  cause (the library does not use the `Plex TV Series` agent) and write nothing. Without that warning
  the symptom would be a script that silently does nothing.
- **Fallback by external ids** (`tmdb://`, `tvdb://`, `imdb://`) is **out of scope**. It remains the
  natural extension if a real case appears, but it would be an almost dead, untested path: items from
  *Discover* have partial metadata and `item.guids` is usually empty until `item.reload()`, so the
  fallback would appear to find "no external ids" and never fire; and `search(guid="tmdb://123")` is not
  the same server-side filter as `search(guid="plex://show/...")`, so copying the primary call does not
  work. If it comes back into scope it needs a concrete call, validation against the local item's
  `guids`, and its own test.

This matching is reliable by construction because the project requires the `Plex TV Series` agent, and
it is that agent which makes local items share the global *Discover* GUID.

## Consequences

**Positive:**

- Matching is exact: either it is the same show, or it does not match. It is never the wrong show.
- One server-side query per show, without downloading the library.
- The `librarySectionID` filter closes the only scope leak in the documented call, without giving it up.
- Shows absent from the server degrade cleanly, and the pathological "nothing matched" case has a
  warning that points straight at the cause.
- Multiple libraries are supported with no extra code, which solves the real separate-anime case.

**Negative:**

- It depends on the `Plex TV Series` agent, which is a setting owned by the server **admin** and outside
  the user's control. Without it, the script has nothing to work with.
- `/library/all` is described in `plexapi`'s own docstring as "untested but seems to work" — this uses a
  path the library suggests avoiding in favour of per-section search, mitigated with a filter of our own.
- With no external-id fallback, a show whose local item carries a different GUID (a library migrated
  between agents, a bad manual match) simply never matches, and the user only finds out why with
  `LOG_LEVEL=DEBUG`.
- The number of calls grows linearly with the number of tracked shows on every pass, because matches are
  not cached. Measured on a 177-show state: 289 requests and about 41 seconds. That cost is what makes
  the between-passes watch check worth having — see [ADR-009](./adr-009-watch-check.md).
