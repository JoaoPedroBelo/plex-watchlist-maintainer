# ADR-006: A Loop in the Entrypoint Instead of Cron

## Status

Accepted. Extended by [ADR-009](./adr-009-watch-check.md), which makes the wait between passes active
rather than a plain sleep.

## Context

The script has to run periodically — by default every 6 hours (`INTERVAL_MINUTES=360`). There are
several ways to schedule that on a system with Docker, and the choice determines how many pieces there
are to fail and where the logs go.

Alternatives considered:

- **`cron` inside the container**: rejected. It requires a second process (`crond`) and usually a
  supervisor to keep it alive, which is exactly the complexity a `slim` image should avoid. `cron` does
  not inherit the container's environment, so the variables have to be re-exported to a file; a `cron`
  job's stdout is not PID 1's stdout, so `docker logs` stops being the observability interface; and
  minute granularity does not sit well with an interval configured by environment variable.
- **A `systemd` timer on the host**: rejected. The container would stop being the unit of deployment:
  there would be unit files outside the repository, dependent on the host distribution, with no
  `docker compose` describing the whole system. It also does not apply inside the container.
- **Host `cron` invoking `docker run`**: rejected. Every run creates and destroys a container, which
  multiplies startup cost, scatters the logs across ephemeral containers, and loses
  `restart: unless-stopped` as a resilience mechanism. It would also mean passing secrets on the command
  line or keeping an `--env-file` outside the compose file.
- **A loop in the entrypoint process itself**: chosen. Fewer pieces, fewer things to fail.

The persistent loop has two consequences the original specification did not handle. The first is that
`restart: unless-stopped` turns any error termination into a **restart cycle**: with an invalid token the
container would restart every few seconds, flooding the logs and hammering Plex's API. That forces an
explicit error policy, recorded in [ADR-007](./adr-007-error-policy.md). The second is that, as PID 1 in
a container, Python does not apply the default signal dispositions: without an explicit handler,
**SIGTERM is ignored**. With the process asleep for 6 hours, `docker stop` waits 10 seconds and then
SIGKILLs — potentially in the middle of a write sequence.

## Decision

The script is a **loop in the entrypoint process itself**: run a pass, wait, repeat. No `cron`, no
supervisor, no external scheduler.

- In `docker compose`: `restart: unless-stopped`, `init: true`, and `logging` with the `json-file` driver
  and `max-size: "10m"` / `max-file: "3"` — without a limit, the logs of a process that never exits grow
  indefinitely.
- **Signals handled explicitly**: handlers for SIGTERM and SIGINT that raise a stop flag. The wait
  happens in **short slices** (`threading.Event().wait()` in blocks of a few seconds), never a 6-hour
  `time.sleep()`. On receiving the signal the process finishes or abandons the current pass and exits
  with code 0. `docker stop` then shuts down cleanly instead of killing mid-write.
- **Mutual exclusion with `fcntl.flock(LOCK_EX | LOCK_NB)`** on a descriptor held open for the process's
  whole life. Never by file existence and never a PID file: `/tmp` survives a container restart
  (`restart: unless-stopped` does not recreate the filesystem) and an orphaned lock would block the
  script forever — hidden state, which is exactly what this rule exists to avoid. With `flock` the kernel
  releases the lock when the process dies, however it dies. If the lock is taken: INFO
  `another run is in progress, exiting` and exit code **0**.
- **A mandatory sign of life**: the `summary:` line is logged on **every** pass, even when nothing
  changes — a silent container is indistinguishable from a dead one. Passes that did not complete log the
  `summary: state=failed ...` variant, and the long authentication wait emits a
  `summary: state=auth-wait ...` line roughly once an hour, so that `grep summary:` keeps working through
  the 6-hour wait.
- **The healthcheck is a Python script inside the image**, not an expression in the `HEALTHCHECK`
  instruction: the instruction is static in the image while `INTERVAL_MINUTES` is a runtime variable. The
  script reads the environment and compares against `/tmp/last_success`. Only successfully completed
  passes write that file (`DRY_RUN` counts as success; a failed pass and the authentication wait do not),
  and its absence during the compose `start_period` is not `unhealthy`.

## Consequences

**Positive:**

- One piece: one process, one PID 1, one stdout. `docker logs -f` is all the observability needed.
- The interval is an environment variable read by the process itself, with no translation into `cron`
  syntax and no re-exporting of the environment.
- Startup cost (authentication, connection, HTTP session) is paid once, not on every run.
- `restart: unless-stopped` covers host failures and Docker restarts with no external scheduler.
- With `flock` and signal handlers, shutdown is clean and there is no hidden state to block future
  starts.

**Negative:**

- A long-lived process accumulates the problems of long-lived processes: memory leaks, stale HTTP
  sessions, objects holding state frozen at fetch time. That is why every pass re-reads everything and
  caches no domain objects.
- Scheduling is by **interval since the end of the previous pass**, not at a fixed time. Runs drift over
  the days, and there is no way to say "every day at 07:00" without extra code.
- Changing `INTERVAL_MINUTES` requires recreating the container; there is no configuration reload.
- The persistent loop is what makes the error policy in [ADR-007](./adr-007-error-policy.md) mandatory:
  without it, `restart: unless-stopped` converts any error into a restart cycle.
- Sliced sleeping and signal handlers are complexity that `cron` would have given for free.
