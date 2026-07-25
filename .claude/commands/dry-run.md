---
description: Run the script against the real server with DRY_RUN=true and LOG_LEVEL=DEBUG, and interpret the output line by line.
allowed-tools: Bash, Read, Grep
---

Run one pass against the real Plex server and explain what the script would do, writing nothing.

`DRY_RUN=true` works everything out and logs the decision, but calls no `addToWatchlist` and no
`removeFromWatchlist`, and does not save the state. It is the only safe way to validate matching and
the verdicts against a real library — and since this script removes shows from the user's watchlist,
it is the first thing to run, not the last.

## Instructions

1. **Confirm `.env` exists** — `ls -la` and look for it. Do **not** read its contents: the token is in
   there. If it is missing, stop and ask the user to create it from `.env.example`.
2. **Take the lock into account.** The running container holds an `flock`, so a second run exits 0
   without doing anything. Stop the container first, or the dry run will silently do nothing.
3. **Run a single pass** with the diagnostic variables overridden on the command line (never the
   token):

   ```bash
   docker compose stop
   docker compose run --rm -e DRY_RUN=true -e LOG_LEVEL=DEBUG watchlist
   ```

   Build first with `docker compose build` if needed. Outside Docker the equivalent is
   `DRY_RUN=true LOG_LEVEL=DEBUG python3 main.py` with `.env` loaded by the shell.
4. **Read the startup block** — script version, `plexapi` version, server, resolved libraries,
   interval, poll interval, `max_removals`, `dry_run true`, and `token present (N characters)`. If the
   token appears in clear text anywhere, stop: that is a CRITICAL bug in the masking filter.
5. **Read the startup diagnostics** — shows on the watchlist, matched, with something to watch, tracked
   in the state file. `matched=0` with a non-empty watchlist is almost always a server token instead of
   an account token, or the wrong metadata agent on the library — not a bug in the script.
6. **Read one DEBUG line per show** and sort each into a group:
   - matched, something to watch → stays in the watchlist
   - matched, all watched → would be removed
   - matched, previously removed by the script, now has something → would be added back
   - not matched (no GUID correspondence in the configured sections) → no verdict, never written
7. **Read the `-`, `+` and `~` lines.** `-` would be removed, `+` would be added back, `~` is
   considered hand-removed and would be forgotten permanently. In `DRY_RUN` these describe intent.
   **Scrutinise the `-` list**: is every one of them genuinely finished? Anything unexpected there
   points at watch state not syncing, or at the wrong library.
8. **Read the summary line** and check the arithmetic:

   ```
   summary: watchlist=44 matched=177 pending=43 tracked=177 +0 -1 dropped=0 duration=38.8s
   ```

   `pending` counts **shows** with something left to watch, not episodes. `matched` may legitimately
   exceed `watchlist`, because it includes shows the state records as previously removed. `pending <=
   matched` must always hold.
9. **Confirm nothing was written** — `grep -cE 'addToWatchlist|removeFromWatchlist'` over the output
   must be zero, and every `-`/`+` line must carry the `[dry-run]` prefix.

## Output format

```
DRY RUN: [OK/PROBLEMS]

Startup:      [OK/error]  plexapi X.Y.Z, server <name>, libraries <list>
Token:        [masked/LEAK]
Watchlist:    [N shows]
Matched:      [N]  ([N] unmatched, no verdict)
Pending:      [N shows]
Writes:       [none/VIOLATION]
Duration:     [X.Xs]

Would remove:
  - <Show>   (all watched)

Would add back:
  + <Show>   (has episodes again)

Would forget permanently:
  ~ <Show>   (removed by hand)

Unmatched, and why:
  <Show> — <literal reason from the DEBUG line>
```

## Arguments

$ARGUMENTS — a show title to focus on. When present, filter the DEBUG lines by that title and explain
in detail why that show would or would not be removed, citing its `ratingKey`, `leafCount`,
`viewedLeafCount` and the resulting verdict.

If everything is coherent, say explicitly that the user can rerun with `DRY_RUN=false` to write for
real — and remind them that removals have no undo and there is no automatic backup.
