"""Playlist ordering and the reconciliation plan."""

from __future__ import annotations

from datetime import date

from conftest import ep

from main import reconcile_plan, sort_episodes


class TestSortEpisodes:
    def test_orders_by_air_date_ascending(self):
        older = ep(1, 1, show="A", aired=date(2020, 1, 1))
        newer = ep(1, 1, show="B", aired=date(2024, 6, 30))

        assert sort_episodes([newer, older], "airdate") == [older, newer]

    def test_episodes_without_an_air_date_sort_last(self):
        """Criterion: never compare None with a date — that raises TypeError."""
        dated = ep(1, 1, show="A", aired=date(2020, 1, 1))
        undated = ep(1, 1, show="B", aired=None)

        assert sort_episodes([undated, dated], "airdate") == [dated, undated]

    def test_a_mix_of_dated_and_undated_never_raises(self):
        episodes = [
            ep(1, 1, show="A", aired=None),
            ep(1, 2, show="B", aired=date(2021, 5, 5)),
            ep(1, 3, show="C", aired=None),
            ep(1, 4, show="D", aired=date(2019, 1, 1)),
        ]

        result = sort_episodes(episodes, "airdate")

        assert [r.show_title for r in result] == ["D", "B", "A", "C"]

    def test_orders_by_title_case_insensitively(self):
        first = ep(1, 1, show="andor")
        second = ep(1, 1, show="Better Call Saul")

        assert sort_episodes([second, first], "title") == [first, second]

    def test_title_order_ignores_air_dates_entirely(self):
        undated = ep(1, 1, show="Alpha", aired=None)
        dated = ep(1, 1, show="Beta", aired=date(1999, 1, 1))

        assert sort_episodes([dated, undated], "title") == [undated, dated]


class TestReconcilePlan:
    def test_identical_sets_produce_no_work(self):
        assert reconcile_plan([1, 2, 3], [3, 2, 1]) == ([], [])

    def test_computes_additions_and_removals(self):
        to_add, to_remove = reconcile_plan([1, 2, 4], [2, 3])

        assert to_add == [1, 4]
        assert to_remove == [3]

    def test_empty_desired_removes_everything(self):
        assert reconcile_plan([], [7, 8]) == ([], [7, 8])

    def test_empty_current_adds_everything(self):
        assert reconcile_plan([7, 8], []) == ([7, 8], [])

    def test_preserves_the_desired_order_in_additions(self):
        to_add, _ = reconcile_plan([5, 3, 9], [])

        assert to_add == [5, 3, 9]

    def test_is_idempotent_after_being_applied(self):
        """Criterion 6: running twice without changes logs "sem alterações" and writes
        nothing. Criterion 17: converging from any starting point."""
        desired = [1, 2, 3]
        current: list[int] = []

        to_add, to_remove = reconcile_plan(desired, current)
        current = [key for key in current if key not in to_remove] + to_add

        assert reconcile_plan(desired, current) == ([], [])
