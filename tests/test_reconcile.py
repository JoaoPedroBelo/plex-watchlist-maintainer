"""Playlist reconciliation: the order of the writes, the reload() between them, and the
guards that keep a read failure from destroying the user's playlist.

This is where the irreversible operation lives, so every branch of the chain in §4 step 7
has a test here.
"""

from __future__ import annotations

import logging

import pytest
from conftest import FakeItem, FakePlaylist, FakeServer, ep

from main import (
    PLAYLIST_SUMMARY_MARKER,
    ConfigError,
    EmptyDesiredContext,
    _apply_changes,
    find_playlist,
    guard_playlist,
    load_config,
    reconcile_playlist,
)


def cfg(base_env, **overrides):
    return load_config({**base_env, **overrides})


def ctx(*, watchlist=3, matched=3, consecutive_empty=1) -> EmptyDesiredContext:
    return EmptyDesiredContext(
        watchlist_count=watchlist, matched=matched, consecutive_empty=consecutive_empty
    )


def episode_objects(*keys: int) -> dict[int, object]:
    return {key: FakeItem(key) for key in keys}


class TestFindPlaylist:
    def test_matches_the_title_case_insensitively(self):
        playlist = FakePlaylist(title="Pendentes (Auto)")
        server = FakeServer(playlists=[playlist])

        assert find_playlist(server, "pendentes (auto)") is playlist

    def test_ignores_a_playlist_whose_title_merely_contains_the_name(self):
        """plex.playlists(title=...) is a partial match on the server and would pick up
        "Pendentes antigas" by accident."""
        server = FakeServer(playlists=[FakePlaylist(title="Pendentes (auto) antigas")])

        assert find_playlist(server, "Pendentes (auto)") is None

    def test_returns_none_when_there_is_no_playlist(self):
        assert find_playlist(FakeServer(), "Pendentes (auto)") is None

    def test_two_homonymous_playlists_are_a_config_error(self, caplog):
        """Criterion 19: ERROR with both ratingKey, and neither playlist is touched."""
        first = FakePlaylist(title="Pendentes (auto)", rating_key=11)
        second = FakePlaylist(title="pendentes (AUTO)", rating_key=22)
        server = FakeServer(playlists=[first, second])

        with pytest.raises(ConfigError) as caught:
            find_playlist(server, "Pendentes (auto)")

        assert "11" in str(caught.value)
        assert "22" in str(caught.value)
        assert caught.value.reason == "playlists-homonimas"
        assert first.calls == []
        assert second.calls == []


class TestGuardPlaylist:
    def test_a_smart_playlist_is_a_config_error(self):
        """Criterion 18: addItems/removeItems raise BadRequest on smart playlists, so the
        playlist is reported and left exactly as it is."""
        playlist = FakePlaylist(smart=True, rating_key=77)

        with pytest.raises(ConfigError, match="smart") as caught:
            guard_playlist(playlist, "Pendentes (auto)")

        assert caught.value.reason == "playlist-smart"
        assert "77" in str(caught.value)
        assert playlist.calls == []

    def test_a_normal_playlist_passes(self):
        assert guard_playlist(FakePlaylist(), "Pendentes (auto)") is None

    def test_no_playlist_passes(self):
        assert guard_playlist(None, "Pendentes (auto)") is None

    def test_a_smart_playlist_stops_reconciliation_before_any_write(self, base_env):
        playlist = FakePlaylist([FakeItem(1)], smart=True)
        server = FakeServer(playlists=[playlist])

        with pytest.raises(ConfigError):
            reconcile_playlist(
                server, cfg(base_env), [ep(1, 2, rating_key=2)], episode_objects(2), ctx()
            )

        assert playlist.calls == []
        assert playlist.keys == [1]


