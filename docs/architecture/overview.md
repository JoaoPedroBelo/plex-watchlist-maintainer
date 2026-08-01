# Architecture overview

How the script that keeps a Plex watchlist truthful is put together. The watchlist is both the input
and the output; see [ADR-010](../decisions/adr-010-watchlist-as-output.md) for why.

## Shape

```
                        ┌──────────────────────────────┐
   plex.tv (Discover)   │                              │   Plex Media Server
   ──────────────────   │           main.py            │   ──────────────────
   watchlist (read)  ───┼──>  I/O and orchestration ───┼──> library.search(guid=)
   watchlist (write) <──┼───                           │    leafCount/viewedLeafCount
   watch history     ───┼──>          │                │    unwatched() when specials excluded
                        │             v                │
                        │      sync.py (pure)          │
                        │      the decision            │
                        │             │                │
                        └─────────────┼────────────────┘
                                      v
                              /data/state.json
                         what the script removed
```

Three files, and the split between them is the whole design:

| File             | Responsibility                                                                    |
| ---------------- | --------------------------------------------------------------------------------- |
| `sync.py`        | The decision. Pure: plain data in, a plan out. No network, no clock, no Plex types |
| `main.py`        | Everything else: config, logging, Plex calls, the loop, signals, the lock          |
| `healthcheck.py` | The container healthcheck. Standard library only, imports nothing from `main.py`   |

`main.py` marks the boundary explicitly with a comment: everything that touches the network lives
below `# Plex adapters`. Above it, functions are testable without a server.

## One pass

1. **Load the state** from `STATE_PATH`. A missing file is an empty state — the first run. A corrupt
   file raises, because starting empty would reclassify every script-removed item as a hand-removal.
2. **Connect.** `MyPlexAccount(token)`, then `account.resource(PLEX_SERVER_NAME)` to resolve that
   server's access token, then connect. `PLEX_BASEURL` overrides only the URL, never the identity —
   which is why `PLEX_SERVER_NAME` stays required even when it is set.
3. **Resolve the libraries**, per type. The sections named in `TV_LIBRARY` or every section of type
   `show`, and the same for `MOVIE_LIBRARY` and type `movie`. Having no library of one type is fine;
   having neither is a configuration error, as is a name the server does not have (exit 4).
4. **Read the watchlist** — `account.watchlist()`, with neither `libtype` nor `maxresults`. Omitting
   `libtype` is what returns movies as well as shows ([ADR-013](../decisions/adr-013-movies-are-watchlist-items-too.md)).
5. **Decide what needs a verdict** — `sync.items_needing_a_verdict`. Everything in the watchlist now,
   plus every tracked item except tombstones. Judging the whole state is what lets an item come back
   when it gains something, and what keeps the vanished-item rules from silently never firing.
6. **Judge each one.** Match by GUID scoped to the item's own `libtype`, filter to the configured
   sections of that type, then ask whether anything is unwatched — the counters for a show,
   `isPlayed` for a movie. An item that cannot be matched or read gets `None`.
7. **Abort if anything failed.** One unreadable item raises `PartialIterationError` and the pass
   writes nothing. A read failure must never cause a removal.
8. **Plan** with `sync.plan_sync()`, then check the brake.
9. **Write**: remove, add, then save the state. In `DRY_RUN` steps 9 is skipped entirely and the plan
   is logged with a `[dry-run]` prefix.
10. **Summarise** on one greppable line, then wait.

A full pass costs roughly one GUID lookup per tracked item. Measured on a 177-show state before movies
were handled: 289 requests, about 41 seconds. Tracking films as well roughly doubles both.

## The decision, precisely

`sync.plan_sync()` takes three inputs — the watchlist as `guid -> title`, a verdict per GUID
(`True` / `False` / `None`), and the state — and sorts every GUID into one of five buckets:

| Bucket             | Condition                                                                     | Effect                          |
| ------------------ | ----------------------------------------------------------------------------- | ------------------------------- |
| `kept`             | In the watchlist, has something to watch                                      | Nothing; state refreshed        |
| `to_remove`        | In the watchlist, nothing left to watch                                       | Removed from the watchlist      |
| `to_readd`         | Not in the watchlist, recorded as `removed_by_script`, now has something       | Added back                      |
| `already_removed`  | Not in the watchlist, recorded as `in_watchlist`, **nothing left to watch**    | Recorded as `removed_by_script` |
| `abandoned`        | Not in the watchlist, recorded as `in_watchlist`, **something left to watch**  | Recorded as `removed_by_user`   |
| `deferred`         | Not in the watchlist, recorded as `in_watchlist`, **no verdict**              | Nothing; asked again next pass  |
| `unjudged`         | Verdict is `None`                                                             | Nothing, ever                   |

Those three middle rows are the same observation — a show vanished from the watchlist without the
script doing it — with three different meanings, and the verdict is what separates them:

- **Nothing left to watch** — finished, so the outcome is the one the script would have produced
  itself. Recorded as `removed_by_script`, and comes back when it gains an episode. Plex removes a
  show from the watchlist when it is marked watched at show level, which is how this normally happens.
- **Something left to watch** — the script never removes an unfinished show, so this was the user
  pressing Remove. It does not come back on its own.
- **No verdict** — nothing is decided. Deciding here would mean guessing, and the show is already out
  of the watchlist, so waiting costs no write.

The recorded status cannot settle this by itself, because it is only true as of the pass that wrote
it: a show finished after that pass still reads as `in_watchlist`.

