---
description: Run the full checks against the current state of the code. Use before committing or opening a PR.
---

# Verify

Run the full verification against the current state of the repository.

## Instructions

Run in this order. Stop on critical failures.

1. **Lint** — `ruff check .`
2. **Format check** — `ruff format --check .`
3. **Test suite** — `pytest -q --cov=main --cov=sync --cov-report=term-missing`
4. **Print audit** — `grep -rn 'print(' --include='*.py' .`, excluding `test_*.py`. Any `print(` in
   `main.py` or `sync.py` is a failure: it bypasses the token masking filter.
5. **Token leak audit** — search for `X-Plex-Token` and for assignments to `PLEX_TOKEN` across `*.py`,
   `*.yml` and `*.md`. Only masked occurrences (`X-Plex-Token=***`) and environment reads are
   acceptable. Confirm the `plexapi` logger is still capped at WARNING.
6. **Ignore audit** — confirm nothing holding real data is tracked: the environment file, `data/` and
   `backups/` must all be ignored. `git status --short --ignored` shows the state.
7. **Compose config** — `docker compose config`, which validates syntax and interpolation without
   starting anything.
8. **Image sanity** — `docker build -t verify:local .` and then run it with no configuration. It must
   exit **4** with `PLEX_TOKEN is missing`. This is the cheapest proof that every module `main.py`
   imports is actually inside the image; a missing `COPY` shows up here and nowhere else.
9. **Git status** — show uncommitted changes.

## Output format

```
VERIFY: [PASS/FAIL]

Lint:       [OK/X problems]
Format:     [OK/X files]
Tests:      [X/Y passed]
Coverage:   [XX%]
Prints:     [OK/X occurrences]
Token:      [OK/X leaks]
Ignored:    [OK/X tracked files holding real data]
Compose:    [OK/error]
Image:      [OK exit 4/error]

Ready for PR: [YES/NO]
```

Coverage below 80% is a FAIL. A single token leak is a FAIL regardless of everything else. A tracked
file containing a real watchlist or a real token is a FAIL and needs history rewriting, not just a
delete.

## Modes

$ARGUMENTS may be:

- `quick` — lint + format only
- `full` — every check (default)
- `pre-commit` — lint + format + tests + token audit + ignore audit
