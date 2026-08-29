"""Movies are watchlist items too, and are judged exactly like shows.

The whole point of ADR-013 is that there is no second code path: a movie flows through the
same plan, the same brake and the same tombstone as a show. So the tests here cover only
the four places where the *type* is actually consulted — the watchlist read, the section
filter, the library lookup and the verdict — plus the state field that carries the type
from one pass to the next.
"""

from __future__ import annotations

import json

import pytest
from conftest import FakeAccount, FakeSection, FakeServer

from main import (
    Config,
    ConfigError,
    item_has_pending,
    match_item,
    read_watchlist,
    resolve_sections,
)
from sync import (
    STATUS_IN_WATCHLIST,
    STATUS_SCRIPT_REMOVED,
    TYPE_MOVIE,
    TYPE_SHOW,
    ItemRef,
    ItemState,
    StateError,
    items_needing_a_verdict,
    load_state,
    save_state,
)

MOVIE_GUID = "plex://movie/5d776831880197001ec91d1f"
SHOW_GUID = "plex://show/5d9c0874ffd9ef001e99607a"


class FakeMovie:
    """A library Movie. It has viewCount and no leafCount — the counters a Show carries
    simply do not exist on it, which is why the verdict has to branch on the type."""

    def __init__(self, rating_key: int, *, section: int, view_count: int = 0) -> None:
        self.ratingKey = rating_key
        self.guid = MOVIE_GUID
        self.librarySectionID = section
        self.viewCount = view_count
        self.title = f"Movie {rating_key}"
        self.type = TYPE_MOVIE

    @property
    def isPlayed(self) -> bool:  # noqa: N802 — plexapi's name
        """Mirrors mixins/played_unplayed.py:5-7 exactly."""
        return bool(self.viewCount > 0) if self.viewCount else False


class FakeShow:
    def __init__(
        self,
        rating_key: int,
        *,
        section: int,
        leaves: int = 10,
        viewed: int = 0,
        unwatched: list[FakeEpisode] | None = None,
    ) -> None:
        self.ratingKey = rating_key
        self.guid = SHOW_GUID
        self.librarySectionID = section
        self.leafCount = leaves
        self.viewedLeafCount = viewed
        self.title = f"Show {rating_key}"
        self.type = TYPE_SHOW
        self._unwatched = unwatched

    def unwatched(self) -> list:
        """With INCLUDE_SPECIALS off the counters are not trusted and the episodes are
        read instead, so a show double has to be able to answer this. An explicit
        ``unwatched`` list lets a test drive the episodes independently of the counters,
        which is the only way to reproduce a server whose aggregate counters have drifted
        out of step with the files (ADR-014)."""
        if self._unwatched is not None:
            return self._unwatched
        missing = self.leafCount - self.viewedLeafCount
        return [FakeEpisode(season=1) for _ in range(missing)]


class FakeEpisode:
    def __init__(self, *, season: int) -> None:
        self.seasonNumber = season


class FakeWatchlistItem:
    def __init__(self, guid: str, title: str, item_type: str) -> None:
        self.guid = guid
        self.title = title
        self.type = item_type


class TestReadingTheWholeWatchlist:
    """The original defect: libtype="show" made every film on the watchlist invisible."""

    def test_no_libtype_is_requested_so_both_types_come_back(self):
        account = FakeAccount()

        read_watchlist(account)

        assert account.last_watchlist_kwargs.get("libtype") is None

    def test_movies_and_shows_are_both_returned(self):
        account = FakeAccount(
            [
                FakeWatchlistItem(SHOW_GUID, "Andor", TYPE_SHOW),
                FakeWatchlistItem(MOVIE_GUID, "Heat", TYPE_MOVIE),
            ]
        )

        assert {item.type for item in read_watchlist(account)} == {TYPE_SHOW, TYPE_MOVIE}


