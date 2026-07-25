# ADR-009: A Watch Check Between Passes

## Status

Accepted

## Context

A show the user has just finished only leaves the watchlist on the next full pass. With
`INTERVAL_MINUTES` at its default of 360, that is up to **six hours** between watching the last
episode and the show disappearing from the list. The symptom is visible and irritating: the watchlist
shows as pending exactly what has already been watched, which is the problem this program exists to
solve.

The obvious correction — lower `INTERVAL_MINUTES` — is the wrong one, and it is worth recording why
with numbers measured against a real server rather than with intuition:

| Operation                                  | HTTP requests | Duration |
| ------------------------------------------ | ------------- | -------- |
| Full pass, 177 shows tracked                | 289           | 41.3 s   |
| `history(maxresults=1, mindate=...)`        | 1             | 76-95 ms |

A pass is expensive because every show costs a GUID lookup (`library.search`), so its cost grows with
the size of the state, not with what changed. At a one-minute interval that would be 289 requests and
41 s of work every 60 s, with passes overlapping — `flock` would make them exit immediately, and the
result would be worse than the problem.

Three ways of reacting to the event, instead of discovering it by sweeping, were considered.

**Plex webhooks.** Verified: the account has Plex Pass and the `webhooks` feature is active. But
webhooks are delivered by the PMS, and `account.resources()` reports `owned=False` — the server does
not belong to this user. Beyond the unconfirmed question of whether they fire for shared users at
all, it would require the container to open an HTTP port and listen, which contradicts the
no-exposed-ports rule and turns a client into a server. Rejected on design, not on the open question.

**The PMS websocket** (`PlexServer.startAlertListener`, `server.py:811`). Outbound connection, no
ports, instant notification. It requires the `websocket-client` dependency, which the project does not
have, and it is not verified that a non-owner receives playback notifications on that channel. It is
the technically superior option and remains open: if a one-minute delay ever becomes annoying, this is
where to fix it, with its own ADR for the dependency.

**A cheap question at a high cadence.** The server answers "was anything watched?" far faster than it
answers "what is left to watch?". `/status/sessions/history/all`, sorted `viewedAt:desc` and capped at
one result, is the cheapest question available, and it was confirmed to return the account's own
history for a shared-user token (every entry carrying the same `accountID`).

## Decision

Between two full passes, the loop asks the server every `POLL_MINUTES` (default 1) whether anything
has been watched since the previous pass. If so, the full pass runs immediately instead of waiting out
the rest of `INTERVAL_MINUTES`.

- **The check is never the primary mechanism.** `INTERVAL_MINUTES` still triggers passes on its own.
  The check only brings them forward; nothing depends on it for correctness. New episodes and shows
  added to the watchlist are still discovered by the scheduled pass, because neither produces a
  history entry.
- **Every failure degrades to the plain wait.** If the connection fails, log `WARNING` and wait the
  whole interval. If one check fails, log `DEBUG` and skip it — that costs a minute, not the loop. An
  optimisation that can break the loop is worse than no optimisation at all.
- **No retries on the check.** `with_retries` backs off 5/15/45 s: applied here it would stretch a
  one-minute tick to 65 s and log three warnings a minute against a server that is down, in order to
  speed up something the scheduled pass does anyway.
- **The check does not feed the error policy** of [ADR-007](./adr-007-politica-de-erros.md). A 401
  here neither counts towards the authentication suspicion heuristic nor notifies: the scheduled pass
  is what classifies errors, and it classifies them properly.
- **The watermark advances on every pass**, successful or not, and is taken *before* the pass starts.
  Before, because a 41 s pass is long enough to finish an episode in the middle of, and that view has
  to count. On every pass, because leaving it behind after a failure would make the check fire again a
  minute later on the same view, and a failing server would then be retried every minute instead of
  every interval.
- **The connection is opened once per wait window and dropped when it ends**, which preserves the
  no-carry-over rule: no domain object crosses an iteration. Only the timestamp does, and a timestamp
  has no state that can be frozen at fetch time.
- **Naive local datetimes**, because that is what plexapi returns: `viewedAt` comes from
  `datetime.fromtimestamp()`, and comparing it against an aware datetime raises `TypeError`. Both
  sides are converted in the same process, so the epoch arithmetic is consistent whatever the
  container's timezone. This is the one deliberate exception to the UTC rule, which still applies to
  everything that gets logged.

## Consequences

**Positive:**

- A finished show leaves the watchlist in about a minute instead of up to six hours.
- The expensive pass still runs only when there is a reason for it, rather than by the clock.
- No new dependencies, no exposed ports, no Plex Pass, no admin rights on the server. No domain
  invariant is touched: `run_once()` does not change a line.
- It degrades well: with the server down, the behaviour is exactly what it was before this decision.

**Negative:**

- **More requests per day, not fewer.** With `INTERVAL_MINUTES=360` and `POLL_MINUTES=1`: today that
  is 4 passes, about 1150 requests; it becomes about 1440 checks plus the passes they trigger, call it
  3500 requests a day. That is roughly 4 minutes of server work spread over 24 hours, but it is triple,
  and anyone who wants the opposite raises `POLL_MINUTES` (at 5, about 2300).
- **Any playback triggers a pass**, not just shows on the watchlist. A film counts. Filtering by
  library would cost more requests than the pass it would avoid.
- It only reacts to what the server records in its history. Playback on another server, or marking
  something watched by a route that writes no history, still depends on the scheduled pass.
- One more configuration variable, and one whose interaction with `INTERVAL_MINUTES` has to be
  explained.
- The latency is about a minute, not instant. If that is not good enough, the answer is the websocket,
  not lowering `POLL_MINUTES` further.
