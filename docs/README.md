# Documentation

Documentation for **Plex Watchlist Maintainer** — a Python script that keeps a Plex watchlist showing
only the shows that still have something left to watch. The watchlist is both the input and the
output; see [ADR-010](./decisions/adr-010-watchlist-as-output.md).

> [!IMPORTANT]
> The project was redesigned. Version 1 kept the watchlist read-only and maintained a separate
> playlist of next-unwatched episodes. Documents describing that design are marked, and are kept as a
> record rather than rewritten: the functional spec, the implementation plan, and ADRs 001, 002, 003,
> 005 and 008. **Do not read them as current behaviour.**

## Map

| Folder                             | Contents                                                                        |
| ---------------------------------- | ------------------------------------------------------------------------------- |
| [`architecture/`](./architecture/) | How the pieces fit together, the iteration cycle, topology and sequence diagrams |
| [`decisions/`](./decisions/)       | Architecture Decision Records (ADR-001 … ADR-010)                                |
| [`project/`](./project/)           | Setup, contributing, coding standards, operations runbook                        |
| [`plans/`](./plans/)               | Historical: the task-by-task v1 implementation plan                              |
| [`specs/`](./specs/)               | Historical: the v1 functional spec and the corrections applied to it             |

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
| [001](./decisions/adr-001-watchlist-somente-leitura.md)          | Watchlist as a read-only input      | Superseded by 010     |
| [002](./decisions/adr-002-script-stateless.md)                   | Stateless script                    | Superseded by 010     |
| [003](./decisions/adr-003-reconciliacao-in-loco.md)              | In-place playlist reconciliation    | Superseded by 010     |
| [004](./decisions/adr-004-emparelhamento-por-guid.md)            | Matching by GUID                    | Accepted              |
| [005](./decisions/adr-005-escolha-do-episodio.md)                | Choosing the episode                | Superseded by 010     |
| [006](./decisions/adr-006-loop-no-entrypoint.md)                 | Loop in the entrypoint, not cron    | Accepted              |
| [007](./decisions/adr-007-politica-de-erros.md)                  | Error policy                        | Accepted              |
| [008](./decisions/adr-008-destino-playlist-vs-lists.md)          | Playlist as the output destination  | Superseded by 010     |
| [009](./decisions/adr-009-watch-check.md)        | Watch check between passes          | Accepted              |
| [010](./decisions/adr-010-watchlist-as-output.md)                 | The watchlist is the output         | Accepted              |