class TestApplyChanges:
    def test_removes_first_and_reloads_after_each_mutation(self):
        """Default order: removeItems resolves the playlistItemID against the items()
        cache, which is only reliable while that cache predates the mutation."""
        current = [FakeItem(1), FakeItem(2)]
        playlist = FakePlaylist(current)

        _apply_changes(
            playlist,
            to_add=[3],
            to_remove=[1],
            current_keys=[1, 2],
            current_by_key={1: current[0], 2: current[1]},
            episodes_by_key=episode_objects(3),
        )

        assert playlist.mutations == ["remove", "reload", "add", "reload"]
        assert playlist.keys == [2, 3]

    def test_inverts_the_order_on_a_total_replacement(self):
        """Removing everything first would leave the playlist transitorily empty, and it
        is not verified that the server keeps a playlist with zero items."""
        current = [FakeItem(1), FakeItem(2)]
        playlist = FakePlaylist(current)

        _apply_changes(
            playlist,
            to_add=[3, 4],
            to_remove=[1, 2],
            current_keys=[1, 2],
            current_by_key={1: current[0], 2: current[1]},
            episodes_by_key=episode_objects(3, 4),
        )

        assert playlist.mutations == ["add", "reload", "remove", "remove", "reload"]
        assert sorted(playlist.keys) == [3, 4]

    def test_keeps_the_default_order_when_only_some_items_leave(self):
        current = [FakeItem(1), FakeItem(2), FakeItem(3)]
        playlist = FakePlaylist(current)

        _apply_changes(
            playlist,
            to_add=[9],
            to_remove=[1, 2],
            current_keys=[1, 2, 3],
            current_by_key={item.ratingKey: item for item in current},
            episodes_by_key=episode_objects(9),
        )

        assert playlist.mutations[0] == "remove"

    def test_emptying_the_playlist_with_nothing_to_add_still_removes_first(self):
        current = [FakeItem(1)]
        playlist = FakePlaylist(current)

        _apply_changes(
            playlist,
            to_add=[],
            to_remove=[1],
            current_keys=[1],
            current_by_key={1: current[0]},
            episodes_by_key={},
        )

        assert playlist.mutations == ["remove", "reload"]

    def test_an_item_already_gone_is_an_idempotent_noop(self, caplog):
        """removeItems raises NotFound when the item is not there, which is the desired
        state, not an error."""
        playlist = FakePlaylist([FakeItem(1)])
        stranger = FakeItem(42)

        with caplog.at_level(logging.DEBUG, logger="pendentes"):
            _apply_changes(
                playlist,
                to_add=[],
                to_remove=[42],
                current_keys=[42],
                current_by_key={42: stranger},
                episodes_by_key={},
            )

        assert playlist.mutations == ["reload"]
        assert "ja nao estava na playlist" in caplog.text


class TestReconcileNonEmpty:
    def test_an_identical_set_writes_nothing(self, base_env, caplog):
        """Criterion 6: a second run without changes logs "sem alteracoes" and writes
        nothing at all."""
        playlist = FakePlaylist([FakeItem(1001)])
        server = FakeServer(playlists=[playlist])

        with caplog.at_level(logging.INFO, logger="pendentes"):
            result = reconcile_playlist(
                server, cfg(base_env), [ep(1, 1)], episode_objects(1001), ctx()
            )

        assert result.unchanged is True
        assert playlist.calls == []
        assert "sem alteracoes" in caplog.text

    def test_creates_the_playlist_with_the_ownership_marker(self, base_env, monkeypatch):
        """The marker is one of the two conditions that later authorise deletion."""
        created = FakePlaylist([])
        calls = {}

        def fake_create(server, title, items=None, **kwargs):
            calls["title"] = title
            calls["items"] = [item.ratingKey for item in items]
            calls["kwargs"] = kwargs
            return created

        import plexapi.playlist

        monkeypatch.setattr(plexapi.playlist.Playlist, "create", staticmethod(fake_create))

        result = reconcile_playlist(
            FakeServer(), cfg(base_env), [ep(1, 1)], episode_objects(1001), ctx()
        )

        assert result.created is True
        assert calls["title"] == "Pendentes (auto)"
        assert "smart" not in calls["kwargs"]
        assert created.calls == [("summary", PLAYLIST_SUMMARY_MARKER)]

    def test_dry_run_reports_the_diff_and_writes_nothing(self, base_env, caplog):
        playlist = FakePlaylist([FakeItem(1001)])
        server = FakeServer(playlists=[playlist])

        with caplog.at_level(logging.INFO, logger="pendentes"):
            result = reconcile_playlist(
                server,
                cfg(base_env, DRY_RUN="true"),
                [ep(1, 2)],
                episode_objects(1002),
                ctx(),
            )

        assert playlist.calls == []
        assert (result.added, result.removed) == (1, 1)
        assert "[dry-run] + " in caplog.text

    def test_warns_before_adopting_a_playlist_with_foreign_items(self, base_env, caplog):
        playlist = FakePlaylist([FakeItem(1, item_type="movie")])
        server = FakeServer(playlists=[playlist])

        with caplog.at_level(logging.WARNING, logger="pendentes"):
            reconcile_playlist(server, cfg(base_env), [ep(1, 1)], episode_objects(1001), ctx())

        assert "nao sao episodios" in caplog.text


