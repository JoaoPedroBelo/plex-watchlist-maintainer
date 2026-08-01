# ADR-013: Movies Are Watchlist Items Too

## Status

Accepted. Extends [ADR-010](./adr-010-watchlist-as-output.md) and
[ADR-004](./adr-004-matching-by-guid.md); neither is superseded.

## Context

A Plex watchlist holds movies and shows. This program only ever saw the shows.

`read_watchlist` asked for `account.watchlist(libtype="show")`, so every movie on the watchlist was
invisible to the script: never judged, never removed, never recorded. The watchlist was supposed to
be a list of what is left to watch, and instead it accumulated films the user had already seen —
silently, because nothing in the logs or the summary line mentions an item the script never read.

The rest of the code carried the same assumption. `resolve_sections` rejected a server with no TV
library as a configuration error. `match_show` hard-coded `libtype="show"`. The verdict came from
`leafCount` / `viewedLeafCount`, which a movie does not have. The state file spoke of `series`.

None of that is deep. The decision below is mostly about what *not* to change.

### The tempting special case

A movie is not a show in one respect that matters: **it cannot gain anything to watch.** A show that
gains an episode goes back in the watchlist — rule 2 of ADR-010, and the entire reason persistent
state exists. A watched movie is finished forever.

That invites a movie-only status: mark it watched, stop looking it up, save a GUID lookup per pass
for the rest of time. With roughly a hundred films tracked and a pass that already costs one lookup
per tracked item, that is not a rounding error — it is close to doubling the cost of every pass.

It was rejected anyway, for two reasons.

**The premise is wrong.** `isPlayed` is `viewCount > 0` (`mixins/played_unplayed.py:5-7`), and
`viewCount` goes back to zero when the user marks a film unplayed — which is exactly the gesture
someone makes when they intend to watch it again. A movie *can* regain something to watch. Treating
it as permanently finished would make that gesture do nothing, and the failure would be silent in
the same way this whole ADR is about.

**Uniformity is the cheaper invariant.** Every rule in `sync.py` — the removal brake, the tombstone,
`deferred`, "no verdict means no decision" — is written against a GUID and a `bool | None`. A
movie-only status is a second code path through all of them, and every one of those rules exists
because a previous version got a data-loss decision wrong. A special case is not worth a second set
of edges through the part of the program that can destroy the user's list.

## Decision

**Movies are watchlist items, judged and decided exactly like shows.** The domain noun changes from
"show" to "item"; nothing else about the decision changes.

**1. Read the whole watchlist.** Drop `libtype="show"`. `MyPlexAccount.watchlist` only sends a `type`
parameter when `libtype` is truthy (`myplex.py:961-962`), so omitting it returns Movies and Shows in
one request (`myplex.py:925`). Pagination is unaffected, and `maxresults` is still never passed.

**2. Two library types, either of which may be absent.** `MOVIE_LIBRARY` joins `TV_LIBRARY`, with the
same semantics: a comma-separated list of section titles, empty meaning every section of that type.
Having no TV library stops being a configuration error — having *neither* is. Sections are resolved
per type and the `librarySectionID` filter is applied against the set for the item's own type, so a
movie can never be satisfied by a hit in a TV section.

**3. Match with the item's own libtype.** `match_item` passes `libtype=item.type`, which is what
plexapi's own documentation recommends for this exact case (`myplex.py:949`). `Video._loadData` sets
`self.type` from the payload (`video.py:61`), so Discover items and library items both carry it.

**4. The verdict, per type.** A show is judged as before. A movie has something left to watch when
`isPlayed` is false — `viewCount > 0`, already on the search result, so no extra request.
`INCLUDE_SPECIALS` has nothing to say about a movie and is not consulted.

**5. The state remembers the type.** A tracked item that has left the watchlist has no Discover
object left, so the type has to come from somewhere to scope its lookup. `ItemState` gains a `type`
field defaulting to `show`, which is correct for every entry written before this version.

**6. The state file's top-level key becomes `items`.** `series` is still read, the way the Portuguese
status names still are, and is rewritten on the next successful save.

**7. `sync.py` does not change.** `ShowState` becomes `ItemState` and `shows_needing_a_verdict`
becomes `items_needing_a_verdict`, and that is the whole diff: renames plus the `type` field. No
branch in the decision logic asks what kind of thing it is deciding about.

## Consequences

**Positive:**

- **The watchlist finally means what it claims to.** A film that has been watched leaves it.
- **One code path.** Every data-loss rule proven for shows applies to movies without being re-proven,
  because there is no second path for it to be wrong on.
- **A film marked unplayed comes back**, for free, through rule 2 — the same mechanism as a new
  episode.
- **A server with only films is now a valid configuration.**

**Negative:**

- **A pass costs roughly twice as much.** Every tracked item is one GUID lookup, and the tracked set
  roughly doubles. A measured 177-show pass was 289 requests and ~41 s; expect something near double
  that. `SLOW_ITERATION_SECONDS_PER_ITEM` scales with matched items, so the slow-iteration warning
  does not start crying wolf, but the wall-clock cost is real and it is the price of item 7.
- **Films already watched leave the watchlist on the first pass after upgrading.** This is the
  intended behaviour and it is also a large one-off removal, so it will hit `MAX_REMOVALS_PER_RUN`
  and refuse to write. That is the brake doing its job. Run once with `DRY_RUN=true`, read the list,
  then raise the limit deliberately for one pass.
- **Re-adding a film you have already seen removes it again next pass.** Identical to re-adding a
  finished show today. Marking it unplayed is the gesture that works.
- **A downgrade is a breaking change**, again. A state file with `items` at the top level is read by
  1.2.0 and earlier as "not in the expected format" and raises `StateError`.
