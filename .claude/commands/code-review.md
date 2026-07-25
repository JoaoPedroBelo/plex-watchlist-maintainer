---
description: Review the current changes against the Plex domain invariants and the error policy
allowed-tools: Bash, Read, Grep, Glob, Agent
model: sonnet
---

Orchestrate a review of the current changes with the `code-reviewer` agent.

## Steps

1. Run `git diff --stat` for an overview of what changed.
2. Identify what was touched and which rules apply:
   - `main.py` → the invariants in `.claude/rules/plex-api.md` **and** the style rules in
     `.claude/rules/python.md`
   - `sync.py` → the decision rules; every branch of `plan_sync` needs a test
   - `test_*.py` → coverage of the domain rules in `CLAUDE.md`
   - `Dockerfile`, `docker-compose*.yml` → `.claude/rules/docker.md`
   - `docs/decisions/` → coherence with the accepted ADRs. A superseded ADR is marked, never edited
3. Launch the `code-reviewer` agent for the full review.
4. Present the results by severity: blockers first, then things worth raising, then style.

## Check order

Check in this order — the first items destroy user data, the last are style.

1. **Token leaks** — unmasked `X-Plex-Token`, the `plexapi` logger raised above WARNING, `PLEX_TOKEN`
   logged even truncated, a token baked into an image layer or a committed file
2. **A write without a verdict** — a show with a `None` verdict must never be removed. Anything that
   collapses `None` and `False` is a blocker
3. **A read failure that stops aborting the plan** — one unevaluable show must make the whole pass
   write nothing
4. **The removal brake** — weakened, bypassed, or its "would remove everything" guard removed
5. **State handling** — a corrupt file must raise rather than start empty; writes must be atomic; the
   pre-release Portuguese status mapping must keep loading
6. **Resurrecting a hand-removed show** — recorded as `in_watchlist` and now absent means the user
   removed it; it must be forgotten permanently
7. **Matching** — GUID only, never by title, with the `librarySectionID` filter intact
8. **`except` ordering** — `Unauthorized` before `BadRequest`, `NotFound` with its own clause
9. **Error policy** — transient retries with 5/15/45 s backoff and never notifies; auth notifies once
   and waits `AUTH_BACKOFF_SECONDS`; configuration notifies and exits 4; the loop never dies over a bug
   in one show
10. **Configuration parsing** — booleans against the explicit value sets, never `bool(os.getenv(...))`;
    integers validated with a minimum
11. **Logs** — the literal formats, UTC timestamps with a `Z` suffix, a `summary:` line on every pass
    including failed ones, messages in English
12. **Tests** — one per domain rule, and a behaviour change with no test is suspicious
13. **Python style** — type hints, functions under 50 lines, early return, no argument mutation, no
    `print(`

If everything passes, confirm the changes are ready to commit.
