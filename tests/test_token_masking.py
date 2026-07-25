"""The token must never reach the logs.

plexapi builds URLs with ?X-Plex-Token=..., and those URLs surface in exception
messages. docker logs is not a safe place to keep an account token.
"""

from __future__ import annotations

import io
import logging

import pytest

from main import LOGGER_NAME, TokenMaskingFilter, setup_logging

TOKEN = "sK3cR3tT0k3nValue"


class _Stream(io.StringIO):
    """Stands in for stdout. readouterr() mirrors capsys so the assertions read the
    same way."""

    def readouterr(self):
        return type("Captured", (), {"out": self.getvalue()})()


@pytest.fixture
def captured():
    """A logger configured exactly as in the container, but writing to a buffer."""
    stream = _Stream()
    setup_logging("DEBUG", TOKEN, stream=stream)
    yield stream
    logging.getLogger().handlers.clear()


def emit(level: str, message: str, *args) -> None:
    getattr(logging.getLogger(LOGGER_NAME), level)(message, *args)


class TestQueryStringMasking:
    def test_masks_the_token_in_a_url(self, captured):
        emit("info", "GET http://server:32400/library/all?X-Plex-Token=%s", TOKEN)

        out = captured.readouterr().out

        assert TOKEN not in out
        assert "X-Plex-Token=***" in out

    def test_masks_an_unknown_token_value_in_a_url(self, captured):
        """A token belonging to someone else, or a stale one, must be masked too — the
        pattern is what matters, not the configured value."""
        emit("info", "GET /library/all?X-Plex-Token=someOtherValue123&type=2")

        out = captured.readouterr().out

        assert "someOtherValue123" not in out
        assert "X-Plex-Token=***" in out
        assert "type=2" in out

    def test_is_case_insensitive_about_the_parameter_name(self, captured):
        emit("info", "GET /library?x-plex-token=%s", TOKEN)

        assert TOKEN not in captured.readouterr().out


class TestBareTokenMasking:
    def test_masks_the_token_when_it_appears_on_its_own(self, captured):
        emit("info", "a usar o token %s", TOKEN)

        out = captured.readouterr().out

        assert TOKEN not in out
        assert "***" in out

    def test_masks_the_token_inside_an_exception_traceback(self, captured):
        try:
            raise RuntimeError(f"401 em /library/all?X-Plex-Token={TOKEN}")
        except RuntimeError:
            logging.getLogger(LOGGER_NAME).error("falhou", exc_info=True)

        out = captured.readouterr().out

        assert TOKEN not in out
        assert "RuntimeError" in out

    def test_masks_the_token_in_dict_arguments(self, captured):
        logging.getLogger(LOGGER_NAME).info("pedido %(url)s", {"url": f"?X-Plex-Token={TOKEN}"})

        assert TOKEN not in captured.readouterr().out


class TestLogFormat:
    def test_uses_the_documented_format(self, captured):
        emit("info", "mensagem de teste")

        out = captured.readouterr().out.strip()

        assert out.endswith("INFO  [pendentes] mensagem de teste")

    def test_timestamps_are_utc_with_a_z_suffix(self, captured):
        emit("info", "x")

        timestamp = captured.readouterr().out.split()[0]

        assert timestamp.endswith("Z")
        assert "T" in timestamp


class TestPlexapiLoggerIsCapped:
    def test_plexapi_stays_at_warning_even_with_log_level_debug(self, captured):
        """Its DEBUG output contains the token in clear text, so it is never raised."""
        assert logging.getLogger("plexapi").level == logging.WARNING

    def test_plexapi_debug_output_is_dropped(self, captured):
        logging.getLogger("plexapi").debug("GET ?X-Plex-Token=%s", TOKEN)

        assert captured.readouterr().out == ""


class TestFilterInIsolation:
    def test_masking_leaves_unrelated_text_untouched(self):
        record = logging.LogRecord(
            name="x",
            level=logging.INFO,
            pathname="",
            lineno=0,
            msg="watchlist=31 emparelhadas=28",
            args=None,
            exc_info=None,
        )

        TokenMaskingFilter(TOKEN).filter(record)

        assert record.msg == "watchlist=31 emparelhadas=28"

    def test_an_empty_token_still_masks_the_query_pattern(self):
        record = logging.LogRecord(
            name="x",
            level=logging.INFO,
            pathname="",
            lineno=0,
            msg="?X-Plex-Token=abc",
            args=None,
            exc_info=None,
        )

        TokenMaskingFilter("").filter(record)

        assert record.msg == "?X-Plex-Token=***"
