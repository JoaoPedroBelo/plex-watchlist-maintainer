"""Matching a watchlist item to the show in the library, and resolving the sections.

The match is exact or it does not happen: putting the wrong show in the playlist is worse
than putting none. There is deliberately no fallback by external ids (out of scope in v1)
and none by title (ever).
"""

from __future__ import annotations

import logging

import pytest
from conftest import FakeSection, FakeServer
from plexapi.exceptions import NotFound

from main import ConfigError, match_item, resolve_sections


class FakeShow:
    def __init__(
        self,
        rating_key: int,
        guid: str,
        *,
        section: int,
        leaves: int = 10,
        viewed: int = 0,
    ) -> None:
        self.ratingKey = rating_key
        self.guid = guid
        self.librarySectionID = section
        self.leafCount = leaves
        self.viewedLeafCount = viewed
        self.title = f"Show {rating_key}"


class FakeWatchlistItem:
    def __init__(self, guid: str, title: str = "Show", guids: list | None = None) -> None:
        self.guid = guid
        self.title = title
        self.type = "show"
        self.guids = guids or []


GUID = "plex://show/5d9c0874ffd9ef001e99607a"


class TestMatchShow:
    def test_matches_by_guid_inside_a_configured_section(self):
        show = FakeShow(101, GUID, section=1)
        server = FakeServer(results=[show])

        assert match_item(server, FakeWatchlistItem(GUID), {"show": {1}}) == (show, "guid")

    def test_discards_a_hit_in_a_section_that_is_not_configured(self):
        """library.search covers /library/all, which is global to the server. Without the
        librarySectionID filter, a show that exists in two libraries can come from the
        wrong one."""
        server = FakeServer(results=[FakeShow(101, GUID, section=9)])

        assert match_item(server, FakeWatchlistItem(GUID), {"show": {1}}) == (None, "none")

    def test_a_show_not_on_the_server_is_not_an_error(self):
        server = FakeServer(results=[])

        assert match_item(server, FakeWatchlistItem(GUID), {"show": {1}}) == (None, "none")

    def test_not_found_from_the_search_is_treated_as_no_results(self):
        server = FakeServer()

        def raising(**kwargs):
            raise NotFound("nada")

        server.library.search = raising

        assert match_item(server, FakeWatchlistItem(GUID), {"show": {1}}) == (None, "none")

    def test_duplicates_follow_the_most_watched_copy(self):
        """The copy the user actually watched wins, not the one with the most episodes.
        Judging an arbitrary library is how a duplicated show got a wrong verdict and
        oscillated in and out of the watchlist. See ADR-015."""
        stale = FakeShow(101, GUID, section=1, leaves=40, viewed=2)
        watched = FakeShow(202, GUID, section=2, leaves=18, viewed=18)
        server = FakeServer(results=[stale, watched])

        show, _ = match_item(server, FakeWatchlistItem(GUID), {"show": {1, 2}})

        assert show is watched

    def test_duplicates_pick_deterministically_when_progress_agrees(self, caplog):
        """Equal watch progress means the copies agree, so the choice is harmless — but it
        must be stable across passes, so the lowest ratingKey wins regardless of the search
        order, and it stays DEBUG. Both ratingKeys still appear in the log."""
        a = FakeShow(101, GUID, section=1, leaves=10, viewed=8)
        b = FakeShow(202, GUID, section=2, leaves=10, viewed=8)
        server = FakeServer(results=[b, a])  # reversed on purpose

        with caplog.at_level(logging.DEBUG, logger="watchlist"):
            show, _ = match_item(server, FakeWatchlistItem(GUID), {"show": {1, 2}})

        assert show is a
        assert "101" in caplog.text
        assert "202" in caplog.text
        assert "section=" in caplog.text
        assert not [r for r in caplog.records if r.levelno == logging.WARNING]

    def test_there_is_no_external_id_fallback(self):
        """External ids (tmdb/tvdb/imdb) are out of scope in v1: exactly one lookup is
        made, and a miss is a miss."""
        item = FakeWatchlistItem(GUID, guids=["tmdb://1399", "tvdb://121361"])
        server = FakeServer(results=[])

        assert match_item(server, item, {"show": {1}}) == (None, "none")
        assert len(server.library.searches) == 1

    def test_the_lookup_is_scoped_to_shows(self):
        server = FakeServer(results=[])

        match_item(server, FakeWatchlistItem(GUID), {"show": {1}})

        assert server.library.searches[0]["libtype"] == "show"


class TestResolveSections:
    """The show half. The movie half, and the rule that only having neither type is an
    error, live in tests/test_movies.py."""

    def test_autodetects_every_show_section(self):
        server = FakeServer(
            sections=[
                FakeSection(1, "TV Shows"),
                FakeSection(2, "Filmes", "movie"),
                FakeSection(3, "Anime"),
            ]
        )

        assert [s.title for s in resolve_sections(server, (), ())["show"]] == ["TV Shows", "Anime"]

    def test_no_library_of_either_type_is_a_config_error(self):
        server = FakeServer(sections=[FakeSection(9, "Music", "artist")])

        with pytest.raises(ConfigError, match="no TV show or movie library"):
            resolve_sections(server, (), ())

    def test_accepts_a_comma_separated_list(self):
        server = FakeServer(sections=[FakeSection(1, "TV Shows"), FakeSection(3, "Anime")])

        resolved = resolve_sections(server, ("TV Shows", "Anime"), ())

        assert [s.key for s in resolved["show"]] == [1, 3]

    def test_names_are_compared_trimmed_and_case_insensitively(self):
        server = FakeServer(sections=[FakeSection(1, "TV Shows")])

        assert resolve_sections(server, (" tv shows ",), ())["show"][0].key == 1

    def test_a_typo_in_one_name_is_a_config_error(self):
        """Criterion: TV_LIBRARY=TV Shows,Anmie must be visible, not silently ignored."""
        server = FakeServer(sections=[FakeSection(1, "TV Shows"), FakeSection(3, "Anime")])

        with pytest.raises(ConfigError) as caught:
            resolve_sections(server, ("TV Shows", "Anmie"), ())

        assert "Anmie" in str(caught.value)
        assert "Anime" in str(caught.value)
