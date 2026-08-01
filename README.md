# Plex Watchlist Maintainer

[![Built with Claude Code](https://img.shields.io/badge/Built%20with-Claude%20Code-6B4FBB?style=for-the-badge&logo=claude&logoColor=white)](https://claude.ai/code)
[![Tests](https://img.shields.io/github/actions/workflow/status/JoaoPedroBelo/plex-watchlist-maintainer/tests.yml?style=for-the-badge&label=Tests)](https://github.com/JoaoPedroBelo/plex-watchlist-maintainer/actions/workflows/tests.yml)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![python-plexapi](https://img.shields.io/badge/python--plexapi-4.18.2-E5A00D?style=for-the-badge&logo=plex&logoColor=black)](https://github.com/pkkid/python-plexapi)
[![Docker](https://img.shields.io/badge/Docker-compose-2496ED?style=for-the-badge&logo=docker&logoColor=white)](https://docs.docker.com/compose/)
[![License](https://img.shields.io/github/license/JoaoPedroBelo/plex-watchlist-maintainer?style=for-the-badge)](LICENSE)
[![Maintainer](https://img.shields.io/badge/Maintainer-%40JoaoPedroBelo-blue?style=for-the-badge)](https://github.com/JoaoPedroBelo)

---

Keeps your Plex watchlist showing **only what still has something left to watch** — shows *and* films. A show
you have caught up on drops off by itself; the moment a new episode lands on the server, it comes back. A film
you have watched drops off too, and comes back if you ever mark it unplayed.

The watchlist stops being a wish list you have to curate by hand and becomes an accurate answer to "what can I
actually watch right now".

## ✨ Features

- **📋 Self-maintaining watchlist**: items with nothing left to watch are removed, items that gain something are put back
- **🎬 Movies and shows alike**: both halves of the watchlist are maintained by the same rules
- **🙅 Respects your choices**: an item *you* removed by hand never comes back on its own
- **🔍 Exact GUID matching**: watchlist entries are matched to library items by Plex GUID, never by title
- **🧪 Dry run mode**: `DRY_RUN=true` logs every add and remove it would make and writes nothing
- **🛑 Safety brake**: a bad read cannot empty your watchlist — `MAX_REMOVALS_PER_RUN` aborts the iteration instead
- **🔒 Token never logged**: `X-Plex-Token` is masked in every log line, including exception text
- **📊 One greppable summary line** per iteration, timestamped in UTC
- **🐳 Single container**: no database, no web UI, no cron, non-root, healthchecked

## 🎯 The problem

Plex's own `Continue Watching` only considers episodes watched inside a time window — **16 weeks by default**
— and caps how many shows it displays. A show you left halfway five months ago vanishes from it even though it
still has unwatched episodes. Both settings live in `Settings > Server > Library` and **only the server admin**
can change them, which is no help if you are watching on someone else's server.

The watchlist has the opposite problem: it never forgets, so it fills up with shows you have already finished
and shows you might watch one day, mixed together with no way to tell them apart.

This script makes the watchlist mean one thing: **there is something here to watch**.

> **Before installing this:** ask the admin to raise the `Weeks to consider for On Deck and Continue Watching`
> setting and the maximum number of shows. **If that solves your problem, do not run this.** A container in a
> loop is more moving parts than a checkbox on the server.

## ⚙️ How it works

```
Plex Watchlist  <──(read + write)──>  script  <──(read)──  Plex library
   [INPUT & OUTPUT]                                          [WATCH STATE]
                                         │
                                         └── state.json  [what the script removed]
```

Three rules drive everything, and none of them asks whether the item is a show or a film:

1. An item with nothing left to watch comes **out** of the watchlist.
2. An item that gains something to watch goes **back in** — a new episode, or a film marked unplayed.
3. An item **you** removed by hand is left alone, and never returns until you add it again.

| Your action                                | Effect                                      |
| ------------------------------------------ | ------------------------------------------- |
| Add a show or film to the watchlist        | The script starts tracking it               |
| Remove it from the watchlist yourself      | Recorded as yours — it will not come back    |
| Watch the last available episode           | The show leaves the watchlist               |
| Watch a film                               | The film leaves the watchlist               |
| Mark a film unplayed                       | The film returns to the watchlist           |
| Mark a show watched at show level          | Plex drops it itself; still tracked, so it comes back |
| A new episode arrives on the server        | The show returns to the watchlist           |

Rule 3 applies only to something you removed **while it still had something to watch** — that is the one
gesture that can only have been you. An item that leaves the watchlist already finished is treated as the
script's own removal and keeps being tracked, so a later season still brings it back. And when the script
cannot tell which happened, it decides nothing and asks again next pass rather than guessing.

Nothing is ever erased: a hand-removal is written into the state file as such, so you can see what left and
when, and put it back if the script got it wrong.

Rule 3 is why there is a state file. To put something back, the script has to keep looking at items that are no
longer in the watchlist — so the watchlist alone cannot be the record of what to track. The state file is also
the only thing that distinguishes "the script removed it because it was finished" from "the user pressed
Remove". **It is not a cache. Lose it and the items the script removed stop coming back.**

Each iteration reads the watchlist, matches every tracked item to the library by GUID, asks the server whether
anything is unwatched, converges the watchlist, then waits `INTERVAL_MINUTES` and repeats.

That wait is not idle. A full pass is expensive — every tracked item costs a GUID lookup, so a 177-show state
is 289 requests and about 41 seconds, and tracking films as well roughly doubles that — which is why it cannot
simply run every minute. So during the wait the script asks one cheap question every `POLL_MINUTES`: *has this
account watched anything since the last pass?* That is a single request capped at one result, measured at
76-95 ms. When the answer is yes, the pass runs immediately. What you just finished leaves the watchlist in
about a minute instead of up to `INTERVAL_MINUTES`, and the expensive pass still only runs when there is a
reason for it.

## 📋 Requirements

| Requirement                             | Detail                                                                                                     |
| --------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| A Plex account with a watchlist         | The watchlist lives in Plex's *Discover* service, at account level                                          |
| A Plex **account** token                | Not a server token. See [setup](docs/project/setup.md)                                                      |
| Libraries on the Plex agents            | `Plex TV Series` and `Plex Movie`. With legacy or third-party agents the GUIDs will not match and nothing gets tracked |
| Docker + Docker Compose                 | Runs on `python:3.12-slim` as a non-root user                                                               |
| `Sync Watch State and Ratings` enabled  | This script decides what to remove based on watch state. If watch state does not sync, its decisions are wrong |

> ⚠️ **Careful:** marking a show as watched **manually at show level** removes it from the watchlist as a side
> effect of Plex's own behaviour, not this script's. Watching normally does not.

## 🚀 Quick Start

```bash
git clone https://github.com/JoaoPedroBelo/plex-watchlist-maintainer.git
cd plex-watchlist-maintainer

cp .env.example .env
# edit .env: PLEX_TOKEN and PLEX_SERVER_NAME are the only required values
```

**Always do a dry run first.** This script writes to your watchlist, and a dry run costs you nothing:

```bash
DRY_RUN=true LOG_LEVEL=DEBUG docker compose up
```

Read the output. Every line prefixed `[dry-run] -` is something it would remove and every `[dry-run] +` is
something it would add back. **Do this before your first real run in particular**: everything on your watchlist
that you have already watched — films especially — comes out on that first pass, which is very likely more than
`MAX_REMOVALS_PER_RUN` allows. The brake will refuse the whole plan until you raise the limit deliberately.

When you are happy with it:

```bash
docker compose up -d
docker compose logs -f
```

> **There is no automatic backup of your watchlist.** If you want a way back, export it yourself before the
> first real run. `DRY_RUN` and `MAX_REMOVALS_PER_RUN` are the safety net.

## 🔧 Configuration

Everything is set through environment variables, read from `.env` by Compose. Every value is validated at
startup; anything invalid logs an ERROR and exits with code 4 rather than guessing.

| Variable               | Required | Default            | Meaning                                                                                     |
| ---------------------- | -------- | ------------------ | ------------------------------------------------------------------------------------------- |
| `PLEX_TOKEN`           | **yes**  | —                  | Plex **account** token. Treat as a password — never logged                                  |
| `PLEX_SERVER_NAME`     | **yes**  | —                  | Server name exactly as it appears in the app. Required even with `PLEX_BASEURL`              |
| `PLEX_BASEURL`         | no       | —                  | Connection URL override, e.g. `http://192.168.1.10:32400`. Avoids the Plex relay            |
| `TV_LIBRARY`           | no       | autodetect         | Comma-separated show libraries. Empty means every library of type `show`                     |
| `MOVIE_LIBRARY`        | no       | autodetect         | Comma-separated movie libraries. Empty means every library of type `movie`                   |
| `INTERVAL_MINUTES`     | no       | `360`              | Minutes between full passes. Integer >= 1; never go below 5                                  |
| `POLL_MINUTES`         | no       | `1`                | Minutes between watch checks — how fast a finished item leaves the watchlist                 |
| `INCLUDE_SPECIALS`     | no       | `false`            | Whether season 0 counts as something left to watch. Shows only                               |
| `STATE_PATH`           | no       | `/data/state.json` | Where the tracking state lives. Must be on a volume                                          |
| `MAX_REMOVALS_PER_RUN` | no       | `25`               | Safety brake. Above this many removals in one pass, the iteration aborts. `0` lifts this limit only — emptying the watchlist is always refused |
| `NOTIFY_WEBHOOK_URL`   | no       | —                  | POST target for authentication and configuration errors only                                  |
| `DRY_RUN`              | no       | `false`            | Work everything out, log it, write nothing                                                    |
| `LOG_LEVEL`            | no       | `INFO`             | `DEBUG` / `INFO` / `WARNING` / `ERROR` / `CRITICAL`                                          |

Booleans accept `true/1/yes/on` and `false/0/no/off`, case-insensitively. Anything else is a configuration
error — `DRY_RUN=nope` will not be silently read as `true`.

## 📊 Observability

One greppable line per iteration:

```
2026-07-25T14:48:31Z INFO  [watchlist] summary: watchlist=31 matched=28 pending=26 tracked=34 +1 -2 dropped=0 left_finished=0 deferred=0 duration=4.2s
```

```bash
docker compose logs | grep "summary:"          # iteration history
docker compose ps                              # healthcheck state
```

A failed iteration keeps the same prefix with a stable reason slug, so one grep still follows months of
history:

```
summary: state=failed reason=server-unreachable attempts=3 duration=95.1s
```

| Reason slug            | Meaning                                                       |
| ---------------------- | ------------------------------------------------------------- |
| `server-unreachable`   | The server did not answer after 3 attempts                     |
| `watchlist-unreachable`| The watchlist read failed                                      |
| `partial-iteration`    | At least one item could not be evaluated — nothing was written  |
| `removal-brake`        | The plan exceeded `MAX_REMOVALS_PER_RUN` — nothing was written  |
| `unexpected-exception` | A bug. Logged with a traceback; the loop survives              |

`LOG_LEVEL=DEBUG` answers "why did this get removed" in one line per item: title, GUID, type, how it was
matched, `ratingKey`, episode counts, and the verdict.

## 🛡️ Safety properties

The whole design assumes reads can fail and that a bad read must never cost you data:

- **A read failure never writes.** If any item cannot be evaluated, the entire plan is abandoned and the
  watchlist is left exactly as it was.
- **An unjudgeable item is never removed.** Something that is not on the server has no verdict, and no verdict
  means no write.
- **The brake catches the catastrophic case.** A plan that would remove every item in the watchlist is refused
  outright, regardless of `MAX_REMOVALS_PER_RUN` — setting it to `0` lifts the per-pass limit, not this.
- **No changes means no writes.** If the watchlist already matches the desired state, nothing is called.
- **The loop only exits on configuration errors** (code 4). Everything else is logged and retried.
- **Authentication failures back off for 6 hours** and notify once, rather than hammering the API.
- **The token is never logged**, not even truncated, and the `plexapi` logger never rises above `WARNING`
  because its DEBUG output contains the token in clear text.

## 📖 Documentation

| Document                                                | Contents                                              |
| ------------------------------------------------------- | ----------------------------------------------------- |
| [Setup](docs/project/setup.md)                           | Getting an account token, first run, verification      |
| [Operations](docs/project/operations.md)                 | Day-to-day running, diagnosis, common failures         |
| [Architecture](docs/architecture/overview.md)            | How the pieces fit together                            |
| [Decisions](docs/decisions/)                             | ADRs — why the design is what it is                    |
| [Contributing](docs/project/contributing.md)             | Conventions, tests, review expectations                |
| [Coding standards](docs/project/coding-standards.md)     | Style rules the code is held to                        |

## 🛠️ Development

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt

.venv/bin/python -m pytest -q          # test suite
.venv/bin/python -m ruff check .        # lint
.venv/bin/python -m ruff format .       # format
```

The decision logic is pure and lives in `sync.py`, with no network access, so it is tested against plain data
structures. Everything that touches Plex lives in `main.py` below a marked line and is tested with fakes.

## 🏗️ Technical details

- **Language**: Python 3.12, standard library plus `python-plexapi` 4.18.2 (version pinned exactly)
- **Layout**: `main.py` (I/O and orchestration), `sync.py` (pure decision logic), `healthcheck.py`
- **State**: one JSON file, written atomically via a temporary file and rename
- **Scheduling**: a loop in the entrypoint, not cron. `SIGTERM`/`SIGINT` handled, sleep sliced so
  `docker stop` is honoured in seconds
- **Concurrency**: an `flock` guard, so a manual run cannot fight the container
- **Healthcheck**: a script inside the image comparing `/tmp/last_success` against `3 x INTERVAL_MINUTES`
- **Retries**: 3 attempts with 5/15/45 s backoff on idempotent reads

## 🤝 Contributing

Contributions are welcome. Please read [contributing](docs/project/contributing.md) first — the domain
invariants in [CLAUDE.md](CLAUDE.md) are not style preferences, and changing one needs an ADR before code.

## 📝 License

MIT — see [LICENSE](LICENSE).

## 👤 Author

**João Belo** ([@JoaoPedroBelo](https://github.com/JoaoPedroBelo))

## ⚠️ Disclaimer

This is an independent, open-source script. It is not affiliated with, endorsed by, or sponsored by Plex GmbH
or Plex Inc.

**It writes to your Plex watchlist.** Run it with `DRY_RUN=true` first and read the output. There is no undo
and no automatic backup.

## 🐛 Issues & Support

- [GitHub Issues](https://github.com/JoaoPedroBelo/plex-watchlist-maintainer/issues)
- Run with `LOG_LEVEL=DEBUG DRY_RUN=true` and include the output — it names every show and every verdict
- Never paste a log containing a token. The script masks its own, but check anything you copy by hand

## ⭐ Show Your Support

If you find this useful, consider giving it a star on GitHub.
