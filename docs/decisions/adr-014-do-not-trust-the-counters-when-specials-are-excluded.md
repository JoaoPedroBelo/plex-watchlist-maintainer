# ADR-014: Do Not Trust the Counters When Specials Are Excluded

## Status

Accepted.

## Context

The show verdict — "does this show have anything left to watch?" — was computed in
`item_has_pending` (`main.py`). With `INCLUDE_SPECIALS=false` (the default), the code read the
show's aggregate counters and took a shortcut:

```python
if include_specials:
    return viewed < leaf
if viewed >= leaf:  # the shortcut
    return False
unwatched = with_retries(lambda: found.unwatched(), ...)
return any(getattr(ep, "seasonNumber", None) != SEASON_SPECIALS for ep in unwatched)
```

`leafCount` and `viewedLeafCount` are values the Plex server keeps on the show itself, so reading them
costs no extra request. The episode walk (`found.unwatched()`, one request against `/allLeaves`) was
done only when the counters said something was unwatched (`viewed < leaf`), to strip season 0 back out
— because the counters include season 0 and a show whose only unwatched episode is a special must
count as finished when specials are excluded.

The premise of that whole branch is stated in the docstring and in `.claude/rules/plex-api.md`: **with
specials excluded, the counters cannot be trusted**, because they include season 0. But the code only
acted on that premise in one direction. It distrusted `viewed < leaf` (and re-checked the episodes),
while fully trusting `viewed >= leaf` to mean "finished" and returning without ever reading an episode.

That asymmetry is a real defect, observed in production. A user reported a show missing from the
watchlist while its most recent, non-special episode was unwatched. The server's counters read
`viewed >= leaf` even though a regular episode was genuinely unseen — the aggregate counters had
drifted out of step with the actual episode files. The shortcut returned `False`, and:

- a show still in the watchlist is removed (rule 1 of [ADR-010](./adr-010-watchlist-as-output.md)), or
- a show recorded as `removed_by_script` is never brought back by the new episode (the re-add path).

Either way the user loses a show that has something to watch — the exact failure this program exists to
prevent. It is silent: the summary and DEBUG lines report "all watched", the same as a correct call.

`found.unwatched()` walks `/allLeaves` and reflects each episode's own `viewCount`. It is ground truth,
independent of the drifted aggregate counters. The shortcut was the only thing standing between that
ground truth and the verdict.

## Decision

**When specials are excluded, do not trust the counters for the "finished" shortcut. Always read the
episodes.**

`item_has_pending`, for `include_specials=False`, drops the `if viewed >= leaf: return False` shortcut
and always evaluates `found.unwatched()`, filtering season 0:

```python
if include_specials:
    return viewed < leaf
unwatched = with_retries(lambda: found.unwatched(), ...)
return any(getattr(ep, "seasonNumber", None) != SEASON_SPECIALS for ep in unwatched)
```

The `leafCount`/`viewedLeafCount` reads remain only for the DEBUG line and the duplicate-copy tiebreak;
they no longer decide the verdict when specials are excluded.

**The `include_specials=True` branch is left on the counters.** In that mode the counters are used
exactly as they are kept — season 0 included, no filtering — so `viewed < leaf` is precise and there is
no premise to violate. It is still theoretically exposed to counter drift, but that is a separate,
unreported case, the mode is off by default, and widening the change there would add a request to a
path this defect does not touch. Recorded here as a known, accepted limitation rather than fixed blind.

## Consequences

**Positive:**

- **A drifted counter can no longer hide an unwatched regular episode.** The verdict is decided against
  the episodes, which is the only source that reflects what the user has actually seen.
- **The stated invariant and the code finally agree.** "The counters cannot be trusted when specials
  are excluded" is now true in both directions, not one.
- **The behaviour is covered by tests** that vary `unwatched()` independently of the counters — the
  gap that let this ship (the old `FakeShow.unwatched()` derived its episodes from the counters, so it
  could never reproduce drift).

**Negative:**

- **One extra `/allLeaves` request per show per pass** when specials are excluded (the default) — for
  every show, not just the ones the counters flagged. For a personal watchlist of dozens of shows on a
  6-hour interval this is negligible, but it is a real cost the shortcut used to save.
- **`include_specials=True` keeps the old exposure.** A show watched in that mode is still judged by
  the counters and could, in principle, be hidden by the same drift. Not addressed here.
