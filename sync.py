"""Deciding what to add to and remove from the Plex watchlist.

The watchlist is the output of this program, not its input. Two rules drive everything:

1. An item with nothing left to watch comes out of the watchlist.
2. An item that gains something to watch goes back in.

Rule 2 is why persistent state exists. To put an item back, the script has to keep
looking at items that are no longer in the watchlist, so the watchlist cannot be the
only source of what to track.

The state also settles the one thing the watchlist alone cannot express: the difference
between "the user pressed Remove" and "the script took it out because it was finished".
The script only ever removes finished items, and records every removal. So an item that
disappears from the watchlist *without* being in that record can only have been removed
by hand — and it never comes back until the user adds it again.

An item is a show or a movie, and nothing below asks which. Both rules apply unchanged:
a film also gains something to watch when the user marks it unplayed, because the verdict
is `viewCount > 0` and nothing more. See ADR-013 for why there is deliberately no
movie-only shortcut here.

Everything here is pure: it takes plain data and returns a plan. Nothing in this module
talks to Plex or touches the filesystem.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path

#: In the watchlist because it still has something to watch.
STATUS_IN_WATCHLIST = "in_watchlist"

#: Taken out by the script because everything was watched. Eligible to come back.
STATUS_SCRIPT_REMOVED = "removed_by_script"

#: Taken out by the user while it still had something to watch. A tombstone: it never comes
#: back on its own and is never looked up again, but the record survives. Deleting the entry
#: instead — which is what earlier versions did — left nothing to audit and no way back from
#: a wrong call, and forgetting is the one irreversible act this program performs.
STATUS_USER_REMOVED = "removed_by_user"

VALID_STATUSES = (STATUS_IN_WATCHLIST, STATUS_SCRIPT_REMOVED, STATUS_USER_REMOVED)

#: The two kinds of thing a Plex watchlist can hold (myplex.py:925). They are also the
#: names of the matching library section types and of the `libtype` the lookup needs.
TYPE_SHOW = "show"
TYPE_MOVIE = "movie"

VALID_TYPES = (TYPE_SHOW, TYPE_MOVIE)

#: The status names were Portuguese before the project was published. A state file written
#: by an older build is still read, because discarding it would turn every script-removed
#: show into "the user removed it" and those shows would stop coming back. The file is
#: rewritten with the current names on the next successful save.
LEGACY_STATUSES = {
    "na_watchlist": STATUS_IN_WATCHLIST,
    "removida_pelo_script": STATUS_SCRIPT_REMOVED,
}

STATE_VERSION = 1

#: Top-level key of the state file. It was `series` while this program only handled
#: shows; the old key is still read, for the same reason the Portuguese status names are.
STATE_KEY = "items"
LEGACY_STATE_KEY = "series"


@dataclass(frozen=True)
class ItemRef:
    """What the caller needs to look an item up again: what to call it, and what kind of
    thing it is.

    The type is not cosmetic. The library lookup is scoped by `libtype`, and an item that
    has left the watchlist no longer has a Discover object to read it from — so it has to
    travel through the state file.
    """

    title: str
    item_type: str = TYPE_SHOW


@dataclass(frozen=True)
class ItemState:
    """What the script remembers about one item. Keyed by the Discover GUID, which is
    stable across libraries and servers — unlike the ratingKey.

    `item_type` defaults to a show because every entry written before ADR-013 is one.
    That is a fact about the old format, not a guess about the item.
    """

    title: str
    status: str
    since: str = ""
    item_type: str = TYPE_SHOW

    @property
    def ref(self) -> ItemRef:
        return ItemRef(self.title, self.item_type)

    def to_json(self) -> dict:
        return {
            "title": self.title,
            "type": self.item_type,
            "status": self.status,
            "since": self.since,
        }


@dataclass(frozen=True)
class SyncPlan:
    """What the next iteration should do. Guids only, so it stays comparable in tests."""

    to_remove: tuple[str, ...] = ()
    to_readd: tuple[str, ...] = ()
    abandoned: tuple[str, ...] = ()
    #: Finished and already out of the watchlist, so something other than this script took
    #: it out. Indistinguishable from the script's own removal, and recorded as one: no
    #: watchlist write, but the item keeps being tracked so a new episode — or a film
    #: marked unplayed — brings it back.
    already_removed: tuple[str, ...] = ()
    #: Gone from the watchlist, but with no verdict to say whether it was finished. Nothing
    #: is decided and nothing is written: the record is left exactly as it was, and the
    #: question is asked again next pass.
    deferred: tuple[str, ...] = ()
    kept: tuple[str, ...] = ()
    unjudged: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        return not (self.to_remove or self.to_readd or self.abandoned or self.already_removed)

    @property
    def write_count(self) -> int:
        return len(self.to_remove) + len(self.to_readd)


class StateError(Exception):
    """The state file exists but cannot be understood. Never silently discarded: losing
    the state makes every script-removed item look user-removed, so those items would
    stop coming back."""


# ---------------------------------------------------------------------------
# State persistence
# ---------------------------------------------------------------------------


def load_state(path: str | Path) -> dict[str, ItemState]:
    """Read the state file. A missing file is an empty state — the first run.

    A corrupt file raises instead of starting empty: an empty state silently turns every
    previously script-removed item into "the user removed it", which would quietly stop
    them ever returning.
    """
    file = Path(path)
    if not file.exists():
        return {}

    try:
        raw = json.loads(file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise StateError(f"{file} is corrupt: {exc}") from exc

    if not isinstance(raw, dict) or (STATE_KEY not in raw and LEGACY_STATE_KEY not in raw):
        raise StateError(f"{file} is not in the expected format ({STATE_KEY!r} is missing)")

    entries = raw.get(STATE_KEY)
    if entries is None:
        entries = raw.get(LEGACY_STATE_KEY)

    state: dict[str, ItemState] = {}
    for guid, entry in (entries or {}).items():
        if not isinstance(entry, dict):
            raise StateError(f"{file}: invalid entry for {guid!r}")
        status = LEGACY_STATUSES.get(entry.get("status"), entry.get("status"))
        if status not in VALID_STATUSES:
            raise StateError(f"{file}: unknown status {entry.get('status')!r} for {guid!r}")
        # No type at all is a pre-ADR-013 entry, and those are all shows. A type that is
        # present but unrecognised is not: guessing would scope its lookup to the wrong
        # library and produce no verdict, forever and silently.
        item_type = entry.get("type") or TYPE_SHOW
        if item_type not in VALID_TYPES:
            raise StateError(f"{file}: unknown type {item_type!r} for {guid!r}")
        state[guid] = ItemState(
            title=entry.get("title") or "",
            status=status,
            since=entry.get("since") or "",
            item_type=item_type,
        )
    return state


def save_state(path: str | Path, state: dict[str, ItemState]) -> None:
    """Write the state atomically.

    A half-written state file is worse than none: it would be read back as corrupt and
    stop the loop. Writing to a sibling temporary file and renaming makes the swap
    atomic on the same filesystem.
    """
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": STATE_VERSION,
        STATE_KEY: {guid: item.to_json() for guid, item in sorted(state.items())},
    }
    temp = file.with_suffix(file.suffix + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(file)


# ---------------------------------------------------------------------------
# The decision
# ---------------------------------------------------------------------------


def items_needing_a_verdict(
    watchlist: dict[str, ItemRef],
    state: dict[str, ItemState],
) -> dict[str, ItemRef]:
    """Which items the caller has to judge, as guid -> ref.

    Everything in the watchlist, plus everything still tracked — except tombstones, which
    cannot come back on their own and would cost a GUID lookup every pass forever.

    Getting this set wrong is invisible: `plan_sync` cannot tell "judged, and the answer is
    no verdict" from "never asked", so an item left out silently behaves as unjudgeable. That
    is exactly how a show recorded as `in_watchlist` but missing from the watchlist — the
    one case where the finished-or-not question decides everything — went unasked, and made
    an earlier version of the rule below unreachable in production.
    """
    wanted = dict(watchlist)
    for guid, item in state.items():
        if guid in wanted or item.status == STATUS_USER_REMOVED:
            continue
        wanted[guid] = item.ref
    return wanted


def plan_sync(
    watchlist: dict[str, ItemRef],
    has_pending: dict[str, bool | None],
    state: dict[str, ItemState],
) -> SyncPlan:
    """Decide what to change.

    watchlist:   guid -> ref, exactly what is in the watchlist right now
    has_pending: guid -> True (something to watch), False (all watched), or None when it
                 could not be judged — the item is not on the server, or the read failed
    state:       what the script remembers, from load_state

    A None verdict never causes a write. An item missing from the server is not a
    finished item, and a failed read must never remove anything.

    Nothing below asks whether a guid is a show or a movie. That is the point of ADR-013:
    one path through every rule that can destroy the user's list.
    """
    to_remove: list[str] = []
    to_readd: list[str] = []
    abandoned: list[str] = []
    already_removed: list[str] = []
    deferred: list[str] = []
    kept: list[str] = []
    unjudged: list[str] = []

    for guid in watchlist:
        pending = has_pending.get(guid)
        if pending is None:
            unjudged.append(guid)
        elif pending:
            kept.append(guid)
        else:
            to_remove.append(guid)

    for guid, item in state.items():
        if guid in watchlist:
            continue
        if item.status == STATUS_USER_REMOVED:
            # A tombstone. The user took it out; it stays out until they add it back, and
            # re-reporting the same removal every pass would be noise.
            continue
        pending = has_pending.get(guid)
        if item.status == STATUS_IN_WATCHLIST:
            # Recorded as in the watchlist, and now gone from it. Which of the two meanings
            # applies depends on whether anything is left to watch, because the recorded
            # status is only true as of the pass that wrote it — the user may have finished
            # it since. Reading the status alone is what once forgot a finished show
            # permanently and stopped a later season from bringing it back.
            if pending is False:
                # Nothing left to watch, so this is the outcome the script would have
                # produced itself. Record it as such and keep tracking it.
                already_removed.append(guid)
            elif pending is True:
                # Something left to watch, and the script never removes an unfinished
                # item. That leaves the user. Recorded as a tombstone, not erased.
                abandoned.append(guid)
            else:
                # No verdict. Decide nothing: the item is already out of the watchlist, so
                # waiting costs no write, and guessing here is unrecoverable.
                deferred.append(guid)
            continue
        if pending is None:
            unjudged.append(guid)
        elif pending:
            to_readd.append(guid)

    return SyncPlan(
        to_remove=tuple(to_remove),
        to_readd=tuple(to_readd),
        abandoned=tuple(abandoned),
        already_removed=tuple(already_removed),
        deferred=tuple(deferred),
        kept=tuple(kept),
        unjudged=tuple(unjudged),
    )


def apply_plan(
    state: dict[str, ItemState],
    plan: SyncPlan,
    watchlist: dict[str, ItemRef],
    known: dict[str, ItemRef],
    today: str,
    confirmed: frozenset[str] | None = None,
) -> dict[str, ItemState]:
    """The state after the plan has been carried out. Returns a new dict; the input is
    never mutated.

    ``confirmed`` is the set of GUIDs actually on the watchlist after the writes, re-read to
    check what landed. When it is given, reality decides the recorded status instead of the
    plan's intent: a write that silently did not land (``addToWatchlist`` swallows
    ``BadRequest``) no longer becomes a false ``in_watchlist`` that a later pass mistakes for
    a hand-removal and tombstones. When it is None — a dry run, or the confirming read failed
    — the intended outcome is recorded, the pre-ADR-016 behaviour. See ADR-016.
    """
    updated = dict(state)

    def ref_of(guid: str) -> ItemRef:
        """Best available name and type: the watchlist first, then whatever the caller
        resolved, then the record already held.

        An empty title never overwrites a known one — that was true before ItemRef existed
        and it still is. The type comes from whichever ref won, because a ref that names
        the item also knows what kind of thing it is.
        """
        current = updated.get(guid)
        held = current.ref if current is not None else None
        ref = watchlist.get(guid) or known.get(guid) or held
        if ref is None:
            return ItemRef(guid)
        if ref.title:
            return ref
        return replace(ref, title=(held.title if held else "") or guid)

    def record(guid: str, status: str) -> ItemState:
        ref = ref_of(guid)
        return ItemState(ref.title, status, today, ref.item_type)

    def mark_in_watchlist(guid: str) -> None:
        """Record in_watchlist without resetting ``since`` when it already held."""
        current = updated.get(guid)
        if current is None or current.status != STATUS_IN_WATCHLIST:
            updated[guid] = record(guid, STATUS_IN_WATCHLIST)
        else:
            ref = ref_of(guid)
            updated[guid] = replace(current, title=ref.title, item_type=ref.item_type)

    def is_present(guid: str, intended_present: bool) -> bool:
        """What actually happened, when we know it; otherwise what the plan intended."""
        return intended_present if confirmed is None else guid in confirmed

    # A tombstone, not a deletion — but never for an item that is actually on the watchlist:
    # a re-read that shows it present means it was not a hand-removal after all.
    for guid in plan.abandoned:
        if is_present(guid, False):
            mark_in_watchlist(guid)
        else:
            updated[guid] = record(guid, STATUS_USER_REMOVED)

    # Kept and re-added should be present. If the write did not land, record it as
    # script-removed so it is retried next pass, not as a false in_watchlist.
    for guid in plan.kept:
        if is_present(guid, True):
            mark_in_watchlist(guid)
        else:
            updated[guid] = record(guid, STATUS_SCRIPT_REMOVED)

    for guid in plan.to_readd:
        if is_present(guid, True):
            mark_in_watchlist(guid)
        else:
            updated[guid] = record(guid, STATUS_SCRIPT_REMOVED)

    # Removed items should be absent. If the removal did not land they are still present, so
    # record them in_watchlist and retry the removal next pass.
    for guid in plan.to_remove:
        if is_present(guid, False):
            mark_in_watchlist(guid)
        else:
            updated[guid] = record(guid, STATUS_SCRIPT_REMOVED)

    # Same record as a removal this script performed, because the outcome is the same and
    # the item has to stay eligible to come back.
    for guid in plan.already_removed:
        if is_present(guid, False):
            mark_in_watchlist(guid)
        else:
            updated[guid] = record(guid, STATUS_SCRIPT_REMOVED)

    return updated


def removal_brake_reason(plan: SyncPlan, watchlist_size: int, max_removals: int) -> str | None:
    """Why this plan must not be carried out, or None when it is safe.

    The watchlist is the user's own curated list. A bug that decides every item is
    finished would empty it in one pass, and the only way back is the backup file. The
    brake makes that failure loud instead of silent.

    Two separate guards, and only one of them can be switched off. `MAX_REMOVALS_PER_RUN`
    is a tuning knob: how large a legitimate removal may be before it wants a human. The
    catastrophic case — a plan that empties the watchlist — is not a matter of degree, and
    is refused whatever that knob says. It used to sit behind the `max_removals <= 0`
    early return, so setting the knob to 0 silently disarmed both.
    """
    if watchlist_size and len(plan.to_remove) == watchlist_size:
        return (
            f"the plan removes ALL {watchlist_size} items from the watchlist, which is "
            "almost certainly a read error. Nothing was written"
        )
    if max_removals <= 0:
        return None
    if len(plan.to_remove) > max_removals:
        return (
            f"the plan removes {len(plan.to_remove)} items at once, above the limit of "
            f"{max_removals} (MAX_REMOVALS_PER_RUN). Nothing was written"
        )
    return None
