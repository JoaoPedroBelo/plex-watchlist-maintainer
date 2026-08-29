"""The two rules that define this program, and the line between them.

1. Nothing left to watch  -> comes out of the watchlist.
2. Something to watch     -> goes back in.
3. The user pressed Remove -> never comes back until they add it by hand.

Rule 3 is the one that needs the state file, and the tests that matter most are the ones
that prove the script can tell a hand-removal from its own.
"""

from __future__ import annotations

import json

import pytest

from sync import (
    STATUS_IN_WATCHLIST,
    STATUS_SCRIPT_REMOVED,
    STATUS_USER_REMOVED,
    ItemRef,
    ItemState,
    StateError,
    SyncPlan,
    apply_plan,
    items_needing_a_verdict,
    load_state,
    plan_sync,
    removal_brake_reason,
    save_state,
)

A = "plex://show/aaa"
B = "plex://show/bbb"
C = "plex://show/ccc"
TODAY = "2026-07-25"


def ref(title: str = "Show", item_type: str = "show") -> ItemRef:
    return ItemRef(title, item_type)


def tracked(title: str = "Show") -> ItemState:
    return ItemState(title, STATUS_IN_WATCHLIST, TODAY)


def removed(title: str = "Show") -> ItemState:
    return ItemState(title, STATUS_SCRIPT_REMOVED, TODAY)


def user_removed(title: str = "Show") -> ItemState:
    return ItemState(title, STATUS_USER_REMOVED, TODAY)


class TestRuleOneFinishedShowsLeave:
    def test_a_fully_watched_show_is_removed(self):
        plan = plan_sync({A: ref("Andor")}, {A: False}, {A: tracked()})

        assert plan.to_remove == (A,)
        assert plan.to_readd == ()

    def test_a_show_with_something_left_stays(self):
        plan = plan_sync({A: ref("Andor")}, {A: True}, {A: tracked()})

        assert plan.to_remove == ()
        assert plan.kept == (A,)

    def test_a_show_new_to_the_watchlist_is_picked_up(self):
        """The user added it by hand; there is no state for it yet."""
        plan = plan_sync({A: ref("Andor")}, {A: True}, {})

        assert plan.kept == (A,)
        assert plan.to_remove == ()

    def test_a_show_added_by_hand_and_already_finished_is_removed(self):
        plan = plan_sync({A: ref("Andor")}, {A: False}, {})

        assert plan.to_remove == (A,)


class TestRuleTwoShowsComeBack:
    def test_a_script_removed_show_with_new_episodes_returns(self):
        plan = plan_sync({}, {A: True}, {A: removed()})

        assert plan.to_readd == (A,)

    def test_a_script_removed_show_still_finished_stays_out(self):
        plan = plan_sync({}, {A: False}, {A: removed()})

        assert plan.to_readd == ()
        assert plan.to_remove == ()

    def test_an_old_gap_counts_the_same_as_a_new_episode(self):
        """Anything unwatched brings it back: new episodes or an old one never seen."""
        plan = plan_sync({}, {A: True}, {A: removed()})

        assert plan.to_readd == (A,)


class TestRuleThreeHandRemovalIsFinal:
    def test_a_show_removed_by_hand_is_abandoned(self):
        """It was in the watchlist with something left to watch and vanished. The script
        only removes finished shows, so this was the user."""
        plan = plan_sync({}, {A: True}, {A: tracked()})

        assert plan.abandoned == (A,)
        assert plan.to_readd == ()

    def test_an_abandoned_show_cannot_return_on_its_own(self):
        """The record is kept as a tombstone rather than deleted, which changes nothing
        about what the user sees: the show still does not come back by itself."""
        plan = plan_sync({}, {A: True}, {A: tracked()})
        state = apply_plan({A: tracked()}, plan, {}, {}, TODAY)

        assert state[A].status == STATUS_USER_REMOVED

        # Next iteration: still out, still not coming back, and nothing left to do.
        later = plan_sync({}, {A: True}, state)
        assert later.to_readd == ()
        assert later.is_empty

    def test_adding_it_back_by_hand_starts_tracking_again(self):
        plan = plan_sync({A: ref("Andor")}, {A: True}, {})

        assert plan.kept == (A,)
        state = apply_plan({}, plan, {A: ref("Andor")}, {}, TODAY)
        assert state[A].status == STATUS_IN_WATCHLIST

    def test_a_script_removal_is_not_mistaken_for_a_hand_removal(self):
        """The whole point of the state file: same observable absence, opposite meaning."""
        script_side = plan_sync({}, {A: True}, {A: removed()})
        user_side = plan_sync({}, {B: True}, {B: tracked()})

        assert script_side.to_readd == (A,)
        assert user_side.abandoned == (B,)