class TestResolvingBothLibraryTypes:
    def test_autodetect_picks_up_show_and_movie_sections_separately(self):
        server = FakeServer(
            sections=[
                FakeSection(1, "TV Shows"),
                FakeSection(2, "Films", "movie"),
                FakeSection(3, "Anime"),
            ]
        )

        sections = resolve_sections(server, (), ())

        assert [s.title for s in sections[TYPE_SHOW]] == ["TV Shows", "Anime"]
        assert [s.title for s in sections[TYPE_MOVIE]] == ["Films"]

    def test_a_server_with_only_films_is_a_valid_configuration(self):
        """It used to be a config error. Someone who keeps no TV library should still be
        able to maintain the movie half of their watchlist."""
        server = FakeServer(sections=[FakeSection(2, "Films", "movie")])

        sections = resolve_sections(server, (), ())

        assert sections[TYPE_SHOW] == []
        assert [s.title for s in sections[TYPE_MOVIE]] == ["Films"]

    def test_a_server_with_only_shows_is_still_a_valid_configuration(self):
        server = FakeServer(sections=[FakeSection(1, "TV Shows")])

        assert resolve_sections(server, (), ())[TYPE_MOVIE] == []

    def test_neither_kind_of_library_is_a_config_error(self):
        server = FakeServer(sections=[FakeSection(9, "Music", "artist")])

        with pytest.raises(ConfigError, match="no TV show or movie library"):
            resolve_sections(server, (), ())

    def test_movie_library_accepts_a_comma_separated_list(self):
        server = FakeServer(
            sections=[FakeSection(2, "Films", "movie"), FakeSection(4, "4K Films", "movie")]
        )

        resolved = resolve_sections(server, (), ("4K Films",))

        assert [s.key for s in resolved[TYPE_MOVIE]] == [4]

    def test_a_typo_in_movie_library_names_the_variable_and_the_alternatives(self):
        server = FakeServer(sections=[FakeSection(2, "Films", "movie")])

        with pytest.raises(ConfigError) as caught:
            resolve_sections(server, (), ("Flims",))

        assert "MOVIE_LIBRARY" in str(caught.value)
        assert "Flims" in str(caught.value)
        assert "Films" in str(caught.value)


class TestMatchingAMovie:
    def test_the_lookup_is_scoped_to_the_item_type(self):
        server = FakeServer(sections=[FakeSection(2, "Films", "movie")], results=[])

        match_item(server, FakeWatchlistItem(MOVIE_GUID, "Heat", TYPE_MOVIE), {TYPE_MOVIE: {2}})

        assert server.library.searches[0]["libtype"] == TYPE_MOVIE

    def test_a_movie_matches_inside_a_configured_movie_section(self):
        movie = FakeMovie(101, section=2)
        server = FakeServer(results=[movie])

        item = FakeWatchlistItem(MOVIE_GUID, "Heat", TYPE_MOVIE)

        assert match_item(server, item, {TYPE_SHOW: {1}, TYPE_MOVIE: {2}}) == (movie, "guid")

    def test_a_movie_is_never_satisfied_by_a_hit_in_a_tv_section(self):
        """The section filter is per type. Sharing one set of ids across both would let a
        movie be judged against whatever lives in the TV library."""
        server = FakeServer(results=[FakeMovie(101, section=1)])

        item = FakeWatchlistItem(MOVIE_GUID, "Heat", TYPE_MOVIE)

        assert match_item(server, item, {TYPE_SHOW: {1}, TYPE_MOVIE: {2}}) == (None, "none")

    def test_no_movie_library_means_no_lookup_is_even_attempted(self):
        server = FakeServer(results=[FakeMovie(101, section=2)])

        item = FakeWatchlistItem(MOVIE_GUID, "Heat", TYPE_MOVIE)

        assert match_item(server, item, {TYPE_SHOW: {1}, TYPE_MOVIE: set()}) == (None, "none")
        assert server.library.searches == []

    def test_duplicate_copies_of_a_movie_do_not_crash_the_tiebreak(self):
        """The tiebreak read leafCount, which is None on a Movie. Two copies across an HD
        and a 4K library is the normal case on this user's server."""
        server = FakeServer(results=[FakeMovie(101, section=2), FakeMovie(202, section=4)])

        item = FakeWatchlistItem(MOVIE_GUID, "Heat", TYPE_MOVIE)
        movie, method = match_item(server, item, {TYPE_MOVIE: {2, 4}})

        assert method == "guid"
        assert movie.ratingKey in (101, 202)


