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
    ShowState,
    StateError,
    SyncPlan,
    apply_plan,
    load_state,
    plan_sync,
    removal_brake_reason,
    save_state,
)

A = "plex://show/aaa"
B = "plex://show/bbb"
C = "plex://show/ccc"
TODAY = "2026-07-25"


def tracked(title: str = "Show") -> ShowState:
    return ShowState(title, STATUS_IN_WATCHLIST, TODAY)


def removed(title: str = "Show") -> ShowState:
    return ShowState(title, STATUS_SCRIPT_REMOVED, TODAY)


class TestRuleOneFinishedShowsLeave:
    def test_a_fully_watched_show_is_removed(self):
        plan = plan_sync({A: "Andor"}, {A: False}, {A: tracked()})

        assert plan.to_remove == (A,)
        assert plan.to_readd == ()

    def test_a_show_with_something_left_stays(self):
        plan = plan_sync({A: "Andor"}, {A: True}, {A: tracked()})

        assert plan.to_remove == ()
        assert plan.kept == (A,)

    def test_a_show_new_to_the_watchlist_is_picked_up(self):
        """The user added it by hand; there is no state for it yet."""
        plan = plan_sync({A: "Andor"}, {A: True}, {})

        assert plan.kept == (A,)
        assert plan.to_remove == ()

    def test_a_show_added_by_hand_and_already_finished_is_removed(self):
        plan = plan_sync({A: "Andor"}, {A: False}, {})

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

    def test_an_abandoned_show_is_forgotten_so_it_cannot_return(self):
        plan = plan_sync({}, {A: True}, {A: tracked()})
        state = apply_plan({A: tracked()}, plan, {}, {}, TODAY)

        assert A not in state

        # Next iteration: no state, not in the watchlist — nothing happens at all.
        later = plan_sync({}, {A: True}, state)
        assert later.to_readd == ()
        assert later.is_empty

    def test_adding_it_back_by_hand_starts_tracking_again(self):
        plan = plan_sync({A: "Andor"}, {A: True}, {})

        assert plan.kept == (A,)
        state = apply_plan({}, plan, {A: "Andor"}, {}, TODAY)
        assert state[A].status == STATUS_IN_WATCHLIST

    def test_a_script_removal_is_not_mistaken_for_a_hand_removal(self):
        """The whole point of the state file: same observable absence, opposite meaning."""
        script_side = plan_sync({}, {A: True}, {A: removed()})
        user_side = plan_sync({}, {B: True}, {B: tracked()})

        assert script_side.to_readd == (A,)
        assert user_side.abandoned == (B,)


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


class TestUnjudgedShowsAreNeverWritten:
    def test_a_show_missing_from_the_server_is_not_removed(self):
        """Not on the server is not the same as finished. The admin may not have it yet."""
        plan = plan_sync({A: "Andor"}, {A: None}, {A: tracked()})

        assert plan.to_remove == ()
        assert plan.unjudged == (A,)

    def test_a_failed_read_never_removes_anything(self):
        plan = plan_sync({A: "Andor", B: "Ballard"}, {A: None, B: None}, {})

        assert plan.to_remove == ()
        assert plan.write_count == 0

    def test_an_unjudged_script_removed_show_is_left_alone(self):
        plan = plan_sync({}, {A: None}, {A: removed()})

        assert plan.to_readd == ()
        assert plan.abandoned == ()

    def test_an_unjudged_show_absent_from_the_watchlist_is_still_abandoned(self):
        """Being unable to judge the library says nothing about the user's intent: the
        show was in the watchlist with something to watch and they took it out."""
        plan = plan_sync({}, {A: None}, {A: tracked()})

        assert plan.abandoned == (A,)


class TestApplyPlan:
    def test_a_removal_is_recorded_as_script_removed(self):
        plan = plan_sync({A: "Andor"}, {A: False}, {A: tracked()})

        state = apply_plan({A: tracked()}, plan, {A: "Andor"}, {}, TODAY)

        assert state[A].status == STATUS_SCRIPT_REMOVED
        assert state[A].since == TODAY

    def test_a_readd_goes_back_to_tracked(self):
        plan = plan_sync({}, {A: True}, {A: removed("Andor")})

        state = apply_plan({A: removed("Andor")}, plan, {}, {A: "Andor"}, TODAY)

        assert state[A].status == STATUS_IN_WATCHLIST
        assert state[A].title == "Andor"

    def test_the_input_state_is_never_mutated(self):
        original = {A: tracked()}
        plan = plan_sync({A: "Andor"}, {A: False}, original)

        apply_plan(original, plan, {A: "Andor"}, {}, TODAY)

        assert original[A].status == STATUS_IN_WATCHLIST

    def test_titles_are_kept_fresh_for_readable_logs(self):
        plan = plan_sync({A: "Andor (2022)"}, {A: True}, {A: tracked("Andor")})

        state = apply_plan({A: tracked("Andor")}, plan, {A: "Andor (2022)"}, {}, TODAY)

        assert state[A].title == "Andor (2022)"

    def test_a_full_cycle_converges(self):
        """Watched to the end, taken out, new season, back in — and idempotent at rest."""
        state: dict[str, ShowState] = {}
        watchlist = {A: "Andor"}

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
        state = apply_plan(state, plan, watchlist, {A: "Andor"}, TODAY)
        watchlist = {A: "Andor"}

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

    def test_the_brake_can_be_turned_off(self):
        plan = SyncPlan(to_remove=tuple(f"g{n}" for n in range(50)))

        assert removal_brake_reason(plan, watchlist_size=50, max_removals=0) is None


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

        assert raw["series"][A]["title"] == "Andor"
        assert raw["series"][A]["status"] == STATUS_SCRIPT_REMOVED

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
        assert raw["series"][A]["status"] == STATUS_IN_WATCHLIST

    def test_the_write_is_atomic_and_leaves_no_temporary_behind(self, tmp_path):
        path = tmp_path / "state.json"
        save_state(path, {A: tracked()})

        assert path.exists()
        assert list(tmp_path.glob("*.tmp")) == []

    def test_missing_parent_directories_are_created(self, tmp_path):
        path = tmp_path / "fundo" / "state.json"

        save_state(path, {A: tracked()})

        assert load_state(path) == {A: tracked()}
