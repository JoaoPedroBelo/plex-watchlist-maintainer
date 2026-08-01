# Coding standards

Python 3.12, two modules, one dependency. These standards exist so that a file of this size stays
readable, and so that the rules protecting the user's watchlist are testable rather than merely
intended.

## Module layout

The split between the two modules is the most important structural decision in the codebase.

| Module           | Contains                                                                    |
| ---------------- | --------------------------------------------------------------------------- |
| `sync.py`        | The decision. **Pure**: plain data in, a plan out. No network, no clock, no `plexapi` types |
| `main.py`        | Everything else: configuration, logging, Plex calls, the loop, signals, the lock |
| `healthcheck.py` | The container healthcheck. Standard library only; imports nothing from the other two |

`main.py` reads in one order, and new code goes in the matching section:

```python
# 1. Imports
# 2. Constants (UPPER_SNAKE_CASE)
# 3. Errors: the exception taxonomy
# 4. Configuration: environment parsing and validation
# 5. Logging: UTC formatter, token masking filter
# 6. Domain: pure functions, no Plex objects, no I/O
# 7. Plex adapters: everything that touches the network lives below this line
# 8. Notifications
# 9. One iteration
# 10. Lock, healthcheck, loop
```

That comment marking the adapter boundary is load-bearing. Above it, everything is testable without a
server.

## Pure functions separated from I/O

Decision logic goes in `sync.py`. I/O functions are thin: they call, handle exceptions, and return.

```python
# Pure: testable with plain dicts, no network mocks, no fixtures.
def plan_sync(
    watchlist: dict[str, ItemRef],
    has_pending: dict[str, bool | None],
    state: dict[str, ItemState],
) -> SyncPlan: ...


# I/O: thin, no decisions inside.
def remove_from_watchlist(account: MyPlexAccount, items: Sequence) -> None: ...
```

If a rule is hard to test, it is in the wrong module. That is the signal, not an inconvenience.

## `None` is not `False`

The single most important convention in this codebase. A verdict of `None` means "could not be judged"
— the show is not on the server, or the read failed. `False` means "nothing left to watch".

```python
# Wrong: an unjudgeable show gets removed.
if not pending:
    to_remove.append(guid)

# Right.
if pending is None:
    unjudged.append(guid)
elif pending:
    kept.append(guid)
else:
    to_remove.append(guid)
```

Collapsing those two is how a network timeout deletes a watchlist entry.

## Type hints

Mandatory on every signature, including the return type. Explicit `-> None` when nothing is returned.
`Any` only at `plexapi` boundaries, where the library's own types are dynamic.

```python
def removal_brake_reason(plan: SyncPlan, watchlist_size: int, max_removals: int) -> str | None: ...
```

## No mutation

Never alter a list, dict or set received as an argument. Return new structures.

```python
# Wrong
def apply(state: dict[str, ItemState], plan: SyncPlan) -> None:
    for guid in plan.abandoned:
        del state[guid]

# Right
def apply_plan(state: dict[str, ItemState], plan: SyncPlan, ...) -> dict[str, ItemState]:
    updated = dict(state)
    for guid in plan.abandoned:
        updated.pop(guid, None)
    return updated
```

Dataclasses that cross module boundaries are `frozen=True`, and `dataclasses.replace` is how they
change.

## Short functions and early return

Under 50 lines, one responsibility, at most three levels of indentation. Validate and leave at the top.

```python
def item_has_pending(found, include_specials: bool) -> bool:
    if found.type == "movie":
        return not found.isPlayed

    leaf = getattr(found, "leafCount", None) or 0
    viewed = getattr(found, "viewedLeafCount", None) or 0

    if include_specials:
        return viewed < leaf
    if viewed >= leaf:
        return False

    unwatched = with_retries(lambda: found.unwatched(), f"unwatched episodes of {found.title}")
    return any(getattr(ep, "seasonNumber", None) != SEASON_SPECIALS for ep in unwatched)
```

`main()` orchestrates; it does not decide.

## Names

`snake_case` for functions and variables, `UPPER_SNAKE_CASE` for constants, `PascalCase` for classes.

The exception is `plexapi`'s own surface — `seasonNumber`, `leafCount`, `viewedLeafCount`,
`addToWatchlist`. Keep the library's spelling, including in test doubles: the point of a double is to
substitute for the real thing without the code noticing. Silence `ruff` locally with
`# noqa: N802 — plexapi's name` rather than renaming.

## No magic numbers

Every threshold, delay and limit is a named constant at the top of the file, with a comment saying why
that value:

```python
#: Backoff schedule for transient failures, in seconds. Three attempts total.
RETRY_BACKOFF_SECONDS = (5, 15, 45)

#: Long wait after an authentication failure. Deliberately a constant of its own and not
#: derived from INTERVAL_MINUTES, even though the default interval happens to be the same.
AUTH_BACKOFF_SECONDS = 6 * 60 * 60
```

