# Documentation

Documentation for **Plex Watchlist Maintainer** — a Python script that keeps a Plex watchlist showing
only the shows that still have something left to watch. The watchlist is both the input and the
output; see [ADR-010](./decisions/adr-010-watchlist-as-output.md).

> [!IMPORTANT]
> The project was redesigned. Version 1 kept the watchlist read-only and maintained a separate
> playlist of next-unwatched episodes. ADRs 001, 002, 003, 005 and 008 describe that design and are
> marked as superseded rather than rewritten. **Do not read them as current behaviour.**

## Map

| Folder                             | Contents                                                                        |
| ---------------------------------- | ------------------------------------------------------------------------------- |
| [`architecture/`](./architecture/) | How the pieces fit together, the iteration cycle, topology and sequence diagrams |
| [`decisions/`](./decisions/)       | Architecture Decision Records (ADR-001 … ADR-012)                                |
| [`project/`](./project/)           | Setup, contributing, coding standards, operations runbook                        |

## Start here

- New to the repository? → [`project/setup.md`](./project/setup.md), then
  [`project/contributing.md`](./project/contributing.md)
- Want to understand the system? → [`architecture/overview.md`](./architecture/overview.md)
- Want the topology and the flows? → [`architecture/system-diagram.md`](./architecture/system-diagram.md)
- Writing code? → [`project/coding-standards.md`](./project/coding-standards.md)
- Is the container behaving oddly? → [`project/operations.md`](./project/operations.md)
- Why was X decided? → [`decisions/`](./decisions/)

## Decision index

| ADR                                                             | Subject                             | Status                |
| --------------------------------------------------------------- | ----------------------------------- | --------------------- |
| [001](./decisions/adr-001-watchlist-read-only-input.md)          | Watchlist as a read-only input      | Superseded by 010     |
| [002](./decisions/adr-002-stateless-script.md)                   | Stateless script                    | Superseded by 010     |
| [003](./decisions/adr-003-in-place-reconciliation.md)              | In-place playlist reconciliation    | Superseded by 010     |
| [004](./decisions/adr-004-matching-by-guid.md)            | Matching by GUID                    | Accepted              |
| [005](./decisions/adr-005-choosing-the-episode.md)                | Choosing the episode                | Superseded by 010     |
| [006](./decisions/adr-006-loop-in-the-entrypoint.md)                 | Loop in the entrypoint, not cron    | Accepted              |
| [007](./decisions/adr-007-error-policy.md)                  | Error policy                        | Accepted              |
| [008](./decisions/adr-008-playlist-as-output.md)          | Playlist as the output destination  | Superseded by 010     |
| [009](./decisions/adr-009-watch-check.md)        | Watch check between passes          | Accepted              |
| [010](./decisions/adr-010-watchlist-as-output.md)                 | The watchlist is the output         | Accepted              |
| [011](./decisions/adr-011-corroborating-a-hand-removal.md)        | Corroborating a hand-removal        | Superseded by 012     |
| [012](./decisions/adr-012-never-forget-silently.md)               | Never forget silently               | Accepted              |
