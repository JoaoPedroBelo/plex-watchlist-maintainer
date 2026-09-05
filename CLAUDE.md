# Plex Watchlist Maintainer — instructions for Claude Code

## Overview

A Python script that keeps a Plex watchlist showing only what still has something left to watch —
movies and shows alike. An item with nothing left comes out; an item that gains something goes back in;
an item the user removed by hand never returns on its own. It exists because the native `Continue Watching` has a
16-week window controlled by the server admin, and the user is not the admin.

Two files: `main.py` (I/O and orchestration) and `sync.py` (the pure decision). One JSON state file,
running in a loop inside a container. Personal project, one user, no web interface.

## Architecture

```
Plex Watchlist  <──(read + write)──>  script  <──(read)──  Plex library
   [INPUT & OUTPUT]                                          [WATCH STATE]
                                         │
                                         └── state.json  [what the script removed]
```

> **The watchlist is the output of this program.** It used to be a read-only input, with the output
> in a separate playlist. That is no longer true, and any document saying otherwise is superseded —
> see [ADR-010](./docs/decisions/adr-010-watchlist-as-output.md). There is no playlist. There is no
> episode selection.

- **Input** — `account.watchlist()` on `plex.tv` (the *Discover* service). No `libtype`: passing one is
  what made every film on the watchlist invisible. See
  [ADR-013](./docs/decisions/adr-013-movies-are-watchlist-items-too.md).
- **Matching** — `plex.library.search(guid=item.guid, libtype=item.type)`, then filter the results by
  `librarySectionID` against the configured sections **of that same type** (`TV_LIBRARY`,
  `MOVIE_LIBRARY`). The query is server-global; the filter is what restricts it. See
  [ADR-004](./docs/decisions/adr-004-matching-by-guid.md).
- **The verdict** — "does this have anything left to watch?". For a show, from `leafCount` /
  `viewedLeafCount`, which cost no extra request; with specials excluded those counters include
  season 0 and cannot be trusted, so the episodes are read instead. For a movie, `isPlayed`
  (`viewCount > 0`), which is already on the search result.
- **The decision** — `sync.plan_sync()`, pure, no I/O. Takes the watchlist, a verdict per GUID and the
  state; returns a plan.
- **Output** — `addToWatchlist` / `removeFromWatchlist`, one item at a time, both idempotent.
- **State** — one JSON file, written atomically, keyed `items` (`series` is still read). Records every
  removal the script makes, with the item's type. It is what distinguishes the script's removals from
  the user's, and the type is what scopes the lookup of an item no longer in the watchlist.
- **Loop** — in the entrypoint, no cron. Between full passes it polls a cheap watch-history check
  every `POLL_MINUTES`; a positive answer triggers a pass immediately. See
  [ADR-006](./docs/decisions/adr-006-loop-in-the-entrypoint.md) and
  [ADR-009](./docs/decisions/adr-009-watch-check.md).

## Commands

```bash
docker compose up -d                       # start in the background
docker compose logs -f                     # follow the logs
docker compose logs | grep "summary:"       # iteration history (greppable line)
docker compose ps                          # healthcheck state
docker compose config                       # validate the compose file without starting
docker compose down                         # stop and remove

DRY_RUN=true docker compose up              # dry run: works everything out, writes nothing
LOG_LEVEL=DEBUG DRY_RUN=true docker compose up   # diagnosis: per-item verdict

pytest -q                                   # test suite
pytest -q tests/test_sync.py                # one file
ruff check .                                 # lint
ruff format .                                # format
ruff format --check .                        # verify formatting (CI)
```

`DRY_RUN=true` is the default mode for any investigation: it works everything out, logs exactly what
it would add and remove, and performs no writes.

## Stack and versions

- Python 3.12, base image `python:3.12-slim`, non-root user
- `python-plexapi` **4.18.2**, exact version pinned in `requirements.txt` — no ranges, no `latest`
- `main.py` and `sync.py` only; no packages, no `src/`
- `pytest` for tests, `ruff` for lint and formatting
- Docker Compose with `restart: unless-stopped`, `init: true`, and `logging: json-file`
- One state file on a volume. No database.

## Domain invariants

The short list that must **never** be violated. Any change that collides with one of these needs an
ADR before code.

