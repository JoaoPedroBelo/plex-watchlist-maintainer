---
globs: **/*.py
---

# Python rules (Python 3.12)

- **Two modules, and the split is deliberate.** `sync.py` holds the decision and is **pure**: plain
  data in, a plan out, no network, no clock, no `plexapi` types. `main.py` holds everything else. Do
  not put decision logic in `main.py`, and do not let `sync.py` grow an import of anything that talks
  to the outside world — that split is what makes the data-loss rules testable without a server.
  `healthcheck.py` is standard library only and imports nothing from either.
- **If `main.py` passes 1200 lines, discuss splitting it in an ADR** rather than doing it silently.
- **Type hints are mandatory** on every signature, including the return type. Explicit `-> None` when
  it returns nothing.
- **No mutation of arguments** — never alter lists, dicts or sets received. Return new structures; use
  `frozenset`/tuples where it fits. `sync.py` returns frozen dataclasses for this reason.
- **Functions under 50 lines**, one responsibility each. `main()` orchestrates; it does not decide.
- **Early return instead of nesting** — at most three levels of indentation inside a function.
  Validate and leave at the top.
- **Never swallow an exception silently** — `except: pass` and `except Exception: return None` are
  forbidden. Every caught exception produces a log record at the right level and an explicit decision
  (retry, no verdict for this show, abandon the pass).
- **`None` is not `False`.** In this codebase a `None` verdict means "could not be judged" and must
  never take the same branch as "nothing left to watch". Write the comparison explicitly.
- **Never log secrets** — not `PLEX_TOKEN`, not URLs containing `X-Plex-Token`, not truncated. See the
  `logging` skill.
- **Lazy `%s` formatting in log calls**, never f-strings: the masking filter works on the arguments.
- **Configuration validated at startup** — booleans accept `{true,1,yes,on}` / `{false,0,no,off}`
  case-insensitively; anything else is a configuration error. Integers are validated against a
  minimum. Never use `bool(os.getenv(...))`: `bool("false")` is `True`.
- **Named constants** in `UPPER_SNAKE_CASE` at the top of the file. No magic numbers:
  `AUTH_BACKOFF_SECONDS`, `RETRY_BACKOFF_SECONDS`, `SEASON_SPECIALS`, `DEFAULT_POLL_MINUTES`,
  `SLOW_ITERATION_FLOOR_SECONDS`.
- **Bind loop variables in closures** — `lambda i=item: account.addToWatchlist(i)`. Without the default
  argument every retry closure captures the last item of the loop.
- **`ruff` is both linter and formatter** — `ruff format .` and `ruff check .` must come back clean. No
  `black`, no `flake8`, no `isort`.
- **`pytest` for everything** — `test_*.py`, one test per domain rule. The doubles (`FakeShow`,
  `FakeSection`, `FakeServer`, the two-page watchlist stub) live in `tests/conftest.py`.
- **No dependencies beyond `plexapi==4.18.2`** (and `requests`, which comes along with it and is used
  directly for the notification webhook). Adding one requires an ADR.
- **`print()` is forbidden** in production code — everything goes through `logging`, or the masking
  filter does not apply. `ruff` enforces this with `T20`.
