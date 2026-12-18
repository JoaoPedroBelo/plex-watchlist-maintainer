"""Error classification, retries and notifications.

This is the logic that only runs in failure scenarios, so it is the easiest place for an
undetected bug. The except order in particular is a trap: Unauthorized is a subclass of
BadRequest, and catching BadRequest first would swallow every authentication error and
destroy the whole policy.
"""

from __future__ import annotations

import logging

import pytest
import requests
from plexapi.exceptions import BadRequest, NotFound, TwoFactorRequired, Unauthorized

from main import (
    RETRY_BACKOFF_SECONDS,
    TransientError,
    auth_wait_line,
    failure_line,
    load_config,
    notify,
    with_retries,
)


class Counter:
    """An action that fails a given number of times before succeeding."""

    def __init__(self, error: Exception, failures: int) -> None:
        self.error = error
        self.failures = failures
        self.calls = 0

    def __call__(self):
        self.calls += 1
        if self.calls <= self.failures:
            raise self.error
        return "resultado"


class TestExceptionHierarchy:
    def test_unauthorized_is_a_subclass_of_bad_request(self):
        """The reason the except order matters at all. If this ever changes upstream, the
        comment in with_retries stops being true."""
        assert issubclass(Unauthorized, BadRequest)

    def test_two_factor_required_is_an_authentication_error(self):
        assert issubclass(TwoFactorRequired, Unauthorized)

    def test_not_found_is_not_a_bad_request(self):
        """It descends straight from PlexApiException, so it needs its own clause."""
        assert not issubclass(NotFound, BadRequest)


class TestWithRetries:
    def test_returns_the_value_on_the_first_success(self):
        action = Counter(BadRequest("x"), failures=0)

        assert with_retries(action, "leitura") == "resultado"
        assert action.calls == 1

    def test_recovers_after_a_transient_failure(self):
        action = Counter(requests.ConnectionError("rede"), failures=2)

        assert with_retries(action, "leitura") == "resultado"
        assert action.calls == 3

    def test_gives_up_after_three_attempts(self, caplog):
        """Criterion 8: three attempts, WARNING with the attempt number, playlist intact."""
        action = Counter(requests.Timeout("timeout"), failures=99)

        with caplog.at_level(logging.WARNING, logger="watchlist"), pytest.raises(TransientError):
            with_retries(action, "connecting to the server")

        assert action.calls == len(RETRY_BACKOFF_SECONDS) == 3
        assert "attempt 1/3" in caplog.text
        assert "attempt 3/3" in caplog.text

    def test_carries_the_reason_slug_and_the_attempt_count(self):
        action = Counter(requests.Timeout("timeout"), failures=99)

        with pytest.raises(TransientError) as caught:
            with_retries(action, "reading the watchlist", reason="watchlist-unreachable")

        assert caught.value.reason == "watchlist-unreachable"
        assert caught.value.attempts == 3

    def test_unauthorized_is_re_raised_immediately(self):
        """Retrying a bad token only hammers the API, and the long backoff is the correct
        answer, not three attempts twenty seconds apart."""
        action = Counter(Unauthorized("401"), failures=99)

        with pytest.raises(Unauthorized):
            with_retries(action, "autenticacao")

        assert action.calls == 1

    def test_two_factor_required_is_re_raised_immediately(self):
        action = Counter(TwoFactorRequired("2fa"), failures=99)

        with pytest.raises(TwoFactorRequired):
            with_retries(action, "autenticacao")

        assert action.calls == 1

    def test_not_found_propagates_untouched(self):
        action = Counter(NotFound("does not exist"), failures=99)

        with pytest.raises(NotFound):
            with_retries(action, "leitura")

        assert action.calls == 1


class TestSummaryLines:
    def test_the_failure_line_keeps_the_summary_prefix(self):
        line = failure_line("server-unreachable", 95.13, attempts=3)

        assert line == "summary: state=failed reason=server-unreachable attempts=3 duration=95.1s"

    def test_the_failure_line_omits_the_attempts_when_there_are_none(self):
        assert failure_line("partial-iteration", 4.0) == (
            "summary: state=failed reason=partial-iteration duration=4.0s"
        )

    def test_the_auth_wait_line_is_the_sign_of_life(self):
        assert auth_wait_line(6 * 60 * 60) == "summary: state=auth-wait remaining=6h"
        assert auth_wait_line(2 * 60 * 60) == "summary: state=auth-wait remaining=2h"


class Response:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


class TestNotify:
    def test_does_nothing_without_a_webhook(self, base_env, monkeypatch):
        def explode(*args, **kwargs):
            raise AssertionError("there should be no POST")

        monkeypatch.setattr(requests, "post", explode)

        assert notify(load_config(base_env), "config", "a message") is False

    def test_a_2xx_answer_confirms_the_notification(self, base_env, monkeypatch):
        sent = []

        def fake_post(url, json=None, timeout=None):
            sent.append((url, json, timeout))
            return Response(200)

        monkeypatch.setattr(requests, "post", fake_post)
        cfg = load_config({**base_env, "NOTIFY_WEBHOOK_URL": "http://ha.local/hook"})

        assert notify(cfg, "auth", "Token invalido (401).") is True
        url, payload, timeout = sent[0]
        assert url == "http://ha.local/hook"
        assert payload == {
            "level": "error",
            "kind": "auth",
            "message": "Token invalido (401).",
            "host": "plex-watchlist-maintainer",
        }
        assert timeout == (5, 5)

    def test_a_non_2xx_answer_does_not_confirm_and_retries_twice(self, base_env, monkeypatch):
        """The flag is only marked on 2xx: marking it on the attempt would mean an
        unreachable Home Assistant costs the user the only notification there is."""
        calls = []

        def fake_post(url, json=None, timeout=None):
            calls.append(url)
            return Response(500)

        monkeypatch.setattr(requests, "post", fake_post)
        cfg = load_config({**base_env, "NOTIFY_WEBHOOK_URL": "http://ha.local/hook"})

        assert notify(cfg, "config", "a message") is False
        assert len(calls) == 2

    def test_a_network_failure_is_a_warning_and_never_fatal(self, base_env, monkeypatch, caplog):
        def fake_post(url, json=None, timeout=None):
            raise requests.ConnectionError("ha em baixo")

        monkeypatch.setattr(requests, "post", fake_post)
        cfg = load_config({**base_env, "NOTIFY_WEBHOOK_URL": "http://ha.local/hook"})

        with caplog.at_level(logging.WARNING, logger="watchlist"):
            assert notify(cfg, "config", "a message") is False

        assert "failed to send the notification" in caplog.text

    def test_a_network_failure_never_logs_the_webhook_address(self, base_env, monkeypatch, caplog):
        """requests puts the path of the URL in the exception message, and for a Home
        Assistant webhook the path is the secret."""

        def fake_post(url, json=None, timeout=None):
            raise requests.ConnectionError(f"Max retries exceeded with url: {url}")

        monkeypatch.setattr(requests, "post", fake_post)
        url = "http://ha.local/api/webhook/private-id"
        cfg = load_config({**base_env, "NOTIFY_WEBHOOK_URL": url})

        with caplog.at_level(logging.DEBUG, logger="watchlist"):
            assert notify(cfg, "config", "a message") is False

        assert "private-id" not in caplog.text
        assert "ConnectionError" in caplog.text