That second comment is the pattern worth copying: a constant whose value coincides with another one
says so, to stop someone "simplifying" them into one.

## Configuration: validate at startup, fail fast

```python
def _env_bool(env: dict[str, str], name: str, default: bool) -> bool:
    raw = env.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{name} must be true or false, got {raw!r}")
```

**Never `bool(os.getenv(...))`.** `bool("false")` is `True`, which would silently enable `DRY_RUN` and
produce a script that never writes and never errors.

Anything a restart cannot fix raises `ConfigError` and exits 4. The container should be visibly stopped
rather than pretending to work.

## Error handling

The taxonomy is in [ADR-007](../decisions/adr-007-error-policy.md). What matters in code:

### `except` ordering

```python
try:
    ...
except Unauthorized:  # MUST be first: it is a subclass of BadRequest
    raise
except NotFound:  # does NOT descend from BadRequest; needs its own clause
    ...
except (requests.RequestException, BadRequest) as exc:
    ...
```

Invert the first two and every authentication error is swallowed as transient, which destroys the whole
policy silently.

### Retries

Three attempts, 5/15/45 s, on idempotent reads only. Watchlist writes are the one exception: adding a
show already present and removing one already gone both answer `BadRequest`, so they are idempotent and
safe to retry.

### A partial failure writes nothing

```python
if failures:
    raise PartialIterationError(failures)

plan = sync.plan_sync(watchlist, verdicts, tracked)
```

The raise comes **before** the plan is built, let alone applied. A read failure must never cause a
removal.

### Never swallow

`except: pass` and `except Exception: return None` are forbidden. Every caught exception logs and makes
an explicit decision. Where a broad catch is genuinely right — the loop must survive a bug in one show
— it is annotated and it logs with `exc_info=True`.

## Logging

Full conventions in the `logging` skill. The rules that constrain code:

- Lazy `%s` formatting, never f-strings: the masking filter works on the arguments.
- `print()` is forbidden; `ruff`'s `T20` enforces it. It would bypass the masking filter.
- The token never reaches a log, in any form. Startup logs `token present (N characters)`.
- The `plexapi` logger never rises above `WARNING`, under any `LOG_LEVEL`.
- Every pass emits a `summary:` line, including failed ones. A silent container is indistinguishable
  from a dead one.

### Instrumenting for DEBUG

`LOG_LEVEL=DEBUG` has one job: answer "why was this show removed?" without reading code. Every show
gets one line with its title, GUID, match method, `ratingKey`, episode counts and verdict. If that
question cannot be answered from the logs, the missing log **is** the bug.

## Testing without a Plex server

`pytest`, `tests/test_*.py`. **No test touches the network.**

The decision logic is tested against plain dicts. Everything else uses the doubles in
[`tests/conftest.py`](../../tests/conftest.py), which imitate only the surface the code actually uses.
Three things about them worth knowing before writing a new test:

- **`FakeAccount` records `added` and `removed` in order**, so a test can assert on what was written
  and — more importantly — on what was **not**. Most of the safety rules are assertions that a list is
  empty.
- **`FakeServer.history` mirrors the server's contract**: newest first, and `mindate` is a *strict*
  comparison. An entry exactly on the watermark must not come back, or the same view would trigger a
  pass forever.
- **The `no_backoff` fixture is autouse** and neutralises `time.sleep`. Without it every failure path
  costs 20 seconds of suite time.

Two verified `plexapi` behaviours the doubles reflect:

- `unwatched()` is `viewCount == 0`. An episode left half-watched (`viewOffset > 0`, `viewCount == 0`)
  is unwatched, so a partially watched show still counts as having something to watch.
- Neither `watched()` nor `unwatched()` sorts. Doubles should return lists **deliberately out of order**
  so a test catches a forgotten sort.

### What the tests must cover

One test per domain rule in `CLAUDE.md`, with particular attention to the ones that prevent data loss:

- a `None` verdict never causes a removal
- a partial failure writes nothing at all
- the brake refuses an oversized plan, and refuses emptying the watchlist regardless of the limit
- a corrupt state file raises instead of starting empty
- pre-release Portuguese status values still load
- a hand-removed show is forgotten and never resurrected
- the token is masked in messages, in arguments and in exception text
- `Unauthorized` is not swallowed by the `BadRequest` clause
- an empty plan calls no write API

## Checklist before calling a change done

- [ ] `pytest -q` green, with a test for the new behaviour written first
- [ ] `ruff check .` and `ruff format --check .` clean
- [ ] No `print(`, no f-strings in log calls, no new way for the token to be logged
- [ ] Type hints complete, including return types
- [ ] No mutated arguments
- [ ] Functions under 50 lines, nesting at most three deep
- [ ] New thresholds are named constants with a comment saying why that value
- [ ] Every `except` logs and decides
- [ ] Decision logic in `sync.py`, not `main.py`
- [ ] If a design decision changed, an ADR was written and the old one marked superseded
- [ ] If it touches a write path: what happens if this is wrong, and would a dry run reveal it?