class TestEveryTrackedShowGetsAVerdict:
    """The hole that made the first attempt at this fix inert.

    `plan_sync` can only use a verdict it was given, and the caller only asked for verdicts
    on the watchlist plus shows recorded as `removed_by_script`. A show recorded as
    `in_watchlist` that had vanished was therefore never judged, so its verdict was always
    missing — and the "is it finished?" branch could never run for exactly the shows it was
    written to save. The set of shows to judge is a decision, so it lives here and is
    tested, rather than being assembled inline by the caller.
    """

    def test_a_vanished_show_is_still_judged(self):
        state = {A: tracked("Silo")}

        assert items_needing_a_verdict({}, state) == {A: ref("Silo")}

    def test_the_watchlist_is_always_included(self):
        assert items_needing_a_verdict({A: ref("Andor")}, {}) == {A: ref("Andor")}

    def test_script_removed_shows_are_included_so_they_can_come_back(self):
        assert items_needing_a_verdict({}, {A: removed("Andor")}) == {A: ref("Andor")}

    def test_the_live_title_wins_over_the_recorded_one(self):
        state = {A: tracked("Old Title")}

        assert items_needing_a_verdict({A: ref("Andor")}, state) == {A: ref("Andor")}

    def test_a_tombstone_is_never_judged(self):
        """It cannot come back on its own, so paying a GUID lookup for it every pass would
        be a cost that only grows."""
        assert items_needing_a_verdict({}, {A: user_removed("Silo")}) == {}


class TestAFinishedShowThatLeftTheWatchlistIsNotAHandRemoval:
    """The regression that lost Silo.

    The state file records `in_watchlist` at the moment a show is seen with something left
    to watch, and that record goes stale as soon as the user finishes the show. If the show
    then leaves the watchlist before the next pass, the old code read the stale status as
    proof of intent and forgot the show permanently, so a later season could never bring it
    back. The invariant it claimed to implement requires *both* conditions: the show was in
    the watchlist **and it had something left to watch**. A finished show that is gone is
    indistinguishable from one the script removed itself, so it is recorded as exactly that.
    """

    def test_a_finished_show_that_vanished_is_not_abandoned(self):
        plan = plan_sync({}, {A: False}, {A: tracked()})

        assert plan.abandoned == ()
        assert plan.already_removed == (A,)

    def test_it_is_recorded_as_script_removed_rather_than_forgotten(self):
        plan = plan_sync({}, {A: False}, {A: tracked("Silo")})

        state = apply_plan({A: tracked("Silo")}, plan, {}, {}, TODAY)

        assert state[A].status == STATUS_SCRIPT_REMOVED
        assert state[A].since == TODAY

    def test_it_comes_back_once_it_gains_an_episode(self):
        """End to end: finished, gone from the watchlist, then a new season lands."""
        plan = plan_sync({}, {A: False}, {A: tracked("Silo")})
        state = apply_plan({A: tracked("Silo")}, plan, {}, {}, TODAY)

        later = plan_sync({}, {A: True}, state)

        assert later.to_readd == (A,)

    def test_it_costs_no_watchlist_write(self):
        """It is already out of the watchlist. Only the state record changes."""
        plan = plan_sync({}, {A: False}, {A: tracked()})

        assert plan.write_count == 0
        assert plan.to_remove == ()

    def test_the_pass_does_not_report_no_changes(self):
        """is_empty gates the state save, so a status flip has to count as a change."""
        plan = plan_sync({}, {A: False}, {A: tracked()})

        assert not plan.is_empty

    def test_a_show_still_pending_that_vanished_is_still_a_hand_removal(self):
        """The other half of the rule, unchanged: something left to watch means the user."""
        plan = plan_sync({}, {A: True}, {A: tracked()})

        assert plan.abandoned == (A,)
        assert plan.already_removed == ()


