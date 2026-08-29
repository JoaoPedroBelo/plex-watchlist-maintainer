"""Observability rules that only showed their teeth against a real server.

Every test here pins a defect found running against a 177-show watchlist, where the
signal-to-noise of the log turned out to matter as much as its correctness.
"""

from __future__ import annotations

import io
import logging

import pytest
from conftest import FakeSection, FakeServer

from main import (
    SLOW_ITERATION_FLOOR_SECONDS,
    SLOW_ITERATION_SECONDS_PER_ITEM,
    Summary,
    match_item,
    setup_logging,
    slow_iteration_budget,
)


class FakeWatchlistItem:
    def __init__(self, title: str = "Show", guid: str = "plex://show/abc") -> None:
        self.title = title
        self.guid = guid
        self.type = "show"


class FakeShow:
    def __init__(self, rating_key: int, section: int, leaf: int, viewed: int) -> None:
        self.ratingKey = rating_key
        self.librarySectionID = section
        self.leafCount = leaf
        self.viewedLeafCount = viewed
        self.guid = "plex://show/abc"
        self.title = "Show"


class TestSlowIterationBudget:
    def test_small_watchlists_keep_the_floor(self):
        assert slow_iteration_budget(0) == SLOW_ITERATION_FLOOR_SECONDS
        assert slow_iteration_budget(5) == SLOW_ITERATION_FLOOR_SECONDS

    def test_the_budget_scales_with_the_number_of_shows(self):
        assert slow_iteration_budget(200) == 200 * SLOW_ITERATION_SECONDS_PER_ITEM

    def test_a_real_177_show_iteration_is_not_flagged_as_slow(self):
        """Measured against the real server: 177 shows in 146 s and 152 s. A flat 60 s
        threshold fired on every iteration, which is the same as having no threshold."""
        assert slow_iteration_budget(177) > 152

    def test_a_genuinely_degraded_iteration_is_still_flagged(self):
        """Three times the expected cost per show has to trip it."""
        assert slow_iteration_budget(177) < 177 * 3

    def test_the_floor_wins_only_while_it_is_larger(self):
        crossover = SLOW_ITERATION_FLOOR_SECONDS / SLOW_ITERATION_SECONDS_PER_ITEM
        assert slow_iteration_budget(int(crossover) + 10) > SLOW_ITERATION_FLOOR_SECONDS


class TestSummaryLine:
    def test_the_line_is_greppable_and_carries_every_counter(self):
        line = Summary(
            watchlist=41, matched=177, pending=40, tracked=177, added=1, removed=2, dropped=3
        ).line()

        assert line.startswith("summary: ")
        for field in ("watchlist=41", "matched=177", "pending=40", "tracked=177", "+1", "-2"):
            assert field in line

    def test_the_three_ways_out_of_the_watchlist_are_counted_apart(self):
        """Same observation — a show vanished — with three different meanings. Reporting
        them as one number is what made the Silo regression invisible for six days."""
        line = Summary(dropped=1, left_finished=2, deferred=3).line()

        assert "dropped=1" in line
        assert "left_finished=2" in line
        assert "deferred=3" in line


class TestDuplicateLogLevel:
    """On a server with separate HD, 4K and Remux libraries, a show living in several
    sections is the norm: 107 of 177 shows. A WARNING each would drown the real ones."""

    @pytest.fixture
    def caplog_at_debug(self, caplog):
        caplog.set_level(logging.DEBUG, logger="watchlist")
        return caplog

    def test_matching_progress_is_debug_not_warning(self, caplog_at_debug):
        item = FakeWatchlistItem()
        server = FakeServer(
            sections=[FakeSection(3, "TV Shows"), FakeSection(7, "4K TV Shows")],
            results=[FakeShow(100, 3, 8, 8), FakeShow(200, 7, 8, 8)],
        )

        show, method = match_item(server, item, {"show": {3, 7}})

        assert method == "guid"
        assert show.ratingKey in (100, 200)
        assert not [r for r in caplog_at_debug.records if r.levelno == logging.WARNING]
        assert any("progress agrees" in r.getMessage() for r in caplog_at_debug.records)

    def test_divergent_progress_warns_and_follows_the_most_watched_copy(self, caplog_at_debug):
        """Diverging progress is a WARNING, and the copy the user actually watched is the
        one followed — not the one with more episodes. See ADR-015."""
        item = FakeWatchlistItem(title="House of the Dragon")
        server = FakeServer(
            sections=[FakeSection(3, "TV Shows"), FakeSection(7, "4K TV Shows")],
            results=[FakeShow(100, 3, 23, 2), FakeShow(200, 7, 18, 18)],
        )

        show, _ = match_item(server, item, {"show": {3, 7}})

        assert show.ratingKey == 200  # most watch progress wins
        warnings = [r for r in caplog_at_debug.records if r.levelno == logging.WARNING]
        assert len(warnings) == 1
        message = warnings[0].getMessage()
        assert "diverging progress" in message
        assert "200" in message  # names the copy it followed

    def test_copies_that_agree_on_progress_do_not_warn(self, caplog_at_debug):
        """When the copies agree on watch progress the choice is harmless, so it stays at
        DEBUG even if they hold a different number of episodes."""
        item = FakeWatchlistItem()
        server = FakeServer(
            sections=[FakeSection(3, "TV Shows"), FakeSection(7, "4K TV Shows")],
            results=[FakeShow(100, 3, 23, 18), FakeShow(200, 7, 18, 18)],
        )

        show, _ = match_item(server, item, {"show": {3, 7}})

        assert show.ratingKey == 100  # lowest ratingKey on a progress tie
        assert not [r for r in caplog_at_debug.records if r.levelno == logging.WARNING]

    def test_a_single_copy_logs_no_duplicate_line_at_all(self, caplog_at_debug):
        item = FakeWatchlistItem()
        server = FakeServer(sections=[FakeSection(3, "TV Shows")], results=[FakeShow(100, 3, 8, 4)])

        match_item(server, item, {"show": {3}})

        assert not any("duplicate" in r.getMessage() for r in caplog_at_debug.records)


class TestNoisyLibraryLoggers:
    def test_every_chatty_dependency_is_capped_at_warning(self):
        """charset_normalizer logs an encoding guess per HTTP response. With 177 shows
        that is hundreds of lines burying the per-show exclusion reasons."""
        setup_logging("DEBUG", "token", stream=io.StringIO())

        for name in ("plexapi", "urllib3", "requests", "charset_normalizer"):
            assert logging.getLogger(name).level == logging.WARNING, name

        logging.getLogger().handlers.clear()

    def test_the_cap_holds_even_with_log_level_debug(self):
        stream = io.StringIO()
        setup_logging("DEBUG", "token", stream=stream)

        logging.getLogger("charset_normalizer").debug("Encoding detection: utf_8")

        assert stream.getvalue() == ""
        logging.getLogger().handlers.clear()
