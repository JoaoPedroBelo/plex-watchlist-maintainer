"""Observability rules that only showed their teeth against a real server.

Every test here pins a defect found running against a 177-show watchlist, where the
signal-to-noise of the log turned out to matter as much as its correctness.
"""

from __future__ import annotations

import io
import logging
from datetime import date

import pytest
from conftest import FakeSection, FakeServer, ep

from main import (
    SLOW_ITERATION_FLOOR_SECONDS,
    SLOW_ITERATION_SECONDS_PER_SHOW,
    match_show,
    setup_logging,
    slow_iteration_budget,
    warn_about_missing_air_dates,
)


class FakeWatchlistItem:
    def __init__(self, title: str = "Série", guid: str = "plex://show/abc") -> None:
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
        self.title = "Série"


class TestSlowIterationBudget:
    def test_small_watchlists_keep_the_floor(self):
        assert slow_iteration_budget(0) == SLOW_ITERATION_FLOOR_SECONDS
        assert slow_iteration_budget(5) == SLOW_ITERATION_FLOOR_SECONDS

    def test_the_budget_scales_with_the_number_of_shows(self):
        assert slow_iteration_budget(200) == 200 * SLOW_ITERATION_SECONDS_PER_SHOW

    def test_a_real_177_show_iteration_is_not_flagged_as_slow(self):
        """Measured against the real server: 177 shows in 146 s and 152 s. A flat 60 s
        threshold fired on every iteration, which is the same as having no threshold."""
        assert slow_iteration_budget(177) > 152

    def test_a_genuinely_degraded_iteration_is_still_flagged(self):
        """Three times the expected cost per show has to trip it."""
        assert slow_iteration_budget(177) < 177 * 3

    def test_the_floor_wins_only_while_it_is_larger(self):
        crossover = SLOW_ITERATION_FLOOR_SECONDS / SLOW_ITERATION_SECONDS_PER_SHOW
        assert slow_iteration_budget(int(crossover) + 10) > SLOW_ITERATION_FLOOR_SECONDS


class TestDuplicateLogLevel:
    """On a server with separate HD, 4K and Remux libraries, a show living in several
    sections is the norm: 107 of 177 shows. A WARNING each would drown the real ones."""

    @pytest.fixture
    def caplog_at_debug(self, caplog):
        caplog.set_level(logging.DEBUG, logger="pendentes")
        return caplog

    def test_matching_progress_is_debug_not_warning(self, caplog_at_debug):
        item = FakeWatchlistItem()
        server = FakeServer(
            sections=[FakeSection(3, "TV Shows"), FakeSection(7, "4K TV Shows")],
            results=[FakeShow(100, 3, 8, 8), FakeShow(200, 7, 8, 8)],
        )

        show, method = match_show(server, item, {3, 7})

        assert method == "guid"
        assert show.ratingKey in (100, 200)
        assert not [r for r in caplog_at_debug.records if r.levelno == logging.WARNING]
        assert any("progresso coincidente" in r.getMessage() for r in caplog_at_debug.records)

    def test_divergent_progress_warns_when_we_pick_the_lesser_copy(self, caplog_at_debug):
        """The copy with most episodes wins, but if another copy carries more watch
        progress the chosen episode may be wrong — that is worth a WARNING."""
        item = FakeWatchlistItem(title="House of the Dragon")
        server = FakeServer(
            sections=[FakeSection(3, "TV Shows"), FakeSection(7, "4K TV Shows")],
            results=[FakeShow(100, 3, 23, 2), FakeShow(200, 7, 18, 18)],
        )

        show, _ = match_show(server, item, {3, 7})

        assert show.ratingKey == 100  # most episodes still wins
        warnings = [r for r in caplog_at_debug.records if r.levelno == logging.WARNING]
        assert len(warnings) == 1
        message = warnings[0].getMessage()
        assert "progresso divergente" in message
        assert "200" in message  # points at the copy with more progress

    def test_the_chosen_copy_having_the_most_progress_is_not_a_warning(self, caplog_at_debug):
        item = FakeWatchlistItem()
        server = FakeServer(
            sections=[FakeSection(3, "TV Shows"), FakeSection(7, "4K TV Shows")],
            results=[FakeShow(100, 3, 23, 22), FakeShow(200, 7, 18, 18)],
        )

        show, _ = match_show(server, item, {3, 7})

        assert show.ratingKey == 100
        assert not [r for r in caplog_at_debug.records if r.levelno == logging.WARNING]

    def test_a_single_copy_logs_no_duplicate_line_at_all(self, caplog_at_debug):
        item = FakeWatchlistItem()
        server = FakeServer(sections=[FakeSection(3, "TV Shows")], results=[FakeShow(100, 3, 8, 4)])

        match_show(server, item, {3})

        assert not any("duplicada" in r.getMessage() for r in caplog_at_debug.records)


class TestMissingAirDateWarning:
    """Measured on the real server: one WARNING per episode read meant 18 consecutive
    lines for a single badly tagged series, and 25 in the first 40 seconds."""

    @pytest.fixture
    def caplog_at_debug(self, caplog):
        caplog.set_level(logging.DEBUG, logger="pendentes")
        return caplog

    def test_one_line_summarises_every_undated_chosen_episode(self, caplog_at_debug):
        chosen = [
            ep(1, 1, show="Money Heist", aired=None),
            ep(1, 2, show="World War II", aired=None),
            ep(2, 1, show="Andor", aired=date(2024, 1, 1)),
        ]

        warn_about_missing_air_dates(chosen, "airdate")

        warnings = [r for r in caplog_at_debug.records if r.levelno == logging.WARNING]
        assert len(warnings) == 1
        message = warnings[0].getMessage()
        assert "2 de 3" in message
        assert "Money Heist S01E01" in message
        assert "Andor" not in message

    def test_nothing_is_said_when_every_episode_has_a_date(self, caplog_at_debug):
        chosen = [ep(1, 1, aired=date(2024, 1, 1))]

        warn_about_missing_air_dates(chosen, "airdate")

        assert not [r for r in caplog_at_debug.records if r.levelno == logging.WARNING]

    def test_title_order_makes_the_air_date_irrelevant(self, caplog_at_debug):
        """Ordering by title never looks at the air date, so there is nothing to warn
        about even when every episode is undated."""
        chosen = [ep(1, 1, aired=None), ep(1, 2, aired=None)]

        warn_about_missing_air_dates(chosen, "title")

        assert not [r for r in caplog_at_debug.records if r.levelno == logging.WARNING]

    def test_a_long_list_is_truncated_with_a_count(self, caplog_at_debug):
        chosen = [ep(1, n, show=f"Série {n}", aired=None) for n in range(1, 13)]

        warn_about_missing_air_dates(chosen, "airdate")

        message = [r for r in caplog_at_debug.records if r.levelno == logging.WARNING][0]
        assert "12 de 12" in message.getMessage()
        assert "e mais 7" in message.getMessage()

    def test_an_empty_playlist_says_nothing(self, caplog_at_debug):
        warn_about_missing_air_dates([], "airdate")

        assert not caplog_at_debug.records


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