class TestConfirmedWritesDecideTheStatus:
    """ADR-016. apply_plan records the state from what actually landed on the watchlist,
    not from the plan's intent, when a confirmed membership set is passed. This is what
    lost Silo: a re-add that silently did not land (addToWatchlist swallows BadRequest) was
    recorded in_watchlist, then tombstoned as a hand-removal on a later pass.
    """

    def test_a_readd_that_did_not_land_stays_script_removed(self):
        """The Silo bug, at its root. The plan re-adds A, but the confirming read shows A is
        NOT on the watchlist. It must stay removed_by_script (retried next pass), never a
        false in_watchlist."""
        plan = plan_sync({}, {A: True}, {A: removed("Silo")})
        assert plan.to_readd == (A,)

        state = apply_plan({A: removed("Silo")}, plan, {}, {}, TODAY, confirmed=frozenset())

        assert state[A].status == STATUS_SCRIPT_REMOVED

    def test_a_readd_that_landed_becomes_in_watchlist(self):
        plan = plan_sync({}, {A: True}, {A: removed("Silo")})

        state = apply_plan({A: removed("Silo")}, plan, {}, {}, TODAY, confirmed=frozenset({A}))

        assert state[A].status == STATUS_IN_WATCHLIST

    def test_a_failed_readd_is_not_tombstoned_the_next_pass(self):
        """End to end: the exact chain that lost Silo. A re-add fails, stays script-removed,
        and the next pass retries it instead of tombstoning it as a hand-removal."""
        plan = plan_sync({}, {A: True}, {A: removed("Silo")})
        state = apply_plan({A: removed("Silo")}, plan, {}, {}, TODAY, confirmed=frozenset())

        later = plan_sync({}, {A: True}, state)

        assert later.to_readd == (A,)
        assert later.abandoned == ()

    def test_an_abandoned_item_that_is_actually_present_is_not_tombstoned(self):
        """A re-read that shows the item present means it was not a hand-removal, whatever
        the start-of-pass watchlist said."""
        plan = plan_sync({}, {A: True}, {A: tracked("Silo")})
        assert plan.abandoned == (A,)

        state = apply_plan({A: tracked("Silo")}, plan, {}, {}, TODAY, confirmed=frozenset({A}))

        assert state[A].status == STATUS_IN_WATCHLIST

    def test_an_abandoned_item_confirmed_absent_is_still_tombstoned(self):
        plan = plan_sync({}, {A: True}, {A: tracked("Silo")})

        state = apply_plan({A: tracked("Silo")}, plan, {}, {}, TODAY, confirmed=frozenset())

        assert state[A].status == STATUS_USER_REMOVED

    def test_a_removal_that_did_not_land_stays_in_watchlist(self):
        """The removal was planned but the confirming read shows the item still present, so
        it is recorded in_watchlist and the removal is retried next pass."""
        plan = plan_sync({A: ref("Andor")}, {A: False}, {A: tracked("Andor")})
        assert plan.to_remove == (A,)

        state = apply_plan(
            {A: tracked("Andor")}, plan, {A: ref("Andor")}, {}, TODAY, confirmed=frozenset({A})
        )

        assert state[A].status == STATUS_IN_WATCHLIST

    def test_a_removal_that_landed_becomes_script_removed(self):
        plan = plan_sync({A: ref("Andor")}, {A: False}, {A: tracked("Andor")})

        state = apply_plan(
            {A: tracked("Andor")}, plan, {A: ref("Andor")}, {}, TODAY, confirmed=frozenset()
        )

        assert state[A].status == STATUS_SCRIPT_REMOVED

    def test_without_confirmation_the_intended_outcome_is_recorded(self):
        """A dry run or a failed confirming read falls back to the pre-ADR-016 behaviour."""
        plan = plan_sync({}, {A: True}, {A: removed("Silo")})

        state = apply_plan({A: removed("Silo")}, plan, {}, {}, TODAY, confirmed=None)

        assert state[A].status == STATUS_IN_WATCHLIST


