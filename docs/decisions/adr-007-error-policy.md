# ADR-007: Error Policy by Class Inside the Loop

## Status

Accepted. Amended by [ADR-010](./adr-010-watchlist-as-output.md): the rules that used to protect the
playlist now protect the watchlist, and the playlist-deletion rules are gone. The error classification
itself is unchanged.

## Context

The script is a persistent loop with `restart: unless-stopped`
([ADR-006](./adr-006-loop-in-the-entrypoint.md)). In that configuration, how an error is handled has
disproportionate consequences: terminating on error produces a restart cycle. With an invalid token that
means restarting every few seconds indefinitely, flooding the logs and hammering Plex's API — hostile to
Plex's service and useless to the user, because nothing will change without human intervention.

At the same time there are errors where terminating **is** right: if `PLEX_TOKEN` is missing, the
container should be visibly stopped rather than pretending to work.

Alternatives considered:

- **Let any exception propagate and rely on Docker's `restart`**: rejected. It is the anti-pattern above.
  A network outage at three in the morning turns into thousands of log lines and thousands of failed
  requests.
- **Never terminate, treating everything as transient**: rejected. A configuration error would be
  invisible: `docker ps` would show `up`, the user would assume it works, and nothing would ever change.
- **Notify on every error**: rejected. At the first nightly network blip the user switches notifications
  off and loses the ones that matter. Alert fatigue destroys the channel.
- **Classify errors by class, with defined behaviour per class**: chosen.

## Decision

Every error is classified into one of four classes, with fixed behaviour. The general rule: **the loop
only terminates on a configuration error**; everything else is logged and retried.

- **Transient** (network, timeout, 5xx): **3 attempts** with 5 s, 15 s and 45 s waits, a WARNING carrying
  the attempt number, then give up on the pass and try again on the next one. **Never notify.** The retry
  policy applies to **every** idempotent read — connecting, the watchlist read, the GUID lookup, and
  reading episodes. The original specification gave 3 attempts to the server connection (a documented,
  stable API) and none to the watchlist read, which it itself identified as the single fragile point.
  Watchlist writes are the one safe exception: adding a show already present and removing one already
  gone both answer `BadRequest`, so they are idempotent and may be retried.
- **Authentication (401/403)**: ERROR, **notify exactly once**, sleep
  `AUTH_BACKOFF_SECONDS = 6 * 60 * 60` and try again. Do not terminate. The `except` ordering is
  critical: `Unauthorized` is a subclass of `BadRequest` (and `TwoFactorRequired` a subclass of
  `Unauthorized`), so catching `BadRequest` first silently swallows authentication errors and destroys
  this policy. `NotFound` does **not** descend from `BadRequest` and needs its own clause. Because it is
  not verified whether *Discover* answers 401 for an invalid token, there is **second-level defensive
  detection**: 3 consecutive passes where the watchlist read fails or comes back empty with the server
  reachable are reclassified as suspected authentication (`kind="auth-suspected"`), and the
  classification is confirmed with a light call to `plex.tv` (`account.ping()`, which makes a real
  request; `account.username` is an attribute read at construction and validates nothing).
- **Invalid configuration**: ERROR, notify with `kind="config"` naming the variable, and **exit with
  code 4**. Terminating is correct here: nothing will change without intervention. This class covers a
  missing `PLEX_TOKEN`; a missing `PLEX_SERVER_NAME`, or one that does not resolve to a resource on the
  account (it is **always** required, even with `PLEX_BASEURL` — that variable overrides the URL, not the
  server's identity, because the access token for a **shared** server is still resolved through
  `account.resource(name)`); a `TV_LIBRARY` name that does not exist; zero sections of type `show` during
  autodetection; a `LOG_LEVEL` outside the `logging` set; an `INTERVAL_MINUTES` that is not an integer or
  is below 1; and a boolean with an unrecognised value. Configuration errors are only classified as such
  **after** the connection to the server succeeded — an unreachable server is transient and never
  produces exit code 4.
- **Unexpected exception**: ERROR with a stack trace, wait the normal interval, continue. The loop must
  never die over a bug affecting one show.

Two cross-cutting rules complete the policy, because "carry on despite the error" is dangerous when the
output is the user's own curated list:

- **A partial failure writes nothing.** If evaluating at least one show fails after retries, the whole
  plan is **abandoned**: WARNING, and the watchlist is left intact. Without this, a timeout on one show
  would leave it with no verdict, and a naive implementation would read that as "nothing left to watch"
  and remove it — a read failure destroying user data, which is the exact opposite of the intent.
- **No verdict, no write.** A show that could not be judged maps to `None`, and `None` never takes the
  same branch as `False`. A show absent from the server is not a finished show.

Operational notes that are part of the decision:

- The 6-hour wait after a 401 is **its own constant** (`AUTH_BACKOFF_SECONDS`), independent of
  `INTERVAL_MINUTES`. They coincide at the default value (360 minutes) by accident and must not be
  conflated in the implementation: changing the interval must not change the authentication wait.
- The "already notified" flag lives **in memory**, so it resets with the container: a restart can produce
  a second notification for the same problem. That is an accepted limitation; persisting it would mean
  persisting more state.
- The webhook is itself a network call: short timeouts (5 s connect and read), at most 2 attempts,
  failure logged at WARNING and **never fatal**. The "notified" flag is only set when the POST answers
  2xx — set on the attempt instead, an unreachable Home Assistant would cost the user the only
  notification there is.
- Environment booleans accept `{true,1,yes,on}` / `{false,0,no,off}` case-insensitively; any other value
  is a configuration error. The naive read (`bool(os.getenv("DRY_RUN", "false"))`) returns `True` for the
  string `"false"` and would enable `DRY_RUN` by default, with the script never writing and no visible
  error.
- Startup logs the values actually in use, and the token appears only as `token present (N characters)`.

## Consequences

**Positive:**

- The container stays alive on every recoverable error and stops visibly on the ones that need
  intervention.
- There are never restart cycles: the long authentication wait replaces thousands of attempts with one
  every 6 hours.
- Notifications are rare by design (authentication and configuration only), so they keep being read.
- The watchlist is never modified because of a read failure, partial or total. That is the most important
  invariant in the system and it has explicit rules rather than implicit ones.
- The defensive authentication detection covers the unverified assumption about *Discover*'s error code
  without depending on it.

**Negative:**

- The classification is the most complex part of the script, and it is logic that only runs in failure
  scenarios — so it is the easiest place to carry undetected bugs. It requires tests with stubs that
  simulate each class.
- A configuration error introduced **after** startup (the admin renames a library) kills the container
  with code 4, and the user only notices through `docker ps`. That is deliberate, but it means a third
  party's action can stop the service.
- Persistent transient failures are silent by design: with no notification, the only clue is the
  `summary: state=failed ...` line in the logs.
- "Abandon the plan if one show fails" can freeze the watchlist because of a single problematic show,
  until that show becomes readable again.
- The summary line reports the size of the plan rather than confirmed writes, and an idempotent-write
  `BadRequest` is logged at DEBUG. A removal that failed is therefore indistinguishable from one that
  succeeded at `LOG_LEVEL=INFO`.
