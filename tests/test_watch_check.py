"""The watch check: the cheap poll that cuts the wait short when something is watched.

A full pass is 289 requests and ~41 s on a real 177-show state; this check is a single
GET measured at ~80 ms. That ratio is the whole reason it exists, and it is why none of
these tests may allow the check to grow a retry loop or a second request.

The check is an accelerator on top of a schedule that already works, so the tests below
care as much about what it must NOT do — break the loop, hammer a failing server, fire
twice on the same view — as about the delay it removes.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

import pytest
from conftest import FakeAccount, FakeServer, FakeView

import main
from main import LoopState, load_config, newest_view, wait_for_next_pass

NOW = datetime(2026, 7, 25, 22, 0, 0)


@pytest.fixture(autouse=True)
def clear_stop_flag():
    main._stop.clear()
    yield
    main._stop.clear()


@pytest.fixture
def instant_sleep(monkeypatch):
    """The wait is what is being tested, so it must not actually happen. Records the
    length of every slice so the cadence can be asserted."""
    slices: list[int] = []
    monkeypatch.setattr(
        main, "sleep_until_due", lambda seconds, notice=None: slices.append(seconds)
    )
    return slices


def config(interval_minutes: int = 60, poll_minutes: int = 1) -> main.Config:
    return load_config(
        {
            "PLEX_TOKEN": "abc123token",
            "PLEX_SERVER_NAME": "Home Server",
            "INTERVAL_MINUTES": str(interval_minutes),
            "POLL_MINUTES": str(poll_minutes),
        }
    )


def connected(monkeypatch, server: FakeServer) -> None:
    monkeypatch.setattr(main, "connect", lambda cfg: (FakeAccount(), server))


class TestNewestView:
    def test_it_returns_the_timestamp_of_the_newest_view(self):
        server = FakeServer(
            history=[
                FakeView(NOW - timedelta(minutes=30)),
                FakeView(NOW - timedelta(minutes=2), "The latest one"),
            ]
        )

        assert newest_view(server, NOW - timedelta(hours=1)) == NOW - timedelta(minutes=2)

    def test_nothing_watched_since_the_watermark_returns_none(self):
        server = FakeServer(history=[FakeView(NOW - timedelta(hours=3))])

        assert newest_view(server, NOW - timedelta(hours=1)) is None

    def test_it_costs_exactly_one_capped_request(self):
        """The entire justification for polling every minute. maxresults=1 keeps plexapi
        from paginating through the whole history."""
        server = FakeServer(history=[FakeView(NOW - timedelta(minutes=1))])

        newest_view(server, NOW - timedelta(hours=1))

        assert len(server.history_calls) == 1
        assert server.history_calls[0]["maxresults"] == 1
        assert server.history_calls[0]["mindate"] == NOW - timedelta(hours=1)

    def test_a_failure_is_raised_rather_than_retried(self):
        """with_retries would turn a one-minute tick into a 65 s one and log three
        warnings per tick against a server that is down. The caller skips instead."""
        server = FakeServer()
        calls: list[int] = []

        def failing(**kwargs):
            calls.append(1)
            raise ConnectionError("the server is down")

        server.history = failing

        with pytest.raises(ConnectionError):
            newest_view(server, NOW)

        assert len(calls) == 1


class TestWaitForNextPass:
    def test_a_new_view_cuts_the_wait_short(self, monkeypatch, instant_sleep):
        """The bug this whole change exists to fix: finishing a show used to mean waiting
        out the rest of INTERVAL_MINUTES."""
        server = FakeServer(history=[FakeView(datetime.now() + timedelta(seconds=1), "FROM")])
        connected(monkeypatch, server)
        state = LoopState()

        assert wait_for_next_pass(config(interval_minutes=60), state) is True
        assert len(instant_sleep) == 1  # one poll slice, not sixty

    def test_nothing_watched_waits_the_whole_interval(self, monkeypatch, instant_sleep):
        server = FakeServer(history=[FakeView(NOW - timedelta(days=2))])
        connected(monkeypatch, server)

        assert wait_for_next_pass(config(interval_minutes=60, poll_minutes=1), LoopState()) is False
        assert instant_sleep == [60] * 60
        assert len(server.history_calls) == 60

    def test_the_last_slice_never_overshoots_the_interval(self, monkeypatch, instant_sleep):
        server = FakeServer()
        connected(monkeypatch, server)

        wait_for_next_pass(config(interval_minutes=7, poll_minutes=2), LoopState())

        assert instant_sleep == [120, 120, 120, 60]

    def test_the_same_view_does_not_trigger_a_second_pass(self, monkeypatch, instant_sleep):
        """The watermark advances to the view that fired, and the fake mirrors the
        server's strict `viewedAt>`. Without this the loop would spin on one episode."""
        view_at = datetime.now() + timedelta(seconds=1)
        server = FakeServer(history=[FakeView(view_at, "FROM")])
        connected(monkeypatch, server)
        state = LoopState()

        assert wait_for_next_pass(config(), state) is True
        assert state.last_view == view_at

        assert wait_for_next_pass(config(interval_minutes=3), state) is False

    def test_a_failed_check_is_skipped_and_the_wait_continues(
        self, monkeypatch, instant_sleep, caplog
    ):
        """A check that throws must cost one minute, not the loop."""
        server = FakeServer()
        attempts: list[int] = []

        def flaky(**kwargs):
            attempts.append(1)
            raise ConnectionError("connection reset")

        server.history = flaky
        connected(monkeypatch, server)

        with caplog.at_level(logging.DEBUG, logger="watchlist"):
            assert wait_for_next_pass(config(interval_minutes=3), LoopState()) is False

        assert len(attempts) == 3
        assert "watch check failed" in caplog.text

    def test_a_connection_failure_falls_back_to_the_plain_wait(
        self, monkeypatch, instant_sleep, caplog
    ):
        """An optimisation that can break the loop is worse than no optimisation."""

        def unreachable(cfg):
            raise ConnectionError("no route to host")

        monkeypatch.setattr(main, "connect", unreachable)

        with caplog.at_level(logging.WARNING, logger="watchlist"):
            assert wait_for_next_pass(config(interval_minutes=60), LoopState()) is False

        assert instant_sleep == [3600]
        assert "falling back to the plain wait" in caplog.text

    def test_the_stop_flag_ends_the_wait_at_the_next_slice(self, monkeypatch):
        """docker stop gives 10 s. The watch check must not add latency to shutdown."""
        server = FakeServer()
        connected(monkeypatch, server)
        monkeypatch.setattr(main, "sleep_until_due", lambda seconds, notice=None: main._stop.set())

        assert wait_for_next_pass(config(interval_minutes=60), LoopState()) is False
        assert server.history_calls == []


class TestPollConfiguration:
    def test_it_defaults_to_one_minute(self, base_env):
        assert load_config(base_env).poll_seconds == main.DEFAULT_POLL_MINUTES * 60

    def test_it_is_read_from_the_environment(self, base_env):
        assert load_config({**base_env, "POLL_MINUTES": "5"}).poll_seconds == 300

    def test_zero_is_a_configuration_error(self, base_env):
        with pytest.raises(main.ConfigError, match="POLL_MINUTES"):
            load_config({**base_env, "POLL_MINUTES": "0"})

    def test_a_non_integer_is_a_configuration_error(self, base_env):
        with pytest.raises(main.ConfigError, match="POLL_MINUTES"):
            load_config({**base_env, "POLL_MINUTES": "often"})