class TestTheMovieVerdict:
    def test_an_unwatched_movie_has_something_to_watch(self):
        assert item_has_pending(FakeMovie(1, section=2, view_count=0), False) is True

    def test_a_watched_movie_has_nothing_left(self):
        assert item_has_pending(FakeMovie(1, section=2, view_count=1), False) is False

    def test_include_specials_has_nothing_to_say_about_a_movie(self):
        watched = FakeMovie(1, section=2, view_count=2)

        assert item_has_pending(watched, True) is False
        assert item_has_pending(watched, False) is False

    def test_a_movie_marked_unplayed_has_something_to_watch_again(self):
        """isPlayed is viewCount > 0, so marking a film unplayed is what brings it back
        through rule 2 — the same mechanism as a new episode. ADR-013 turns on this."""
        assert item_has_pending(FakeMovie(1, section=2, view_count=0), False) is True

    def test_a_show_is_still_judged_by_its_counters(self):
        assert item_has_pending(FakeShow(1, section=1, leaves=10, viewed=10), True) is False
        assert item_has_pending(FakeShow(1, section=1, leaves=10, viewed=9), True) is True


class TestTheShowVerdictWithSpecialsExcluded:
    """ADR-014. With specials excluded the counters are not trusted for the verdict: the
    episodes are read every time. The old code took a `viewed >= leaf` shortcut, which a
    drifted server counter could satisfy while a regular episode was genuinely unwatched,
    dropping the show silently. These vary `unwatched()` independently of the counters,
    which the previous double could not do — that is why the bug shipped."""

    def test_a_drifted_counter_never_hides_an_unwatched_regular_episode(self):
        """The reported bug: counters read all-watched, but the most recent episode is
        unseen. The episodes are the ground truth and say otherwise."""
        show = FakeShow(1, section=1, leaves=10, viewed=10, unwatched=[FakeEpisode(season=1)])

        assert item_has_pending(show, False) is True

    def test_only_a_special_unwatched_still_counts_as_finished(self):
        show = FakeShow(1, section=1, leaves=11, viewed=10, unwatched=[FakeEpisode(season=0)])

        assert item_has_pending(show, False) is False

    def test_a_regular_episode_alongside_a_special_keeps_the_show(self):
        show = FakeShow(
            1,
            section=1,
            leaves=11,
            viewed=9,
            unwatched=[FakeEpisode(season=0), FakeEpisode(season=1)],
        )

        assert item_has_pending(show, False) is True

    def test_a_genuinely_finished_show_has_nothing_left(self):
        show = FakeShow(1, section=1, leaves=10, viewed=10, unwatched=[])

        assert item_has_pending(show, False) is False


class TestTheStateRemembersTheType:
    """A tracked item that has left the watchlist has no Discover object left, so the
    type has to survive in the state file or its lookup cannot be scoped."""

    def test_the_type_round_trips(self, tmp_path):
        path = tmp_path / "state.json"
        save_state(
            path, {MOVIE_GUID: ItemState("Heat", STATUS_SCRIPT_REMOVED, "2026-08-01", TYPE_MOVIE)}
        )

        assert load_state(path)[MOVIE_GUID].item_type == TYPE_MOVIE

    def test_an_entry_without_a_type_is_a_show(self):
        """Every entry written before ADR-013 is a show, so the default is not a guess."""
        assert ItemState("Andor", STATUS_IN_WATCHLIST).item_type == TYPE_SHOW

    def test_a_legacy_file_without_types_loads_as_shows(self, tmp_path):
        path = tmp_path / "state.json"
        path.write_text(
            json.dumps(
                {
                    "version": 1,
                    "series": {
                        SHOW_GUID: {
                            "title": "Andor",
                            "status": "removida_pelo_script",
                            "since": "2026-01-01",
                        }
                    },
                }
            ),
            encoding="utf-8",
        )

        loaded = load_state(path)

        assert loaded[SHOW_GUID].item_type == TYPE_SHOW
        assert loaded[SHOW_GUID].status == STATUS_SCRIPT_REMOVED

    def test_the_top_level_key_is_now_items(self, tmp_path):
        path = tmp_path / "state.json"
        save_state(path, {SHOW_GUID: ItemState("Andor", STATUS_IN_WATCHLIST)})

        assert "items" in json.loads(path.read_text(encoding="utf-8"))

    def test_the_old_series_key_is_still_read(self, tmp_path):
        """Same reason the Portuguese status names are still read: dropping the key would
        reclassify every script-removed item as a hand-removal, silently."""
        path = tmp_path / "state.json"
        path.write_text(
            json.dumps(
                {"version": 1, "series": {SHOW_GUID: {"title": "Andor", "status": "in_watchlist"}}}
            ),
            encoding="utf-8",
        )

        assert load_state(path)[SHOW_GUID].title == "Andor"

    def test_an_unknown_type_raises_instead_of_being_guessed(self, tmp_path):
        path = tmp_path / "state.json"
        path.write_text(
            json.dumps(
                {
                    "version": 1,
                    "items": {
                        SHOW_GUID: {"title": "Andor", "status": "in_watchlist", "type": "album"}
                    },
                }
            ),
            encoding="utf-8",
        )

        with pytest.raises(StateError, match="album"):
            load_state(path)

    def test_the_verdict_set_carries_the_type_of_a_tracked_item(self):
        state = {MOVIE_GUID: ItemState("Heat", STATUS_SCRIPT_REMOVED, "2026-08-01", TYPE_MOVIE)}

        wanted = items_needing_a_verdict({}, state)

        assert wanted[MOVIE_GUID] == ItemRef("Heat", TYPE_MOVIE)


