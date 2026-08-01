# Setup

Getting from a clone to a container that maintains your watchlist. Read
[ADR-010](../decisions/adr-010-watchlist-as-output.md) first if you want to know what it will do to
your watchlist before it does it.

> [!WARNING]
> **This script removes shows from your Plex watchlist.** There is no undo and no automatic backup.
> Step 5 is a dry run for exactly this reason — do not skip it.

## Prerequisites

| Requirement                            | Detail                                                                              |
| -------------------------------------- | ----------------------------------------------------------------------------------- |
| A Plex account with a watchlist         | The watchlist lives in Plex's *Discover* service, at account level                    |
| A Plex **account** token                | Not a server token. Step 3, and it is the number one setup mistake                   |
| A show library using `Plex TV Series`   | Step 1. With other agents the GUIDs will not match and nothing gets tracked          |
| `Sync Watch State and Ratings` enabled  | The script decides what to remove from watch state. If it does not sync, it is wrong |
| Docker + Docker Compose                 | Runs on `python:3.12-slim` as a non-root user                                        |

## Step 0 — Try to solve it without code

Ask the server admin to raise `Weeks to consider for On Deck and Continue Watching` (16 by default)
and the maximum number of shows in Continue Watching. Both live in `Settings > Server > Library`.

**If that solves your problem, stop here.** A container in a loop that writes to your watchlist is
more moving parts, and more risk, than a checkbox on the server.

## Step 1 — Confirm the metadata agent

The library must use the `Plex TV Series` agent. Matching is by GUID and only by GUID
([ADR-004](../decisions/adr-004-matching-by-guid.md)), and legacy or third-party agents produce GUIDs
that do not correspond to the `plex://show/...` identity the watchlist carries.

Symptom if this is wrong: `matched=0` with a non-empty watchlist. Nothing is written in that case, by
design.

## Step 2 — Get an account token

The script needs a **Plex account token**, not a server token. This distinction is the number one
source of setup errors.

The account token authenticates against `plex.tv` and is what grants access to the watchlist
(`account.watchlist()`). A server access token authenticates against one specific Plex Media Server
and **will not work** — startup fails at the watchlist read.

> **Careful with the widely repeated recipe.** "Open an episode → `Get Info` → `View XML` and read
> `X-Plex-Token` from the URL" typically gives you the access token for *that server*, not the
> account token. Followed literally, it hands you the wrong token.

### The correct procedure

Do the `View XML` from an item in the **Plex catalogue** (`Movies & Shows` / Discover), not from an
item on a personal server:

1. Log in to `app.plex.tv`.
2. Go to `Movies & Shows` — the Plex catalogue, not one of your server's libraries.
3. Open a title, context menu → `Get Info` → `View XML`.
4. The `X-Plex-Token` parameter in the URL of the page that opens is the account token.

If that is ambiguous, extract it once with credentials and then use only the token:

```python
from plexapi.myplex import MyPlexAccount

account = MyPlexAccount("user@example.com", "password")
print(account.authenticationToken)
```

Run that interactively, copy the token, and forget the password. Do not leave credentials in any
file, and do not configure the script with a username and password — reauthenticating twice a year is
a small price for not storing your account password on disk.

### Token safety

- The token is equivalent to an account password.
- It lives in `.env`, which is in `.gitignore`. Never commit it.
- It never appears in the logs: a filter replaces `X-Plex-Token=<value>` with `X-Plex-Token=***` in
  everything written, including exception messages. Startup logs only
  `token present (N characters)`.
- The `plexapi` logger never rises above `WARNING`, not even with `LOG_LEVEL=DEBUG`, because it builds
  URLs containing `?X-Plex-Token=...`.

A token that does not resolve is a **configuration error** — ERROR, a notification with
`kind="config"`, exit code 4 — not a transient one. That is deliberate: a wrong token treated as
transient means infinite silence and a user who never learns the setup is broken.

## Step 3 — Fill in `.env`

```bash
cp .env.example .env
```

`PLEX_TOKEN` and `PLEX_SERVER_NAME` are the only required values. `.env.example` documents every
other option and why it exists. Two worth setting deliberately:

- `PLEX_BASEURL` — the server's local URL, to avoid the Plex relay. It does **not** replace
  `PLEX_SERVER_NAME`: the server's access token is still resolved through the name.
- `MAX_REMOVALS_PER_RUN` — leave it at the default of 25 once you are past the first pass. It is the
  brake that stops a bad read from emptying your watchlist. `0` lifts the per-pass limit only: a plan
  that would remove *every* item is refused whatever this is set to.
- Expect to raise it once, deliberately, for the first real pass: everything on the watchlist you
  have already watched comes out at once, which is normally well above 25.

## Step 4 — Back up your watchlist

There is no automatic backup, and the script writes to the watchlist. If you want a way back, export
the list yourself now — even a screenshot is better than nothing.

## Step 5 — First run, dry

```bash
DRY_RUN=true LOG_LEVEL=DEBUG docker compose up
```

Nothing is written in this mode. Read the output before going further.

### The startup diagnostics

```
startup diagnostics: 44 on the watchlist, 177 matched, 43 with something to watch, 177 tracked in the state file
```

- **`on the watchlist`** — what Plex returned. If this is 0 and your watchlist is not empty, the token
  is probably a server token.
- **`matched`** — how many got a verdict. This counts shows in the watchlist *plus* shows the state
  records as previously removed, so on a fresh install it equals the watchlist size.
- **`with something to watch`** — of those, how many still have unwatched episodes.
- **`tracked`** — how many shows are in the state file.

### What to check before enabling writes

Every line prefixed `[dry-run] -` is a show it would **remove**. Read that list properly:

- Are they genuinely finished? A show you have fully watched should be there.
- Is anything there that you have *not* finished? That points at watch state not syncing, or the
  wrong library.
- Is the list implausibly long? The brake will refuse it, but understand why before overriding.

Lines prefixed `[dry-run] +` are shows it would add back, and `~` marks shows it considers
hand-removed and will forget permanently.

### If `matched=0` with a non-empty watchlist

In order of likelihood: the token is a server token, not an account token; the libraries do not use
the `Plex TV Series` and `Plex Movie` agents; `TV_LIBRARY` or `MOVIE_LIBRARY` names a library that
does not hold these items. Nothing is written in this state.

If only the *films* go unmatched, the movie half is the one to check: the startup line reports the
resolved libraries per type, and `movie: (none)` there is the whole answer.

## Step 6 — Enable writes

```bash
docker compose up -d
docker compose logs -f
```

Watch the first pass complete, then confirm against the Plex app that the removals match what the dry
run predicted.

> The summary line's `-N` reports the **plan**, not confirmed writes. To verify a removal really
> landed, look at the watchlist itself.

## Step 7 — Notifications (optional)

Set `NOTIFY_WEBHOOK_URL` to receive a POST on authentication and configuration errors only —
never on transient ones, because the first network blip at three in the morning is when notifications
get switched off and then the ones that matter are lost.

```json
{ "level": "error", "kind": "auth", "message": "...", "host": "plex-watchlist-maintainer" }
```

`kind` is one of `auth`, `auth-suspected`, `config`, so a Home Assistant automation can discriminate.

## Expected maintenance

- **Reauthenticate roughly twice a year.** A Plex account token expires; the script notifies once and
  then waits 6 hours between attempts rather than hammering the API. Procedure in
  [operations](./operations.md).
- **Do not lose the state file.** It is not a cache. Under Docker it is on a named volume; keep it
  that way. Losing it means every show the script removed becomes indistinguishable from a
  hand-removal, and none of them ever come back.
