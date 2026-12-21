# Contributing

Contributions are welcome. Be aware of what this program does before changing it: it **removes shows
from a user's Plex watchlist**, with no undo and no automatic backup. The rules below are not
ceremony — most of them exist because a specific failure was possible or actually happened.

## Setting up

```bash
git clone https://github.com/JoaoPedroBelo/plex-watchlist-maintainer.git
cd plex-watchlist-maintainer

python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt

.venv/bin/python -m pytest -q      # should be green before you change anything
```

You do **not** need a Plex server to work on this. The decision logic in `sync.py` is pure and tested
against plain data, and everything in `main.py` is tested with fakes from `tests/conftest.py`. If you do
have a server, `DRY_RUN=true` is the only safe way to point the code at it.

## Before writing code

1. **Read `CLAUDE.md`.** It holds the domain invariants. They are short, and each one corresponds to a
   way this program can destroy data.
2. **Check the ADRs**, and check their **status**: six of the twelve are superseded. `docs/README.md` has
   the index. The superseded ones describe version 1 — do not design from them.
3. **Work out whether you need an ADR** (see below).
4. **Never assert `plexapi` behaviour from memory.** Read the installed 4.18.2 source and cite
   `file:line`. The original spec was wrong about this API more than once, and each mistake was a bug.

## Workflow

### TDD, mandatory

Write the failing test first. This is not a preference here: the invariants are all about what must
*not* happen, and the only way to know a guard works is to watch it fail without it.

```bash
.venv/bin/python -m pytest -q tests/test_sync.py    # red
# implement
.venv/bin/python -m pytest -q tests/test_sync.py    # green
```

Decision logic goes in `sync.py` and is tested with plain dicts. If a rule is hard to test, it is
probably in the wrong module.

### Verify before committing

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
```

CI runs the same three, plus a build of the image which it then runs with no configuration and requires
to exit 4. That last one exists because a module missing from the Dockerfile's `COPY` line is invisible
to every other check.

## Commits

Conventional commits with a mandatory scope:

```
<type>(<scope>): <description in English, imperative>

<body: why, not what. What is in the diff>
```

- **Types**: `feat`, `fix`, `refactor`, `docs`, `test`, `chore`, `perf`, `ci`
- **Scopes**: `core`, `plex`, `docker`, `docs`, `tests`, `ci`
- **Never add AI attribution** anywhere — not in commits, not in PR descriptions, not in comments.

```
feat(plex): treat specials as unwatched when INCLUDE_SPECIALS is set
fix(core): never remove a show whose verdict is None
docs(core): supersede ADR-001 now that the watchlist is written to
```

## Branches

`feat/<slug>` or `fix/<slug>`, in English. A push to `main` runs the checks and nothing else — it does
**not** publish an image.

## Releasing

Publishing is driven by tags, and the tag is created for you. To ship what is on `main`:

1. Bump `VERSION` in `main.py` and `version` in `pyproject.toml` to the same value, in a pull request.
2. Merge it. `publish.yml` sees the new version, creates the `v<version>` tag and the GitHub Release
   with generated notes, and starts the tests on the tag. Never push the tag by hand.
3. On that tag, the `publish` job builds and pushes `:<version>`, `:<major>.<minor>`, `:latest` and
   `:sha-<short>` to GHCR, but only after the tests and the image check pass.
4. Edit the Release to summarise what changed for users.

The deployed container follows `:latest`, so step 3 is what reaches production — on Watchtower's next
pass, which is once a day. Nothing goes out because a commit landed on `main`.

## When to write a new ADR

Write one when the change alters a design decision, not when it alters code. Always needed for:

- changing or unpinning a dependency, or adding one
- changing where state lives, or its format
- changing the matching strategy
- changing how the verdict is reached
- changing the error policy
- **adding any new write to the user's watchlist**

Not needed for a bug fix, a refactor with no behaviour change, or an implementation detail.

### Superseding

**Never edit an ADR to make it agree with new code.** That destroys the record of why the old decision
was made, which is the only thing an ADR is for. Instead:

1. Write the new ADR with the next free number, never reusing one.
2. In its `## Status`, list what it supersedes.
3. In each superseded ADR, replace the status and add a banner at the top pointing forward. Leave the
   body untouched.

ADR-010 and the five it supersedes are the worked example.

### Format

```markdown
# ADR-NNN: Title in English

## Status

Accepted / Superseded by `[ADR-NNN](./adr-nnn-slug.md)`

## Context

What forced a decision. The alternatives considered, each with why it was rejected — a rejected
alternative with no reason is the part future readers will need and not find.

## Decision

What was decided, concretely enough to check code against.

## Consequences

**Positive:** what this buys.

**Negative:** what it costs. Be honest here. An ADR with no negatives has not been thought through, and
the negatives are what the next person needs when they come to supersede it.
```

## Language

- **English** for all prose, documentation, comments, log messages and identifiers. The project was
  written in European Portuguese and translated when it was published; there is no Portuguese left.
- The superseded ADRs are in English, but their bodies describe the v1 design. Do not edit them to agree
  with the current code — superseding means marking, not rewriting.
- Log timestamps in UTC with a `Z` suffix.
- No emojis outside the README.

## What never to do

- **Remove a show that has no verdict.** `None` means "could not judge", not "finished".
- **Let a read failure cause a write.** If one show cannot be evaluated, the whole plan is abandoned.
- **Weaken the removal brake**, including its "would remove everything" guard.
- **Start with an empty state when the state file is corrupt.** That silently turns every
  script-removed show into a hand-removal, and none of them ever come back.
- **Resurrect a show the user removed by hand.**
- **Match by title.**
- **Log the token**, in any form, or raise the `plexapi` logger above `WARNING`.
- **Catch `BadRequest` before `Unauthorized`.**
- **Swallow an exception.** Every `except` logs and decides.
- **Commit the environment file**, `data/` or `backups/`. They hold a real token and a real watchlist.
- **Edit a superseded ADR** to make it agree with the code.