Two properties make the whole thing safe, both from
[ADR-012](../decisions/adr-012-never-forget-silently.md):

- **Every tracked item is judged.** `sync.items_needing_a_verdict` returns the watchlist plus every
  tracked item except tombstones. Leaving one out is silent — an unasked question is indistinguishable
  from an unanswerable one — and doing so once made the `already_removed` rule unreachable in
  production while its unit tests passed.
- **Nothing is deleted.** `abandoned` writes a `removed_by_user` tombstone rather than dropping the
  entry, so a wrong call can be seen and undone. Tombstones are skipped when building the verdict set,
  so they cost nothing per pass.

`unjudged` is the safety property that matters most. An item that is not on the server is not a
finished item, and a failed read is not evidence of anything.

## Why the state file is not a cache

A cache can be deleted. This cannot:

- Delete it and every item the script removed looks like a hand-removal, so none of them ever come
  back. The user's watchlist is silently and permanently poorer.
- It is therefore written atomically — a temporary file plus a rename — because a half-written file
  reads back as corrupt and stops the loop.
- Under Docker it lives on a named volume. That is not a convenience; it is a correctness requirement.

The file is deliberately plain, sorted JSON keyed by Discover GUID, so a human can read it and see
exactly what the script believes:

```json
{
  "version": 1,
  "items": {
    "plex://movie/5d776831880197001ec91d1f": {
      "title": "Heat",
      "type": "movie",
      "status": "removed_by_script",
      "since": "2026-08-01"
    },
    "plex://show/5d9c07eb0aaccd001f8ebabd": {
      "title": "World War II in HD Colour",
      "type": "show",
      "status": "removed_by_script",
      "since": "2026-07-25"
    }
  }
}
```

There are three statuses:

| Status              | Meaning                                                                       |
| ------------------- | ----------------------------------------------------------------------------- |
| `in_watchlist`      | In the watchlist with something left to watch, as of the pass that wrote it     |
| `removed_by_script` | Finished and out of the watchlist. Judged every pass, and comes back when it gains an episode or is marked unplayed |
| `removed_by_user`   | A tombstone. Never judged and never re-added, but the record and its date survive |

Status values written before the project was published were Portuguese (`na_watchlist`,
`removida_pelo_script`). They are still accepted on load and rewritten on the next save. So is the
`series` top-level key, replaced by `items` in 1.3.0, and an entry with no `type`, which is a show.

Downgrading is the direction that breaks. A file containing `removed_by_user` cannot be read by
versions before 1.2.0, and one keyed `items` cannot be read by versions before 1.3.0 — both reject it
as corrupt.

## The loop, and why it does not just sleep

A full pass is too expensive to run every minute, but waiting out `INTERVAL_MINUTES` means something you
just finished sits in the watchlist for up to that long — which is the exact symptom the project
exists to remove.

So the wait is not idle. Every `POLL_MINUTES` the loop asks one cheap question: has this account
watched anything since the last pass? That is a single request capped at one result, measured at
76-95 ms. A positive answer triggers a full pass immediately. See
[ADR-009](../decisions/adr-009-watch-check.md).

The check is deliberately not retried and never fatal: it is an optimisation, and if it fails the
loop simply falls back to waiting out the interval.

## Failure handling

Four categories, and they behave differently on purpose. See
[ADR-007](../decisions/adr-007-error-policy.md).

| Category      | Example                          | Response                                                  |
| ------------- | -------------------------------- | --------------------------------------------------------- |
| Transient     | timeout, 5xx, connection reset   | 3 attempts, 5/15/45 s backoff, then skip the pass          |
| Authentication | 401 from plex.tv                 | Notify once, wait 6 hours, never touch the watchlist       |
| Configuration | `TV_LIBRARY` names nothing real  | ERROR, notify, **exit 4** — the container stops visibly    |
| Unexpected    | a bug                            | ERROR with traceback, summary line, the loop survives      |

Only a configuration error terminates the process, because only a configuration error cannot be
fixed by trying again. Everything else is logged and retried, which is why a bad token cannot turn
the container into a restart loop.

Authentication has one extra wrinkle: it is not verified that Discover answers 401 for an invalid
token. If it answers 400 or an empty body instead, the failure would look transient forever — never
notified, never backed off. Three consecutive iterations that cannot read the watchlist with the
server reachable are therefore reclassified as suspected authentication.

## Concurrency and shutdown

- An `flock` on `/tmp/plex-watchlist-maintainer.lock`, not a PID file and not file existence: the
  kernel releases a flock however the process dies, so killing the container mid-write leaves no
  stale lock. A second run exits 0 — a concurrent run is not an error.
- `SIGTERM` and `SIGINT` set a stop flag, and the wait happens in short slices, so `docker stop`
  completes in seconds instead of hitting the 10-second grace period and being killed. As PID 1
  Python ignores `SIGTERM` without an explicit handler, which is why the handlers are not optional.

## What is deliberately absent

- **No database.** One JSON file.
- **No web interface, no API, no exposed ports.** The script is a client.
- **No playlist.** Removed with the v1 design; see [ADR-010](../decisions/adr-010-watchlist-as-output.md).
- **No episode selection.** The only question is whether anything is unwatched.
- **No cron.** The loop is the entrypoint; see [ADR-006](../decisions/adr-006-loop-in-the-entrypoint.md).
- **No title matching, ever.** GUID only; see [ADR-004](../decisions/adr-004-matching-by-guid.md).
- **No automatic backup of the watchlist.** `DRY_RUN` and `MAX_REMOVALS_PER_RUN` are the safety net.
