"""The lock, the signals, the sliced sleep and the exit codes.

These are the tests that protect against the two failure modes the design exists to avoid:
a restart loop, and a lock that outlives the process that took it.
"""

from __future__ import annotations

import fcntl
import logging
import signal
import time

import pytest

import main
from main import (
    AUTH_BACKOFF_SECONDS,
    EXIT_CONFIG_ERROR,
    LoopState,
    _escalate_auth_suspicion,
    _handle_signal,
    _notify_auth_once,
    acquire_lock,
    load_config,
    mark_success,
    sleep_until_due,
)


@pytest.fixture(autouse=True)
def clear_stop_flag():
    main._stop.clear()
    yield
    main._stop.clear()


@pytest.fixture
def lock_path(tmp_path, monkeypatch):
    path = tmp_path / "plex-pendentes.lock"
    monkeypatch.setattr(main, "LOCK_PATH", str(path))
    return path


class TestLock:
    def test_the_first_run_takes_the_lock(self, lock_path):
        handle = acquire_lock()

        assert handle is not None
        assert lock_path.exists()
        handle.close()

    def test_a_second_run_gets_none_instead_of_an_exception(self, lock_path):
        """A concurrent run is not an error: the caller logs and exits 0."""
        first = acquire_lock()

        assert acquire_lock() is None

        first.close()

    def test_the_lock_is_released_when_the_holder_closes_it(self, lock_path):
        first = acquire_lock()
        first.close()

        second = acquire_lock()

        assert second is not None
        second.close()

    def test_a_leftover_lock_file_does_not_block_anything(self, lock_path):
        """Criterion 17: killing the container must not leave a stale lock. /tmp survives
        a restart, so an existence-based lock would block the script forever — flock is
        released by the kernel whatever happens to the process."""
        lock_path.write_text("12345")

        handle = acquire_lock()

        assert handle is not None
        handle.close()

    def test_the_lock_is_exclusive_and_non_blocking(self, lock_path):
        handle = acquire_lock()
        try:
            with open(lock_path, "w") as rival, pytest.raises(OSError):
                fcntl.flock(rival, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            handle.close()


class TestSignals:
    def test_the_handler_sets_the_stop_flag(self):
        assert not main._stop.is_set()

        _handle_signal(signal.SIGTERM, None)

        assert main._stop.is_set()

    def test_the_sleep_returns_immediately_once_the_flag_is_set(self):
        """Criterion 22: docker stop has a 10 s grace period, so a single wait of
        INTERVAL_MINUTES would always end in SIGKILL."""
        main._stop.set()
        started = time.monotonic()

        sleep_until_due(AUTH_BACKOFF_SECONDS)

        assert time.monotonic() - started < 1

    def test_the_sleep_is_sliced_and_checks_the_flag_between_slices(self, monkeypatch):
        waits: list[float] = []

        def fake_wait(seconds):
            waits.append(seconds)
            if len(waits) == 3:
                main._stop.set()
                return True
            return False

        monkeypatch.setattr(main._stop, "wait", fake_wait)

        sleep_until_due(3600)

        assert waits == [main.SLEEP_SLICE_SECONDS] * 3

    def test_the_last_slice_never_overshoots_the_interval(self, monkeypatch):
        waits: list[float] = []
        monkeypatch.setattr(main._stop, "wait", lambda seconds: waits.append(seconds) or False)

        sleep_until_due(main.SLEEP_SLICE_SECONDS + 2)

        assert sum(waits) == main.SLEEP_SLICE_SECONDS + 2

    def test_the_notice_callback_fires_during_a_long_wait(self, monkeypatch):
        """The sign of life during the six-hour authentication backoff."""
        monkeypatch.setattr(main, "SLEEP_SLICE_SECONDS", 1800)
        monkeypatch.setattr(main._stop, "wait", lambda _seconds: False)
        seen: list[int] = []

        sleep_until_due(3 * 3600, notice=seen.append)

        assert seen == [7200, 3600]


class TestExitCodes:
    def test_a_missing_token_exits_with_code_four(self, monkeypatch, caplog):
        """Criterion 14: the container has to be visibly stopped, not pretending to work."""
        monkeypatch.setattr(main.os, "environ", {})

        with caplog.at_level(logging.ERROR, logger="pendentes"):
            assert main.main() == EXIT_CONFIG_ERROR

        assert "PLEX_TOKEN" in caplog.text

    def test_a_taken_lock_exits_with_code_zero(self, monkeypatch, lock_path, base_env, capsys):
        """Not an error condition: another run is already doing the work. setup_logging
        has already replaced the root handlers by this point, so the assertion reads the
        real stdout the user would see."""
        monkeypatch.setattr(main.os, "environ", dict(base_env))
        held = acquire_lock()
        try:
            assert main.main() == 0
        finally:
            held.close()

        assert "outra execucao em curso, a sair" in capsys.readouterr().out

    def test_a_config_error_inside_the_loop_notifies_and_exits_four(
        self, monkeypatch, lock_path, base_env, capsys
    ):
        """Criteria 18 and 19: a smart or homonymous playlist is reported as a config
        error, notified with kind="config", and the process stops visibly."""
        sent: list[tuple[str, str]] = []
        monkeypatch.setattr(main.os, "environ", dict(base_env))
        monkeypatch.setattr(
            main, "notify", lambda cfg, kind, message: sent.append((kind, message)) or True
        )

        def smart_playlist(cfg, state):
            raise main.ConfigError("a playlist e smart", reason="playlist-smart")

        monkeypatch.setattr(main, "run_once", smart_playlist)

        assert main.main() == EXIT_CONFIG_ERROR
        assert [kind for kind, _ in sent] == ["config"]
        assert "resumo: estado=falha motivo=playlist-smart" in capsys.readouterr().out


class TestLoopSurvival:
    def test_a_transient_failure_logs_the_failure_summary_and_does_not_exit(
        self, monkeypatch, lock_path, base_env, capsys
    ):
        """The loop only ever terminates on a configuration error."""
        monkeypatch.setattr(main.os, "environ", dict(base_env))

        def unreachable(cfg, state):
            main._stop.set()
            raise main.TransientError(
                "servidor em baixo", reason="servidor-inacessivel", attempts=3
            )

        monkeypatch.setattr(main, "run_once", unreachable)

        assert main.main() == 0
        assert "resumo: estado=falha motivo=servidor-inacessivel tentativas=3" in (
            capsys.readouterr().out
        )

    def test_an_unexpected_exception_does_not_kill_the_loop(
        self, monkeypatch, lock_path, base_env, capsys
    ):
        monkeypatch.setattr(main.os, "environ", dict(base_env))

        def bug(cfg, state):
            main._stop.set()
            raise ZeroDivisionError("bug numa serie")

        monkeypatch.setattr(main, "run_once", bug)

        assert main.main() == 0
        assert "resumo: estado=falha motivo=excecao-inesperada" in capsys.readouterr().out

    def test_authentication_notifies_once_and_waits_the_long_backoff(
        self, monkeypatch, lock_path, base_env, capsys
    ):
        """Criterion 13: one notification, the container stays alive, and there is a sign
        of life during the wait."""
        from plexapi.exceptions import Unauthorized

        monkeypatch.setattr(main.os, "environ", dict(base_env))
        sent: list[str] = []
        waited: list[int] = []
        monkeypatch.setattr(main, "notify", lambda cfg, kind, message: sent.append(kind) or True)

        def bad_token(cfg, state):
            raise Unauthorized("401 (invalid token)")

        def fake_sleep(seconds, notice=None):
            waited.append(seconds)
            main._stop.set()

        monkeypatch.setattr(main, "run_once", bad_token)
        monkeypatch.setattr(main, "sleep_until_due", fake_sleep)

        assert main.main() == 0
        assert sent == ["auth"]
        assert waited == [AUTH_BACKOFF_SECONDS]
        assert "resumo: estado=espera-auth restante=6h" in capsys.readouterr().out


class TestAuthSuspicion:
    def test_notifies_only_once_per_process(self, base_env, monkeypatch):
        sent: list[str] = []
        monkeypatch.setattr(main, "notify", lambda cfg, kind, message: sent.append(kind) or True)
        cfg = load_config(base_env)
        state = LoopState()

        _notify_auth_once(cfg, state, "auth", "mensagem")
        _notify_auth_once(cfg, state, "auth", "mensagem")

        assert sent == ["auth"]

    def test_a_failed_delivery_is_retried_on_the_next_iteration(self, base_env, monkeypatch):
        """The flag is only marked on 2xx, so a Home Assistant that was down does not cost
        the user the only notification there is."""
        attempts: list[str] = []
        monkeypatch.setattr(
            main, "notify", lambda cfg, kind, message: attempts.append(kind) or False
        )
        cfg = load_config(base_env)
        state = LoopState()

        _notify_auth_once(cfg, state, "auth", "mensagem")
        _notify_auth_once(cfg, state, "auth", "mensagem")

        assert attempts == ["auth", "auth"]
        assert state.auth_notified is False

    def test_the_escalation_notifies_with_the_auth_suspicion_kind(
        self, base_env, monkeypatch, caplog
    ):
        kinds: list[str] = []
        monkeypatch.setattr(main, "notify", lambda cfg, kind, message: kinds.append(kind) or True)
        cfg = load_config(base_env)
        state = LoopState(suspicious_watchlist=3)

        with caplog.at_level(logging.ERROR, logger="pendentes"):
            assert _escalate_auth_suspicion(cfg, state) is True

        assert kinds == ["auth-suspeita"]
        assert "suspeita de autenticacao" in caplog.text


class TestMarkSuccess:
    def test_writes_a_utc_timestamp(self, tmp_path, monkeypatch):
        path = tmp_path / "last_success"
        monkeypatch.setattr(main, "LAST_SUCCESS_PATH", str(path))

        mark_success()

        assert path.read_text().endswith("+00:00")

    def test_an_unwritable_path_is_a_warning_not_a_failure(self, monkeypatch, caplog):
        """The file is ephemeral: if it disappears the script behaves identically."""
        monkeypatch.setattr(main, "LAST_SUCCESS_PATH", "/nao/existe/last_success")

        with caplog.at_level(logging.WARNING, logger="pendentes"):
            mark_success()

        assert "nao foi possivel escrever" in caplog.text
