"""A whole iteration, from the watchlist to the playlist.

The invariant under test is the transversal one: any read failure leaves the playlist
exactly as it was. A partial iteration is the dangerous case, because a show missing from
the desired set looks identical to a show that has nothing pending — and comparing sets
would remove its episode.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import pytest
from conftest import FakePlaylist, FakeSection, FakeServer

from main import LoopState, PartialIterationError, load_config, run_once


class FakeEpisodeObject:
    def __init__(self, rating_key: int, season: int, episode: int, show: str) -> None:
        self.ratingKey = rating_key
        self.seasonNumber = season
        self.index = episode
        self.title = f"Episódio {episode}"
        self.originallyAvailableAt = datetime(2024, 1, episode, tzinfo=UTC)
        self.grandparentTitle = show
        self.seasonEpisode = f"s{season:02d}e{episode:02d}"
        self.type = "episode"


class FakeShow:
    def __init__(
        self,
        rating_key: int,
        guid: str,
        *,
        section: int = 1,
        title: str = "Série",
        episodes: int = 3,
        watched: int = 0,
        on_deck: int | None = None,
        broken: bool = False,
    ) -> None:
        self.ratingKey = rating_key
        self.guid = guid
        self.librarySectionID = section
        self.title = title
        self.leafCount = episodes
        self.broken = broken
        self._episodes = [
            FakeEpisodeObject(rating_key * 100 + index, 1, index, title)
            for index in range(1, episodes + 1)
        ]
        self._watched = watched
        self._on_deck = on_deck

    def onDeck(self):  # noqa: N802 — plexapi's name
        if self.broken:
            raise TimeoutError("o servidor deixou de responder a meio")
        if self._on_deck is None:
            return None
        return self._episodes[self._on_deck - 1]

    def watched(self) -> list[FakeEpisodeObject]:
        return self._episodes[: self._watched]

    def unwatched(self) -> list[FakeEpisodeObject]:
        return self._episodes[self._watched :]

    def episode(self, season: int, episode: int) -> FakeEpisodeObject:
        del season
        return self._episodes[episode - 1]


class FakeAccount:
    def __init__(self, items: list) -> None:
        self._items = items

    def watchlist(self, libtype=None, **kwargs):  # noqa: ARG002
        return list(self._items)

    def ping(self) -> bool:
        return True


class FakeWatchlistItem:
    def __init__(self, guid: str, title: str) -> None:
        self.guid = guid
        self.title = title
        self.type = "show"


@pytest.fixture
def wired(monkeypatch, base_env):
    """Wire run_once to fake shows without touching the network.

    Playlist.create is faked too, so the creation branch is exercised without plexapi
    trying to serialise the doubles into an HTTP request.
    """
    created: list[FakePlaylist] = []

    def build(shows: list[FakeShow], *, playlists=None, **env):
        items = [FakeWatchlistItem(show.guid, show.title) for show in shows]
        server = FakeServer(
            playlists=list(playlists or []),
            sections=[FakeSection(1, "TV Shows")],
            results=shows,
        )
        account = FakeAccount(items)
        monkeypatch.setattr("main.connect", lambda cfg: (account, server))

        def fake_create(_server, title, items=None, **kwargs):
            playlist = FakePlaylist(list(items or []), title=title)
            created.append(playlist)
            return playlist

        monkeypatch.setattr(
            "plexapi.playlist.Playlist",
            type("FakePlaylistClass", (), {"create": staticmethod(fake_create)}),
        )
        return load_config({**base_env, **env}), server

    build.created = created
    return build


class TestHappyPath:
    def test_creates_one_episode_per_show(self, wired):
        """Criterion 1b: three shows with pending episodes give a playlist of three."""
        shows = [
            FakeShow(1, "plex://show/a", title="A"),
            FakeShow(2, "plex://show/b", title="B", watched=1),
            FakeShow(3, "plex://show/c", title="C", on_deck=2, watched=1),
        ]
        cfg, _ = wired(shows)

        summary = run_once(cfg, LoopState())

        assert (summary.watchlist, summary.matched, summary.pending) == (3, 3, 3)
        assert summary.playlist == 3
        assert summary.added == 3

    def test_a_fully_watched_show_does_not_enter(self, wired, caplog):
        shows = [FakeShow(1, "plex://show/a", title="A", episodes=2, watched=2)]
        cfg, _ = wired(shows)

        with caplog.at_level(logging.DEBUG, logger="pendentes"):
            summary = run_once(cfg, LoopState())

        assert summary.pending == 0
        assert "motivo=todos os episodios vistos" in caplog.text

    def test_a_show_not_in_the_library_is_info_not_error(self, wired, caplog):
        """Criterion 9: shows that are not on the server yet are normal and expected."""
        absent = FakeShow(1, "plex://show/a", title="A")
        cfg, server = wired([absent])
        server.library._results = []

        with caplog.at_level(logging.INFO, logger="pendentes"):
            summary = run_once(cfg, LoopState())

        assert summary.matched == 0
        assert "ainda nao esta na biblioteca" in caplog.text
        assert not [r for r in caplog.records if r.levelno >= logging.ERROR]

    def test_the_summary_line_has_the_documented_fields(self, wired):
        playlist = FakePlaylist([FakeEpisodeObject(101, 1, 1, "A")])
        cfg, _ = wired([FakeShow(1, "plex://show/a", title="A")], playlists=[playlist])

        summary = run_once(cfg, LoopState())

        assert summary.line().startswith("resumo: watchlist=1 emparelhadas=1 pendentes=1 ")
        assert "+0 -0" in summary.line()


class TestPartialIteration:
    def test_one_failing_show_aborts_reconciliation(self, wired, caplog):
        """Criterion 20: WARNING, playlist untouched, and the episode of the failing show
        is not removed."""
        playlist = FakePlaylist([FakeEpisodeObject(201, 1, 1, "B")])
        shows = [
            FakeShow(1, "plex://show/a", title="A"),
            FakeShow(2, "plex://show/b", title="B", broken=True),
        ]
        cfg, _ = wired(shows, playlists=[playlist])

        with (
            caplog.at_level(logging.WARNING, logger="pendentes"),
            pytest.raises(PartialIterationError) as caught,
        ):
            run_once(cfg, LoopState())

        assert caught.value.reason == "iteracao-parcial"
        assert playlist.calls == []
        assert playlist.keys == [201]
        assert "iteracao parcial" in caplog.text

    def test_a_failing_show_does_not_stop_the_others_from_being_evaluated(self, wired):
        shows = [
            FakeShow(1, "plex://show/a", title="A", broken=True),
            FakeShow(2, "plex://show/b", title="B"),
        ]
        cfg, _ = wired(shows)

        with pytest.raises(PartialIterationError):
            run_once(cfg, LoopState())


class TestEmptyWatchlist:
    def test_the_first_empty_iteration_keeps_the_playlist(self, wired, caplog):
        playlist = FakePlaylist([FakeEpisodeObject(101, 1, 1, "A")])
        cfg, _ = wired([], playlists=[playlist])
        state = LoopState()

        with caplog.at_level(logging.INFO, logger="pendentes"):
            run_once(cfg, state)

        assert state.consecutive_empty == 1
        assert playlist.calls == []
        assert "playlist vazia confirmada na proxima iteracao" in caplog.text

    def test_the_second_empty_iteration_deletes(self, wired):
        playlist = FakePlaylist([FakeEpisodeObject(101, 1, 1, "A")])
        cfg, _ = wired([], playlists=[playlist])
        state = LoopState()

        run_once(cfg, state)
        run_once(cfg, state)

        assert state.consecutive_empty == 2
        assert playlist.mutations == ["delete"]

    def test_an_empty_watchlist_feeds_the_authentication_suspicion(self, wired):
        cfg, _ = wired([])
        state = LoopState()

        run_once(cfg, state)
        run_once(cfg, state)

        assert state.suspicious_watchlist == 2

    def test_a_non_empty_watchlist_resets_the_suspicion(self, wired):
        cfg, _ = wired([FakeShow(1, "plex://show/a", title="A")])
        state = LoopState(suspicious_watchlist=2)

        run_once(cfg, state)

        assert state.suspicious_watchlist == 0

    def test_zero_matches_warns_and_never_deletes(self, wired, caplog):
        playlist = FakePlaylist([FakeEpisodeObject(101, 1, 1, "A")])
        cfg, server = wired([FakeShow(1, "plex://show/a", title="A")], playlists=[playlist])
        server.library._results = []
        state = LoopState(consecutive_empty=5)

        with caplog.at_level(logging.WARNING, logger="pendentes"):
            run_once(cfg, state)

        assert playlist.calls == []
        assert "zero series emparelhadas" in caplog.text
        assert "bloqueada" in caplog.text