class TestUnjudgedShowsAreNeverWritten:
    def test_a_show_missing_from_the_server_is_not_removed(self):
        """Not on the server is not the same as finished. The admin may not have it yet."""
        plan = plan_sync({A: ref("Andor")}, {A: None}, {A: tracked()})

        assert plan.to_remove == ()
        assert plan.unjudged == (A,)

    def test_a_failed_read_never_removes_anything(self):
        plan = plan_sync({A: ref("Andor"), B: ref("Ballard")}, {A: None, B: None}, {})

        assert plan.to_remove == ()
        assert plan.write_count == 0

    def test_an_unjudged_script_removed_show_is_left_alone(self):
        plan = plan_sync({}, {A: None}, {A: removed()})

        assert plan.to_readd == ()
        assert plan.abandoned == ()

    def test_an_unjudged_show_absent_from_the_watchlist_is_deferred(self):
        """Reversed from the earlier decision. Forgetting is the one irreversible act in
        this program, and doing it on no evidence is the one thing worth never doing. The
        show is already out of the watchlist and no write is pending either way, so waiting
        for a verdict costs nothing and converges as soon as one exists."""
        plan = plan_sync({}, {A: None}, {A: tracked()})

        assert plan.abandoned == ()
        assert plan.deferred == (A,)

    def test_deferring_leaves_the_record_exactly_as_it_was(self):
        before = {A: tracked("Silo")}
        plan = plan_sync({}, {A: None}, before)

        after = apply_plan(before, plan, {}, {}, "2026-08-01")

        assert after == before

    def test_it_resolves_as_soon_as_a_verdict_arrives(self):
        """Deferring is not deciding nothing forever — it is deciding once there is
        evidence. The show comes back on the server, and the rule applies normally."""
        state = {A: tracked("Silo")}
        state = apply_plan(state, plan_sync({}, {A: None}, state), {}, {}, TODAY)

        assert plan_sync({}, {A: True}, state).abandoned == (A,)
        assert plan_sync({}, {A: False}, state).already_removed == (A,)


class TestAHandRemovalIsRecordedNotErased:
    """Forgetting used to mean deleting the entry, which left nothing to audit and no way
    back. The outcome the user sees is unchanged — the show does not return on its own —
    but the decision is now written down instead of erased."""

    def test_the_entry_survives_as_a_tombstone(self):
        plan = plan_sync({}, {A: True}, {A: tracked("Silo")})

        state = apply_plan({A: tracked("Silo")}, plan, {}, {}, TODAY)

        assert state[A].status == STATUS_USER_REMOVED
        assert state[A].title == "Silo"
        assert state[A].since == TODAY

    def test_a_tombstone_never_comes_back_on_its_own(self):
        """Rule 3 is intact. Even with something to watch, it stays out."""
        state = {A: user_removed()}

        plan = plan_sync({}, {A: True}, state)

        assert plan.to_readd == ()
        assert plan.is_empty

    def test_adding_it_back_by_hand_revives_it(self):
        state = {A: user_removed("Silo")}

        plan = plan_sync({A: ref("Silo")}, {A: True}, state)
        state = apply_plan(state, plan, {A: ref("Silo")}, {}, "2026-08-01")

        assert plan.kept == (A,)
        assert state[A].status == STATUS_IN_WATCHLIST

    def test_a_tombstone_is_not_counted_as_a_hand_removal_again(self):
        """Otherwise every pass would re-report the same removal forever."""
        plan = plan_sync({}, {A: True}, {A: user_removed()})

        assert plan.abandoned == ()
        assert plan.deferred == ()

    def test_the_state_file_round_trips_the_new_status(self, tmp_path):
        path = tmp_path / "state.json"
        save_state(path, {A: user_removed("Silo")})

        assert load_state(path)[A].status == STATUS_USER_REMOVED


