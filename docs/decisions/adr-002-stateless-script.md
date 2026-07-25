# ADR-002: A Script With No Persistent State

> [!IMPORTANT]
> **Superseded by [ADR-010](./adr-010-watchlist-as-output.md).** The script is no longer stateless. Persistent state is what makes writing to the watchlist safe, and it is the only thing that tells the script's own removals from the user's.
>
> The text below is kept unchanged as the record of the v1 design. **It does not describe the
> current code.**

## Status

Superseded by [ADR-010](./adr-010-watchlist-as-output.md) on 2026-07-25.

## Context

The script runs indefinitely and reconciles a playlist against the user's watchlist. The design
question is whether it needs memory between runs: recording the shows already processed, the episode
chosen last time, the previous contents of the playlist, or the history of decisions.

All the information needed already exists on the Plex server and is the source of truth: the
watchlist says what is being followed, the view counters say what has already been watched, and the
playlist says what is published. Any local copy of that information is, by definition, a second truth
that can diverge.

The alternatives considered were:

- **SQLite on a volume**: rejected. It brings a schema, migrations, a file to back up, and state that
  can corrupt or drift out of sync with the server. For a script that reconciles two small sets (~30
  shows), the maintenance cost is greater than the problem it solves. And it creates the most
  unpleasant class of bug possible: the script acting on a reality that no longer exists.
- **A JSON state file** (last published set, previous decisions): rejected for the same reasons, with
  the added problem of having no transactions. A container killed halfway through writing the file
  leaves inconsistent state that nobody knows how to repair. Acceptance criterion 17 of the spec
  (kill the container mid-write and re-run) exists precisely to catch this.
- **Recording decisions to avoid repeating work** (a GUID → `ratingKey` match cache): rejected for
  v1. Matching is a cheap *server-side* query, and a cached `ratingKey` goes wrong whenever the admin
  rebuilds the library. Premature optimisation with a correctness risk.
- **No state, converging from scratch on every iteration**: chosen.

## Decision

The script is **stateless**: there is no database, no state file, no domain memory between
iterations.

- Every iteration works out the desired result **from scratch** and converges on it. The algorithm is
  idempotent: running it twice in a row with nothing changed produces `no changes` and zero writes.
- Every iteration **redoes** the authentication and connection steps and re-fetches the watchlist, the
  library items and the playlist. No `MyPlexAccount`, `PlexServer`, `Show` or `Playlist` objects are
  kept between iterations: the watch-state attributes (`viewCount`, `viewedLeafCount`, `isPlayed`) are
  frozen at the moment of the `fetch`, and a reused object would make the playlist never react to
  watched episodes or to new ones — with a symptom indistinguishable from "Plex did not update".
- Only two things legitimately survive an iteration, and neither is domain state: the **HTTP session**
  (reused for efficiency and for the call-counting instrumentation) and the **authentication
  notification flag** already emitted, whose limitation is described in
  [ADR-007](./adr-007-error-policy.md).
- `/tmp/last_success` (the liveness signal for the `HEALTHCHECK`) and the run lock's file descriptor
  are **ephemeral** files, not domain state: if they disappear, the script behaves identically. They
  live in `/tmp` inside the container, deliberately without a volume.
- Nothing of the domain is written to disk. The script's only write is to the playlist, on the server
  (see [ADR-003](./adr-003-in-place-reconciliation.md)).

## Consequences

**Positive:**

- With no persistent state there is no corrupted state, no migrations and no backups to maintain.
- Killing the container at any moment is safe: the next iteration rebuilds everything and converges.
  It is this design that acceptance criterion 17 validates.
- The behaviour is trivially reproducible: the result depends only on the current state of the
  server, not on a local history nobody can inspect.
- Debugging is reading one iteration of logs. There is no "why does the script think this show has
  already gone".
- Updating the image is replacing the container, with no migration steps.

**Negative:**

- Every iteration repeats all the read work, including the GUID matching of every show in the
  watchlist. With ~30 shows and a default interval of 6 hours the cost is irrelevant, but it does not
  scale indefinitely.
- There is no history to consult inside the script: to find out what changed last week, the only
  source is `docker logs` and the summary line (fixed, greppable format, spec §10).
- It is not possible to detect transitions that require memory (for example, "this show came in and
  went out three times today"). That is accepted: no requirement asks for it.
- The authentication notification flag, being in memory, resets with the container and can produce a
  second notification. That is the explicit price of persisting nothing.