class TestAMixedWatchlistEndToEnd:
    """The four units above meet here. This is the test that would have failed before
    ADR-013 for the reason the user actually noticed: the film never left."""

    @pytest.fixture
    def cfg(self, tmp_path) -> Config:
        return Config(
            token="t",
            server_name="Home Server",
            baseurl=None,
            tv_libraries=(),
            movie_libraries=(),
            interval_seconds=60,
            poll_seconds=60,
            include_specials=False,
            state_path=str(tmp_path / "state.json"),
            max_removals_per_run=25,
            notify_webhook_url=None,
            dry_run=False,
            log_level="DEBUG",
        )

    @pytest.fixture
    def plexes(self, monkeypatch):
        watched_movie = FakeMovie(101, section=2, view_count=1)
        unfinished_show = FakeShow(201, section=1, leaves=10, viewed=3)
        account = FakeAccount(
            [
                FakeWatchlistItem(MOVIE_GUID, "Heat", TYPE_MOVIE),
                FakeWatchlistItem(SHOW_GUID, "Andor", TYPE_SHOW),
            ]
        )
        server = FakeServer(
            sections=[FakeSection(1, "TV Shows"), FakeSection(2, "Films", "movie")],
            results=[watched_movie, unfinished_show],
        )
        import main

        monkeypatch.setattr(main, "connect", lambda _cfg: (account, server))
        return account, server

    def test_a_watched_film_leaves_and_an_unfinished_show_stays(self, cfg, plexes):
        import main

        account, _ = plexes

        summary = main.run_once(cfg, main.LoopState())

        assert account.removed == ["Heat"]
        assert summary.removed == 1
        assert summary.watchlist == 2
        assert summary.matched == 2

    def test_the_film_is_recorded_with_its_type_so_it_can_come_back(self, cfg, plexes):
        import main

        main.run_once(cfg, main.LoopState())

        entry = load_state(cfg.state_path)[MOVIE_GUID]
        assert entry.status == STATUS_SCRIPT_REMOVED
        assert entry.item_type == TYPE_MOVIE

    def test_a_film_marked_unplayed_is_added_back(self, cfg, plexes, monkeypatch):
        import main

        account, server = plexes
        main.run_once(cfg, main.LoopState())
        account.removed.clear()

        # The user marks it unplayed: viewCount drops back to zero, so rule 2 applies.
        for result in server.library._results:
            if getattr(result, "type", None) == TYPE_MOVIE:
                result.viewCount = 0

        main.run_once(cfg, main.LoopState())

        assert account.added == ["Movie 101"]
        assert load_state(cfg.state_path)[MOVIE_GUID].status == STATUS_IN_WATCHLIST