- **A read failure never writes.** If an item cannot be evaluated, its verdict is `None`, and `None`
  never causes a removal. If any item fails after retries, the whole plan is abandoned: log a
  `WARNING` and leave the watchlist untouched.
- **Never remove an item the script cannot see.** Not on the server means no verdict, not "finished".
  A movie whose library is not configured is exactly that case: no lookup, no verdict, no write.
- **The removal brake is not optional.** `MAX_REMOVALS_PER_RUN` caps removals per pass, and a plan
  that would remove every item in the watchlist is refused regardless of that setting — including
  when it is `0`. The catastrophic guard must stay *above* the `max_removals <= 0` early return in
  `removal_brake_reason`; below it, turning the knob off silently disarmed both.
- **A corrupt state file raises; it never starts empty.** Starting empty reclassifies every
  script-removed item as a hand-removal, and those items stop coming back, silently.
- **The state file is written atomically** — temporary file plus rename. A half-written file reads
  back as corrupt and stops the loop.
- **Pre-release Portuguese status values must keep being read.** `na_watchlist` and
  `removida_pelo_script` map onto the current names on load. Removing that mapping orphans any state
  file written before the rename. The same goes for the `series` top-level key, replaced by `items`
  in [ADR-013](./docs/decisions/adr-013-movies-are-watchlist-items-too.md), and for an entry with no
  `type`, which is a show.
- **Movies and shows go through exactly one code path.** Only four places ask which is which: the
  section resolution, the lookup's `libtype`, the verdict, and the type recorded in the state.
  Nothing in `sync.py` asks. A movie-only shortcut — "watched, stop looking" — is forbidden: it is
  also wrong, because `viewCount` returns to zero when the user marks a film unplayed.
- **The script must be the sole writer of the watchlist.** The hand-removal inference — was
  `in_watchlist`, now absent, still something to watch, therefore the user — cannot tell a second
  automated writer from the user, so any other tool that syncs the Plex watchlist will have its
  removals recorded as `removed_by_user` tombstones and those items stop coming back. This is not
  fixable in this script's logic; the other writer must be stopped. It happened in production:
  PlexTraktSync with `plex_to_trakt.watchlist` on kept removing Silo, and the script tombstoned it.
  Disabled PTS watchlist sync on the host, 2026-09-05. Do not assume this script is fighting a code
  bug when a show vanishes repeatedly — first confirm nothing else writes the watchlist.
- **An item the user removed by hand never comes back on its own.** It was in the watchlist, it had
  something left to watch, and it is now gone: that can only be the user. Never resurrect it.
- **Both halves of that rule must be checked, against the verdict and not just the state.** The
  recorded `in_watchlist` status is only true as of the pass that wrote it, so a show finished since
  then still carries it. Absent **and finished** is not a hand-removal: it is recorded as
  `removed_by_script` and stays eligible to return.
- **Every tracked item must be judged**, not only the ones recorded as `removed_by_script`. An item
  that is never looked up is indistinguishable from one that cannot be judged, so any rule keyed on
  the verdict silently never fires for it. That is how the previous version of the rule above shipped
  unreachable. The set lives in `sync.items_needing_a_verdict` and is tested.
- **Nothing is ever forgotten by deletion, and nothing is decided without evidence.** A hand-removal
  writes a `removed_by_user` tombstone instead of dropping the entry, so the call is auditable and
  reversible. No verdict means no decision: the record is left untouched and the question is asked
  again next pass. See [ADR-012](./docs/decisions/adr-012-never-forget-silently.md).
- **No changes means no writes.** If the plan is empty, log `no changes` and call no write API.
- **Nothing of the domain survives an iteration.** Every pass re-authenticates, re-reads the
  watchlist, the library items and the state. No caching of `Show`/`Movie` objects between iterations —
  `viewCount` and `isPlayed` would be frozen at fetch time. Only the HTTP session and the auth
  notification flag are reused.
- **The loop only terminates on a configuration error** (exit code 4). Everything else is logged and
  retried.
- **Never log the token.** Not even truncated. The `X-Plex-Token=<value>` → `X-Plex-Token=***` filter
  is mandatory on everything logged, including exception messages. The `plexapi` logger never rises
  above `WARNING`, not even with `LOG_LEVEL=DEBUG`.
