---
globs: {Dockerfile,docker-compose*.yml,.dockerignore}
---

# Docker rules

- **Base image `python:3.12-slim`** — no `alpine` (`musl` causes wheel pain) and not the full variant.
  Pin by minor, never `latest`.
- **Copy every module the entrypoint imports.** `main.py` imports `sync.py`; leaving it out of the
  `COPY` line produced a container that died at startup with `ModuleNotFoundError` and no useful log.
  The CI image job exists to catch exactly this: it builds and runs the image with no configuration and
  requires exit code 4.
- **Non-root user**, with `USER` before the entrypoint. The process needs outbound network, `/tmp` for
  the lock and the healthcheck stamp, and write access to the state directory.
- **Create and `chown` the state directory in the image.** Docker copies the image directory's
  ownership onto a fresh named volume, so without `RUN mkdir -p /data && chown <user>:<user> /data`
  the mount lands root-owned and a non-root process cannot write `state.json`. This failed in
  production with `PermissionError: /data/state.json.tmp`.
- **There is persistent state, and it needs a volume.** The state file is not a cache: losing it makes
  every show the script removed indistinguishable from a hand-removal, so those shows never come back.
  A named volume, and never `down -v` without meaning it.
- **`plexapi` version pinned exactly** — `plexapi==4.18.2` in `requirements.txt`, from `pip freeze`. No
  ranges, no `~=`, no `latest`. Changing the version requires an ADR.
- **No cron.** The loop lives in the entrypoint: run, wait, repeat. Fewer parts, fewer things to fail.
- **`restart: unless-stopped`** in the compose file. A manual stop stays stopped.
- **Handle signals** — Python is PID 1 and by default **ignores SIGTERM**. Install handlers for SIGTERM
  and SIGINT that set a stop flag, and wait in short slices rather than one long `sleep`. Add
  `init: true` in the compose file as a safety net.
- **Log limits are mandatory** — without them the logs grow until the disk does not fit them:
  ```yaml
  logging:
    driver: json-file
    options: { max-size: "10m", max-file: "3" }
  ```
- **`HEALTHCHECK` as a Python script inside the image**, not an inline expression: the interval comes
  from the environment at runtime while the `HEALTHCHECK` instruction is static. It fails when
  `/tmp/last_success` is older than `3 x INTERVAL_MINUTES`.
- **`start_period` in the compose file** >= the duration of the first pass. A missing file during
  `start_period` is **not** unhealthy — only successfully completed passes write `/tmp/last_success`
  (`DRY_RUN` counts as success; a failed pass and the auth wait do not).
- **The token only ever as an environment variable**, read from the environment file by Compose. Never
  `ENV PLEX_TOKEN=`, never `ARG`, never a copied file — each of those pins the secret into an image
  layer forever.
- **The environment file is ignored by both git and Docker** — it must never enter the build context.
  So must `data/` and `backups/`, which hold the user's real watchlist.
- **No exposed ports.** The script is a client, not a server. No `ports:`.
- **`.dockerignore` covers** `.git/`, `.claude/`, `docs/`, `tests/`, `__pycache__/`, `.venv/`, the
  environment files, `data/` and `backups/`. The image carries the modules and `requirements.txt`, and
  nothing else.
- **Unattended updates need a registry.** A locally built image cannot be auto-updated: Watchtower has
  nothing to compare it against. Published images come from the release workflow, and a container that
  should update carries `com.centurylinklabs.watchtower.enable=true`.
- **An environment change needs `--force-recreate`.** The environment is fixed at container creation,
  so a plain `restart` keeps the old values — including an old token.
