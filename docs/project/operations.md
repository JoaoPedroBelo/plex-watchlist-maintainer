# Operations

Running this day to day, and what to do when it misbehaves. The container is meant to stay up: only a
configuration error terminates it.

## Reading the logs

```bash
docker compose logs -f                      # follow
docker compose logs | grep "summary:"        # one line per pass, months of history
docker compose logs | grep "state=failed"    # only the failed passes
docker compose ps                            # healthcheck state
```

Timestamps are UTC with a `Z` suffix, never container local time. The logger name in brackets is
always `watchlist`.

## Reading the summary line

### A completed pass

```
2026-07-25T15:41:46Z INFO  [watchlist] summary: watchlist=43 matched=177 pending=43 tracked=177 +0 -0 dropped=0 left_finished=0 deferred=0 duration=39.5s
```

| Field           | Meaning                                                                        |
| --------------- | ------------------------------------------------------------------------------ |
| `watchlist`     | Shows in the watchlist right now                                                |
| `matched`       | Shows that got a verdict — the watchlist plus shows previously removed by the script |
| `pending`       | Of those, how many still have something to watch                                 |
| `tracked`       | Entries in the state file after the pass, tombstones included                     |
| `+N`            | Added back to the watchlist                                                      |
| `-N`            | Removed from the watchlist                                                       |
| `dropped`       | Recorded as removed by the user — will not come back on its own                  |
| `left_finished` | Left the watchlist already finished — kept, and can come back                     |
| `deferred`      | Out of the watchlist but unjudgeable — nothing decided, retried next pass         |
| `duration`      | Seconds for the whole pass                                                       |

`matched` being much larger than `watchlist` is normal and healthy: it means the script is still
watching the shows it removed, so they can come back.

> [!IMPORTANT]
> **`+N` and `-N` are the size of the plan, not confirmed writes.** A removal that fails with
> `BadRequest` is logged at DEBUG and produces a line identical to a successful one. To prove a write
> landed, read the watchlist back in the Plex app.

### A pass that did not complete

```
summary: state=failed reason=server-unreachable attempts=3 duration=95.1s
summary: state=auth-wait remaining=6h
```

| Slug                    | Meaning                                                          | Watchlist |
| ----------------------- | ---------------------------------------------------------------- | --------- |
| `server-unreachable`    | The server did not answer after 3 attempts                        | Untouched |
| `watchlist-unreachable` | The watchlist read failed                                         | Untouched |
| `partial-iteration`     | At least one show could not be evaluated                          | Untouched |
| `removal-brake`         | The plan exceeded `MAX_REMOVALS_PER_RUN`, or would have emptied it | Untouched |
| `unexpected-exception`  | A bug. Logged with a traceback; the loop survives                 | Untouched |

Every one of them leaves the watchlist alone. That is the design, not luck.

## Healthcheck and `/tmp/last_success`

Only a successfully completed pass writes `/tmp/last_success`. `DRY_RUN` counts as success; a failed
pass and the authentication wait do not.

The healthcheck fails when that file is older than `3 x INTERVAL_MINUTES`, so `docker compose ps`
shows `unhealthy` instead of a misleading `up`. A missing file during `start_period` is not unhealthy
— the first pass legitimately takes a while.

```bash
docker compose exec plex-watchlist-maintainer cat /tmp/last_success
```

## Symptom → cause → action