class TestApplyPlan:
    def test_a_removal_is_recorded_as_script_removed(self):
        plan = plan_sync({A: ref("Andor")}, {A: False}, {A: tracked()})

        state = apply_plan({A: tracked()}, plan, {A: ref("Andor")}, {}, TODAY)

        assert state[A].status == STATUS_SCRIPT_REMOVED
        assert state[A].since == TODAY

    def test_a_readd_goes_back_to_tracked(self):
        plan = plan_sync({}, {A: True}, {A: removed("Andor")})

        state = apply_plan({A: removed("Andor")}, plan, {}, {A: ref("Andor")}, TODAY)

        assert state[A].status == STATUS_IN_WATCHLIST
        assert state[A].title == "Andor"

    def test_the_input_state_is_never_mutated(self):
        original = {A: tracked()}
        plan = plan_sync({A: ref("Andor")}, {A: False}, original)

        apply_plan(original, plan, {A: ref("Andor")}, {}, TODAY)

        assert original[A].status == STATUS_IN_WATCHLIST

    def test_titles_are_kept_fresh_for_readable_logs(self):
        plan = plan_sync({A: ref("Andor (2022)")}, {A: True}, {A: tracked("Andor")})

        state = apply_plan({A: tracked("Andor")}, plan, {A: ref("Andor (2022)")}, {}, TODAY)

        assert state[A].title == "Andor (2022)"

    def test_a_full_cycle_converges(self):
        """Watched to the end, taken out, new season, back in — and idempotent at rest."""
        state: dict[str, ItemState] = {}
        watchlist = {A: ref("Andor")}

        # In the watchlist, still something to watch.
        plan = plan_sync(watchlist, {A: True}, state)
        state = apply_plan(state, plan, watchlist, {}, TODAY)
        assert plan.is_empty

        # Everything watched: out it goes.
        plan = plan_sync(watchlist, {A: False}, state)
        assert plan.to_remove == (A,)
        state = apply_plan(state, plan, watchlist, {}, TODAY)
        watchlist = {}

        # Nothing changes while it stays finished.
        plan = plan_sync(watchlist, {A: False}, state)
        assert plan.is_empty

        # New season lands: back in.
        plan = plan_sync(watchlist, {A: True}, state)
        assert plan.to_readd == (A,)
        state = apply_plan(state, plan, watchlist, {A: ref("Andor")}, TODAY)
        watchlist = {A: ref("Andor")}

        # At rest again.
        assert plan_sync(watchlist, {A: True}, state).is_empty


class TestRemovalBrake:
    def test_a_normal_plan_passes(self):
        plan = SyncPlan(to_remove=(A, B))

        assert removal_brake_reason(plan, watchlist_size=100, max_removals=25) is None

    def test_too_many_removals_at_once_is_blocked(self):
        plan = SyncPlan(to_remove=tuple(f"g{n}" for n in range(30)))

        reason = removal_brake_reason(plan, watchlist_size=177, max_removals=25)

        assert reason is not None
        assert "30" in reason and "25" in reason

    def test_emptying_the_whole_watchlist_is_blocked(self):
        plan = SyncPlan(to_remove=(A, B, C))

        reason = removal_brake_reason(plan, watchlist_size=3, max_removals=100)

        assert reason is not None
        assert "ALL" in reason

    def test_the_per_pass_limit_can_be_turned_off(self):
        plan = SyncPlan(to_remove=tuple(f"g{n}" for n in range(50)))

        assert removal_brake_reason(plan, watchlist_size=177, max_removals=0) is None

    def test_turning_the_limit_off_does_not_disarm_the_catastrophic_guard(self):
        """MAX_REMOVALS_PER_RUN=0 is a tuning knob, not a kill switch for the whole brake.
        It used to be both: the early return sat above the empties-the-watchlist check, so
        anyone who raised the limit out of the way also lost the guard that exists for the
        one failure this program can never undo."""
        plan = SyncPlan(to_remove=tuple(f"g{n}" for n in range(50)))

        reason = removal_brake_reason(plan, watchlist_size=50, max_removals=0)

        assert reason is not None
        assert "ALL" in reason

    def test_an_empty_watchlist_is_not_a_catastrophe(self):
        """Nothing in, nothing out. The guard must not fire on a plan that removes zero."""
        assert removal_brake_reason(SyncPlan(), watchlist_size=0, max_removals=0) is None