class TestEmptyDesiredSet:
    def test_no_playlist_and_nothing_pending_is_a_noop(self, base_env, caplog):
        """Playlist.create raises BadRequest on an empty list, so this branch must never
        try to create anything."""
        with caplog.at_level(logging.INFO, logger="pendentes"):
            result = reconcile_playlist(FakeServer(), cfg(base_env), [], {}, ctx(matched=0))

        assert result.unchanged is True
        assert "sem alteracoes" in caplog.text

    def test_the_first_empty_iteration_only_announces_the_deletion(self, base_env, caplog):
        """Criterion 7: the playlist survives the first empty iteration, with the literal
        line the criterion greps for."""
        playlist = FakePlaylist([FakeItem(1)])
        server = FakeServer(playlists=[playlist])

        with caplog.at_level(logging.INFO, logger="pendentes"):
            result = reconcile_playlist(
                server, cfg(base_env), [], {}, ctx(watchlist=0, matched=0, consecutive_empty=1)
            )

        assert result.deleted is False
        assert playlist.calls == []
        assert "playlist vazia confirmada na proxima iteracao" in caplog.text

    def test_the_second_consecutive_empty_iteration_deletes(self, base_env):
        playlist = FakePlaylist([FakeItem(1)])
        server = FakeServer(playlists=[playlist])

        result = reconcile_playlist(
            server, cfg(base_env), [], {}, ctx(watchlist=0, matched=0, consecutive_empty=2)
        )

        assert result.deleted is True
        assert playlist.mutations == ["delete"]

    def test_dry_run_never_deletes(self, base_env):
        playlist = FakePlaylist([FakeItem(1)])
        server = FakeServer(playlists=[playlist])

        reconcile_playlist(
            server,
            cfg(base_env, DRY_RUN="true"),
            [],
            {},
            ctx(watchlist=0, matched=0, consecutive_empty=2),
        )

        assert playlist.calls == []

    def test_never_deletes_when_the_watchlist_is_full_and_nothing_matched(self, base_env, caplog):
        """The metadata agent is wrong, or the read came back looking empty. Warning and
        keeping the playlist are two very different things from deleting it."""
        playlist = FakePlaylist([FakeItem(1)])
        server = FakeServer(playlists=[playlist])

        with caplog.at_level(logging.WARNING, logger="pendentes"):
            result = reconcile_playlist(
                server, cfg(base_env), [], {}, ctx(watchlist=20, matched=0, consecutive_empty=5)
            )

        assert result.deleted is False
        assert playlist.calls == []
        assert "bloqueada" in caplog.text

    def test_never_deletes_a_playlist_with_foreign_items_and_no_marker(self, base_env, caplog):
        playlist = FakePlaylist([FakeItem(1, item_type="movie")])
        server = FakeServer(playlists=[playlist])

        with caplog.at_level(logging.WARNING, logger="pendentes"):
            result = reconcile_playlist(
                server, cfg(base_env), [], {}, ctx(watchlist=0, matched=0, consecutive_empty=2)
            )

        assert result.deleted is False
        assert playlist.calls == []
        assert "bloqueada" in caplog.text

    def test_the_marker_authorises_deletion_even_with_foreign_items(self, base_env):
        playlist = FakePlaylist([FakeItem(1, item_type="movie")], summary=PLAYLIST_SUMMARY_MARKER)
        server = FakeServer(playlists=[playlist])

        result = reconcile_playlist(
            server, cfg(base_env), [], {}, ctx(watchlist=0, matched=0, consecutive_empty=2)
        )

        assert result.deleted is True
