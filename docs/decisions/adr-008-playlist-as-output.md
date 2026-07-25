# ADR-008: The Write Destination — A Server Playlist, To Be Revisited

> [!IMPORTANT]
> **Superseded by [ADR-010](./adr-010-watchlist-as-output.md).** The output is not a playlist. It is the watchlist itself.
>
> The text below is kept as the record of the v1 design. **It does not describe the current code.**

## Status

Superseded by [ADR-010](./adr-010-watchlist-as-output.md) on 2026-07-25.

## Context

[ADR-001](./adr-001-watchlist-read-only-input.md) separates input from output and forces the choice of
an output object distinct from the watchlist. The choice is less obvious than it looks, because the user
of this project is **not the admin** of the server: access is shared and can end.

Playlists in Plex are **per user** — unlike collections, each member creates their own — but they are
**stored on the admin's server**. The consequence is direct: if access to the server ends, the playlist
goes with it. That is also why the fourth prerequisite asks for a manual two-minute check before any
code is written: create a playlist on the shared server, put an episode in it, and confirm it appears
and persists.

In **April 2026** Plex shipped a **lists** feature — custom lists at **account** level, which accept
episodes and have per-list privacy settings. In theory they are a better destination: they live on the
account, not on somebody else's server, and they do not disappear if access ends. But it is not verified
whether they exist in this user's app or whether they have an accessible API, and `plexapi` 4.18.2 does
not expose them.

The alternatives considered were:

- **Server collections**: rejected. They are per **server**, not per user: creating them would require
  admin permissions and would alter the library for every member. Out of the question here.
- **Account lists (April 2026)**: preferable on paper, but **not verifiable** at this point. It is not
  known whether they are available on the user's account, whether they accept individual episodes,
  whether they have a public API, or whether that API allows incremental reconciliation without losing
  the object's identity (a requirement of
  [ADR-003](./adr-003-in-place-reconciliation.md)). Building on this now would be building on an
  assumption.
- **A destination outside Plex** (a file, a web page, a dedicated app): rejected. It contradicts the
  point of the project, which is to see the list **inside** Plex, in the same place the content is.
- **A server playlist, with all writing isolated behind a single function**: chosen.

## Decision

The write destination in v1 is the **`PLAYLIST_NAME` playlist on the server**, and **all** writing is
isolated behind a **single** reconciliation function.

- That function receives the desired set of episodes and is the only point in the code that creates,
  alters or deletes the output object. Changing the destination then becomes a **local** change:
  everything else — the watchlist as input, GUID matching, episode selection, the error policy — stays
  the same.
- The default name is **`Pendentes (auto)`**, not `Pendentes`. The specification mitigated the risk of
  hijacking one of the user's own playlists with "use an unlikely-to-collide default name", but then
  defined a default that is a common Portuguese word and probably already in use. The consequences of
  colliding are destructive: the script removes the items the user put there and, when nothing is
  pending, deletes their playlist.
- **First-adoption safeguard**: if the playlist found contains items that are not episodes (films,
  music) or content that is not ours, log a WARNING before taking it over. On creation, write a marker
  `summary` and require that marker before deleting it.
- The fourth prerequisite (manually confirming that a non-owner user can write playlists on **this**
  server) is blocking and has to be verified before code is written.

**What needs verifying to reopen this decision:**

1. Whether account lists are available in the app and on the user's account.
2. Whether they accept individual **episodes**, and not only shows or films.
3. Whether they have an accessible API, and whether `plexapi` (4.18.2 or later) exposes it — or the cost
   of calling it directly.
4. Whether that API allows **incremental reconciliation** (adding and removing items) while preserving
   the list's identity, without deleting and recreating.
5. Whether the list can be pinned as a shortcut, so the output does not lose its only reason to exist.

If all five hold, a new ADR is written that **amends** this one, and the change stays confined to the
write function.

## Consequences

**Positive:**

- It uses a documented, stable Plex Media Server API, with no assumptions about new features.
- `plexapi` 4.18.2 supports everything needed: create, `addItems`, `removeItems`, `delete`, and in-place
  reconciliation preserving the `ratingKey`.
- Playlists are per user, so the script does not interfere with other members of the server.
- Isolating it behind one function makes migrating to lists a small, testable change rather than a
  rewrite.
- The default name and the marker `summary` substantially reduce the risk of destroying a playlist the
  user created by hand.

**Negative:**

- **The playlist lives on the admin's server.** If access ends, the output disappears — and there is no
  copy, because the script keeps no state ([ADR-002](./adr-002-stateless-script.md)). The upside is that
  running the script against another server is enough to rebuild it.
- It depends on a non-owner user being able to write playlists on this server, an **unverified**
  assumption that can only be settled against the real server.
- The playlist is deleted when nothing is pending, and in that case the pin breaks
  ([ADR-003](./adr-003-in-place-reconciliation.md)).
- There is probably a better destination available and this builds on the worse one, with the technical
  debt acknowledged and dated in this ADR.
- Plex allows several playlists with the same title for the same user; the ambiguous case has to be
  treated as a configuration error rather than resolved by guessing
  ([ADR-007](./adr-007-error-policy.md)).