| Symptom                                                    | Likely cause                                                                  | Action                                                                                          |
| ---------------------------------------------------------- | ----------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| `matched=0` with `watchlist>0`, plus a WARNING              | The token is a server token, or the libraries do not use the `Plex TV Series` / `Plex Movie` agents | Nothing is written in this state, deliberately. Check the token first — it is the usual cause |
| `matched` far below `watchlist`                             | `TV_LIBRARY` or `MOVIE_LIBRARY` points at the wrong library, or items are missing from the server  | `LOG_LEVEL=DEBUG DRY_RUN=true`: every unmatched item gets a line with its GUID, type and the reason    |
| Films never leave the watchlist, shows do                   | No movie library resolved — the startup line shows `movie: (none)`             | Set `MOVIE_LIBRARY`, or check the section really is of type `movie`. Unconfigured type = no lookup, no verdict, no write |
| A film you re-added disappears again next pass              | You have already watched it, so there is nothing left to watch                  | Working as intended. Mark it unplayed instead — that is the gesture that brings it back         |
| A show you have not finished got removed                    | Watch state is not syncing, or the wrong copy of a duplicated show was judged   | Check `Sync Watch State and Ratings`. Look for the duplicate-progress WARNING                    |
| A show you finished is still in the watchlist                | Not yet re-checked, or specials are counting as unwatched                       | The watch poll should catch it within `POLL_MINUTES`. Otherwise `LOG_LEVEL=DEBUG` for the verdict |
| A show the script removed never came back                   | The state file was lost                                                        | Unrecoverable by the script: without the record, its removal is indistinguishable from yours. Re-add by hand |
| A show sits at `deferred=1` pass after pass                 | It is out of the watchlist and not in any configured library, so it cannot be judged | Working as intended — nothing is decided without evidence. Fix the library or add it back to the watchlist |
| `ERROR` about the brake, nothing written                    | The plan would remove more than `MAX_REMOVALS_PER_RUN`, or all of them          | **Do not just raise the limit.** Run `DRY_RUN=true` and read the list first — this is the guard working |
| `ERROR` invalid token, notification, container still alive   | The account token expired or was revoked                                       | [Regenerate the token](#regenerating-the-token) — the only expected maintenance                  |
| `ERROR` configuration, container stopped, exit code 4        | A missing or invalid variable; `TV_LIBRARY` naming something that does not exist | Fix `.env`, then `docker compose up -d --force-recreate`. The message names the variable         |
| Container restarts in a fast loop                            | A configuration error combined with `restart: unless-stopped`                   | Read the ERROR and fix `.env`. Consider `restart: on-failure:3` to make it obvious               |
| Repeated WARNING about the server being unreachable          | Server down, network down, or the relay failing                                 | Nothing to do: 3 attempts (5/15/45 s) and it retries next pass, watchlist intact                |
| `ERROR` suspected authentication after 3 passes              | The watchlist read keeps failing while the server is reachable                  | Treat as a bad token. Discover does not reliably answer 401, which is why this heuristic exists  |
| `unhealthy` in `docker compose ps`                           | No successful pass for more than `3 x INTERVAL_MINUTES`                        | Read the logs. Authentication wait and consecutive failures are the two normal causes           |
| `unhealthy` right after starting                             | `start_period` too short for the configured interval                           | Raise `start_period` above the expected first-pass duration                                     |
| WARNING about a slow iteration                               | Relay connection, large library, or `LOG_LEVEL=DEBUG` (more calls, by design)   | Set `PLEX_BASEURL` to the server's local IP to avoid the relay; go back to `INFO`               |
| WARNING about a duplicated show                              | The same GUID in two items or two configured sections                          | The script picks the copy with the most episodes. It only warns when that copy has *less* progress than another, because then the verdict may be wrong |
| WARNING about a partial failure, nothing written             | At least one show failed evaluation after retries                             | Correct and deliberate. It converges on the next pass                                           |
| A show left the watchlist on its own, `left_finished=1`        | It was marked watched **manually at show level**, so Plex dropped it itself      | Correct since [ADR-011](../decisions/adr-011-corroborating-a-hand-removal.md). It was finished, so it is recorded as a script removal and comes back with a new episode. Nothing to do |
| A show left the watchlist on its own, `dropped=1`              | It still had something to watch, so this reads as the user pressing Remove       | Forgotten permanently, by design. If it was not you, re-add it by hand — and note the script cannot tell the difference when there is no verdict |
| Nothing in the logs for hours, but not `unhealthy`           | A long `INTERVAL_MINUTES` and nothing being watched                           | Normal. Confirm with `cat /tmp/last_success`                                                     |
| `INFO` another run is in progress, exiting                    | Two runs at once; the second could not take the lock                          | Normal and correct. Exits 0; not an error                                                        |

## Diagnosing with DRY_RUN

`DRY_RUN=true` is the first move for any investigation, not the last. It works everything out and
writes nothing, so it is safe to run alongside the real container — the `flock` stops them fighting,
so stop the container first if you want the dry run to actually execute.

```bash
docker compose stop
DRY_RUN=true LOG_LEVEL=DEBUG docker compose up
```

At DEBUG, each show produces one line:

```
The Bear | guid=plex://show/... | matched=guid | ratingKey=12345 | episodes=28 | watched=28 | all watched
```

That answers "why was this show removed?" without reading any code. If the answer is not in that
line, the bug is the missing log.

## Regenerating the token

The only expected maintenance, roughly twice a year.

```bash
# 1. Confirm it really is authentication
docker compose logs | grep -i "authentication\|auth-wait\|auth-suspected"

# 2. Get a new account token
#    Procedure in docs/project/setup.md, "Get an account token"

# 3. Update .env

# 4. Recreate the container so it reads the new value
docker compose up -d --force-recreate

# 5. Confirm
docker compose logs -f
```

An `.env` change needs `--force-recreate`: the environment is fixed at container creation, so a plain
`restart` keeps the old token. Under Watchtower the same applies — it copies the existing container's
environment forward.

## Stopping, starting, restarting

```bash
docker compose up -d                  # start
docker compose restart                # restart, same configuration
docker compose up -d --force-recreate  # recreate, picks up .env changes
docker compose down                    # stop and remove; the state volume survives
docker compose down -v                 # stop and remove INCLUDING the state volume
```

> `down -v` deletes the state file. Every show the script removed then becomes indistinguishable from
> a hand-removal, and none of them will ever come back. There is almost never a reason to do this.

`SIGTERM` is handled, and the wait happens in short slices, so `docker stop` completes in seconds
rather than hitting the grace period and being killed mid-write.

## Exit codes

| Code | Meaning                                                                     |
| ---- | --------------------------------------------------------------------------- |
| `0`  | Clean stop (signal), or another run already holds the lock                    |
| `4`  | Configuration error. The only non-zero code, and the only reason it terminates |

Everything else — bad token, server down, bugs — is logged and retried. A container that exited 4 is
telling you it needs a human.

## What this runbook does not cover

- Plex server administration. If the metadata agent or the watch-state sync setting is wrong, that is
  the admin's console, not this container.
- Recovering a watchlist. There is no backup. `DRY_RUN` and `MAX_REMOVALS_PER_RUN` are the safety net,
  and they only work before the fact.
