# System diagrams

Topology, the algorithm of one pass, the decision table, the loop state machine and the call
sequence. The prose that explains the design is in [`overview.md`](./overview.md); the reasoning
behind each choice is in [`../decisions/`](../decisions/).

## Topology

```mermaid
graph LR
    subgraph cloud["plex.tv (Discover)"]
        WL["Watchlist<br/>input AND output"]
        HIST["Watch history<br/>/status/sessions/history/all"]
    end

    subgraph host["Docker host"]
        APP["main.py + sync.py<br/>non-root, loop"]
        STATE[("/data/state.json<br/>named volume")]
    end

    subgraph pms["Plex Media Server"]
        LIB["Show + movie libraries<br/>library.search(guid=)"]
        COUNT["leafCount / viewedLeafCount"]
    end

    WL -->|"read: account.watchlist"| APP
    APP -->|"write: add/removeFromWatchlist"| WL
    HIST -->|"cheap poll, every POLL_MINUTES"| APP
    APP -->|"match by GUID"| LIB
    COUNT -->|"is anything unwatched"| APP
    APP <-->|"read + atomic write"| STATE
```

Note the direction of the watchlist arrows: both ways. That is the whole difference from v1 — see
[ADR-010](../decisions/adr-010-watchlist-as-output.md).

## One pass

```mermaid
flowchart TD
    START([pass begins]) --> LOAD["load state.json"]
    LOAD -->|corrupt| RAISE["raise: never start empty"]
    LOAD --> CONN["authenticate + resolve server"]
    CONN --> SECT["resolve libraries"]
    SECT -->|"name not on server"| CFG["ConfigError, exit 4"]
    SECT --> READ["read the watchlist"]
    READ --> WANTED["wanted = watchlist + every tracked item except tombstones"]
    WANTED --> JUDGE["for each: match by GUID, then<br/>is anything unwatched?"]
    JUDGE --> FAILED{"any read failed?"}
    FAILED -->|yes| ABORT["abandon the plan<br/>watchlist untouched"]
    FAILED -->|no| PLAN["sync.plan_sync"]
    PLAN --> BRAKE{"brake tripped?"}
    BRAKE -->|yes| ABORT2["ERROR, write nothing"]
    BRAKE -->|no| DRY{"DRY_RUN?"}
    DRY -->|yes| LOGONLY["log the plan, write nothing"]
    DRY -->|no| WRITE["remove, then add,<br/>then save the state"]
    WRITE --> SUM["summary line"]
    LOGONLY --> SUM
    SUM --> WAIT([wait])
```

The two `abandon` paths are the point of the diagram. A read that failed and a plan that looks
catastrophic both end in "write nothing", because the output is the user's own curated list.

## The decision

`sync.plan_sync()` is pure. Every GUID lands in exactly one bucket:

```mermaid
flowchart TD
    G([a GUID]) --> INWL{"in the watchlist<br/>right now?"}

    INWL -->|yes| V1{"verdict"}
    V1 -->|"None"| U1["unjudged<br/>→ nothing, ever"]
    V1 -->|"True"| K["kept<br/>→ nothing; state refreshed"]
    V1 -->|"False"| R["to_remove<br/>→ removed from the watchlist"]

    INWL -->|no| ST{"what does the<br/>state record?"}
    ST -->|"in_watchlist"| AB["abandoned<br/>→ the user removed it<br/>forgotten permanently"]
    ST -->|"removed_by_script"| V2{"verdict"}
    V2 -->|"None"| U2["unjudged<br/>→ nothing, ever"]
    V2 -->|"True"| A["to_readd<br/>→ added back"]
    V2 -->|"False"| N["still finished<br/>→ nothing"]
    ST -->|"not tracked"| IGN["not our business"]
```

The `abandoned` branch is the one the state file exists for: recorded as `in_watchlist` means it had
something left to watch when the script last looked, so its disappearance cannot be the script's
doing.

## Loop state machine

```mermaid
stateDiagram-v2
    [*] --> Startup
    Startup --> ConfigError: invalid configuration
    ConfigError --> [*]: exit 4
    Startup --> LockCheck
    LockCheck --> [*]: already held, exit 0
    LockCheck --> Pass

    Pass --> Waiting: success (state written, healthcheck stamped)
    Pass --> Waiting: transient failure (watchlist untouched)
    Pass --> Waiting: unexpected exception (logged with traceback)
    Pass --> AuthWait: 401, or 3 passes unable to read the watchlist
    Pass --> ConfigError: library or server name wrong

    AuthWait --> Pass: after 6 h (its own constant)
    Waiting --> Polling
    Polling --> Pass: something was watched
    Polling --> Pass: INTERVAL_MINUTES elapsed
    Polling --> Polling: nothing watched yet

    Waiting --> [*]: SIGTERM / SIGINT
    Polling --> [*]: SIGTERM / SIGINT
```

Only `ConfigError` leaves the machine, because only a configuration error cannot be fixed by trying
again. That is what stops a bad token from turning the container into a restart loop.

## Call sequence

```mermaid
sequenceDiagram
    participant L as loop
    participant S as sync.py
    participant T as plex.tv
    participant P as PMS

    L->>S: load_state(STATE_PATH)
    S-->>L: guid -> ItemState

    L->>T: MyPlexAccount(token)
    L->>T: account.resource(PLEX_SERVER_NAME)
    T-->>L: resource + access token
    L->>P: connect
    L->>P: library.sections()

    L->>T: account.watchlist()
    T-->>L: movies + shows (paginated internally)

    loop for each item worth a verdict
        L->>P: library.search(guid=..., libtype=item.type)
        P-->>L: candidates
        Note over L: filter by librarySectionID of that type
        alt movie
            L->>P: isPlayed (viewCount)
        else show
            L->>P: leafCount / viewedLeafCount
            opt specials excluded and counters say unfinished
                L->>P: show.unwatched()
                Note over L: drop season 0
            end
        end
    end

    L->>S: plan_sync(watchlist, verdicts, state)
    S-->>L: SyncPlan
    L->>S: removal_brake_reason(plan, ...)

    alt not DRY_RUN and the plan holds
        L->>T: removeFromWatchlist(item) per item
        L->>T: addToWatchlist(item) per item
        L->>S: save_state (temp file + rename)
    end

    Note over L: summary line, then wait

    loop every POLL_MINUTES while waiting
        L->>P: history, capped at 1 result
        P-->>L: anything watched since the last pass?
    end
```

Cost, measured on a 177-show state before movies were handled: one full pass is 289 requests and about
41 s, dominated by the per-item GUID lookup, and tracking films as well roughly doubles it. The poll is a single request at 76-95 ms, which is what makes it affordable
once a minute. See [ADR-009](../decisions/adr-009-watch-check.md).