class TestStatePersistence:
    def test_a_missing_file_is_an_empty_state(self, tmp_path):
        assert load_state(tmp_path / "does-not-exist.json") == {}

    def test_a_round_trip_preserves_everything(self, tmp_path):
        path = tmp_path / "state.json"
        state = {A: tracked("Andor"), B: removed("Ballard")}

        save_state(path, state)

        assert load_state(path) == state

    def test_the_file_is_readable_by_a_human(self, tmp_path):
        path = tmp_path / "state.json"
        save_state(path, {A: removed("Andor")})

        raw = json.loads(path.read_text(encoding="utf-8"))

        assert raw["items"][A]["title"] == "Andor"
        assert raw["items"][A]["status"] == STATUS_SCRIPT_REMOVED

    def test_a_corrupt_file_raises_instead_of_starting_empty(self, tmp_path):
        """Starting empty would turn every script-removed show into a hand-removal, so
        those shows would silently stop coming back."""
        path = tmp_path / "state.json"
        path.write_text("{this is not json", encoding="utf-8")

        with pytest.raises(StateError, match="is corrupt"):
            load_state(path)

    def test_an_unknown_status_raises(self, tmp_path):
        path = tmp_path / "state.json"
        path.write_text(
            json.dumps({"version": 1, "series": {A: {"title": "x", "status": "?"}}}),
            encoding="utf-8",
        )

        with pytest.raises(StateError, match="unknown status"):
            load_state(path)

    def test_a_file_without_the_series_key_raises(self, tmp_path):
        path = tmp_path / "state.json"
        path.write_text(json.dumps({"version": 1}), encoding="utf-8")

        with pytest.raises(StateError, match="series"):
            load_state(path)

    def test_the_pre_release_portuguese_statuses_are_still_read(self, tmp_path):
        """The status names were Portuguese before the project was published. Rejecting
        that file would turn every script-removed show into a hand-removal, and those
        shows would silently stop coming back."""
        path = tmp_path / "state.json"
        path.write_text(
            json.dumps(
                {
                    "versao": 1,
                    "series": {
                        A: {"title": "Andor", "status": "na_watchlist", "since": "2026-07-25"},
                        B: {
                            "title": "Ballard",
                            "status": "removida_pelo_script",
                            "since": "2026-07-25",
                        },
                    },
                }
            ),
            encoding="utf-8",
        )

        state = load_state(path)

        assert state[A].status == STATUS_IN_WATCHLIST
        assert state[B].status == STATUS_SCRIPT_REMOVED

    def test_a_legacy_file_is_rewritten_with_the_current_status_names(self, tmp_path):
        path = tmp_path / "state.json"
        path.write_text(
            json.dumps({"versao": 1, "series": {A: {"title": "Andor", "status": "na_watchlist"}}}),
            encoding="utf-8",
        )

        save_state(path, load_state(path))

        raw = json.loads(path.read_text(encoding="utf-8"))
        assert raw["version"] == 1
        assert raw["items"][A]["status"] == STATUS_IN_WATCHLIST

    def test_the_write_is_atomic_and_leaves_no_temporary_behind(self, tmp_path):
        path = tmp_path / "state.json"
        save_state(path, {A: tracked()})

        assert path.exists()
        assert list(tmp_path.glob("*.tmp")) == []

    def test_missing_parent_directories_are_created(self, tmp_path):
        path = tmp_path / "fundo" / "state.json"

        save_state(path, {A: tracked()})

        assert load_state(path) == {A: tracked()}