- **The 6-hour wait after a 401 is its own constant**, independent of `INTERVAL_MINUTES`. The
  coincidence with the 360-minute default is not to be exploited in code.

## Code conventions

Detail in [`docs/project/coding-standards.md`](./docs/project/coding-standards.md).

- **Pure functions separated from I/O** — the decision logic (the plan, the brake, config parsing,
  state serialisation) makes no network calls and is testable with plain data
- **Type hints everywhere** — complete signatures, no `Any` except at `plexapi` boundaries
- **No mutation** — build new structures instead of altering the ones received
- **Short functions** (< 50 lines) and early return instead of nesting
- **`snake_case`** for functions and variables, **`UPPER_SNAKE_CASE`** for constants
- **No magic numbers** — `AUTH_BACKOFF_SECONDS`, `RETRY_BACKOFF_SECONDS`, `SEASON_SPECIALS`,
  `DEFAULT_POLL_MINUTES` as named constants
- **Errors handled explicitly** by taxonomy: transient, authentication, configuration, unexpected.
  `Unauthorized` **before** `BadRequest` in `except` clauses (it is a subclass); `NotFound` needs its
  own clause (it does not descend from `BadRequest`)
- **Never swallow an error silently** — every `except` logs
- **Tests are mandatory**, written before the implementation

## Language convention

This is a project rule, not a preference.

- **All prose, documentation, comments and log messages in English.** The project was originally
  written in European Portuguese and was translated when it was published. Do not reintroduce
  Portuguese into code, logs or new documentation. There are no exceptions: the v1 functional spec and
  implementation plan were the last Portuguese documents and were deleted rather than translated.
- The superseded ADRs **are** in English, but their bodies still describe the v1 design and must not be
  edited to agree with the current code. Superseding means marking, not rewriting.
- **Log timestamps in UTC** with a `Z` suffix — never the container's local time.
- **No emojis** in any file except the README.

### Debugging approach

- **When something does not work, stop speculating and gather real information first.** This script
  has a mode built for exactly that: `LOG_LEVEL=DEBUG DRY_RUN=true`.
- "Why was this removed?" is answered by **one line of log**, not by reading code. `DEBUG` emits
  per item: title, GUID, type, how it was matched, `ratingKey`, counts and the verdict.
- **The summary line reports the plan, not confirmed writes.** A removal that fails with `BadRequest`
  is logged at DEBUG and looks identical to a successful one at `INFO`. To verify a write actually
  landed, read the watchlist back — do not trust `-1` in the summary.
- One hypothesis at a time, tested against the logs. Avoid the "wait, the real problem is..." cycle.
- No real network data? Do not invent `plexapi` behaviour. Verify against the 4.18.2 source and cite
  file and line, as the ADRs do.

## Git conventions

- **Conventional commits with a mandatory scope**: `feat(plex): validate the verdict against specials`
- Scopes: `core`, `plex`, `docker`, `docs`, `tests`, `ci`
- Types: `feat`, `fix`, `refactor`, `docs`, `test`, `chore`, `perf`, `ci`
- Branch names: `feat/<slug>`, `fix/<slug>`
- Changing a design decision requires a new ADR in [`docs/decisions/`](./docs/decisions/), and
  superseding an existing one means marking it, not editing it
- **Every release gets a GitHub Release, always.** Bump `VERSION` in `main.py` (and
  `pyproject.toml`), tag `vX.Y.Z`, push the tag — the tag publishes the image — and then
  `gh release create vX.Y.Z --title vX.Y.Z --notes <...> --latest`. A pushed tag alone does
  **not** create a Release, so without this step the Releases page stalls (it did: it stayed
  on v1.2.0 while v1.3.0 and v1.3.1 shipped as tags only). The release notes summarise the
  user-facing change and cite the ADRs.
- **Never add AI attribution** to commits, PR descriptions, code comments or documentation

> Area conventions live in `.claude/rules/` (`python.md`, `plex-api.md`, `docker.md`).
> Cross-cutting patterns are in `.claude/skills/` (`plexapi-patterns`, `logging`).
> Agents (`code-reviewer`, `plexapi-verifier`) are in `.claude/agents/`.
> Hooks (formatting, file protection, token guard) are in `.claude/hooks/`.
> Commands (`/verify`, `/dry-run`, `/code-review`, `/plan`) are in `.claude/commands/`.
