"""Configuration loading. Anything a restart cannot fix must raise ConfigError, which
the loop turns into exit code 4."""

from __future__ import annotations

import pytest

from main import ConfigError, load_config


class TestRequiredValues:
    def test_missing_token_is_a_config_error(self):
        """Criterion 14: PLEX_TOKEN missing exits with code 4."""
        with pytest.raises(ConfigError, match="PLEX_TOKEN"):
            load_config({"PLEX_SERVER_NAME": "Casa"})

    def test_blank_token_is_a_config_error(self):
        with pytest.raises(ConfigError, match="PLEX_TOKEN"):
            load_config({"PLEX_TOKEN": "   ", "PLEX_SERVER_NAME": "Casa"})

    def test_missing_server_name_is_a_config_error(self):
        with pytest.raises(ConfigError, match="PLEX_SERVER_NAME"):
            load_config({"PLEX_TOKEN": "t"})

    def test_baseurl_alone_is_not_enough_without_server_name(self):
        """PLEX_BASEURL overrides the URL, it does not replace the server identity: the
        access token of a shared server is still resolved by account.resource(name)."""
        with pytest.raises(ConfigError, match="PLEX_SERVER_NAME"):
            load_config({"PLEX_TOKEN": "t", "PLEX_BASEURL": "http://10.0.0.2:32400"})

    def test_server_name_alone_is_enough(self, base_env):
        assert load_config(base_env).server_name == "Casa"
        assert load_config(base_env).baseurl is None

    def test_strips_a_trailing_slash_from_the_baseurl(self, base_env):
        cfg = load_config({**base_env, "PLEX_BASEURL": "http://10.0.0.2:32400/"})

        assert cfg.baseurl == "http://10.0.0.2:32400"


class TestDefaults:
    def test_matches_the_documented_defaults(self, base_env):
        cfg = load_config(base_env)

        # Not "Pendentes": a common Portuguese word the user probably already uses, and
        # appropriating their playlist would eventually delete it.
        assert cfg.playlist_name == "Pendentes (auto)"
        assert cfg.tv_libraries == ()
        assert cfg.interval_seconds == 360 * 60
        assert cfg.include_specials is False
        assert cfg.order == "airdate"
        assert cfg.notify_webhook_url is None
        assert cfg.dry_run is False
        assert cfg.log_level == "INFO"


class TestTvLibrary:
    def test_empty_means_autodetect(self, base_env):
        assert load_config(base_env).tv_libraries == ()

    def test_accepts_a_single_name(self, base_env):
        cfg = load_config({**base_env, "TV_LIBRARY": "TV Shows"})

        assert cfg.tv_libraries == ("TV Shows",)

    def test_accepts_a_comma_separated_list(self, base_env):
        """Anyone with anime in a separate library needs this."""
        cfg = load_config({**base_env, "TV_LIBRARY": "TV Shows,Anime"})

        assert cfg.tv_libraries == ("TV Shows", "Anime")

    def test_trims_whitespace_and_drops_empty_entries(self, base_env):
        cfg = load_config({**base_env, "TV_LIBRARY": " TV Shows , , Anime "})

        assert cfg.tv_libraries == ("TV Shows", "Anime")


class TestBooleans:
    @pytest.mark.parametrize("raw", ["true", "TRUE", "1", "yes", "on"])
    def test_accepts_truthy_spellings(self, base_env, raw):
        assert load_config({**base_env, "DRY_RUN": raw}).dry_run is True

    @pytest.mark.parametrize("raw", ["false", "FALSE", "0", "no", "off"])
    def test_accepts_falsy_spellings(self, base_env, raw):
        assert load_config({**base_env, "DRY_RUN": raw}).dry_run is False

    def test_rejects_anything_else(self, base_env):
        with pytest.raises(ConfigError, match="INCLUDE_SPECIALS"):
            load_config({**base_env, "INCLUDE_SPECIALS": "maybe"})


class TestIntervalAndOrder:
    def test_interval_is_converted_to_seconds(self, base_env):
        assert load_config({**base_env, "INTERVAL_MINUTES": "30"}).interval_seconds == 1800

    def test_rejects_a_non_numeric_interval(self, base_env):
        with pytest.raises(ConfigError, match="INTERVAL_MINUTES"):
            load_config({**base_env, "INTERVAL_MINUTES": "seis horas"})

    def test_rejects_a_zero_interval(self, base_env):
        with pytest.raises(ConfigError, match="INTERVAL_MINUTES"):
            load_config({**base_env, "INTERVAL_MINUTES": "0"})

    @pytest.mark.parametrize("order", ["airdate", "title", "TITLE"])
    def test_accepts_the_documented_orders(self, base_env, order):
        assert load_config({**base_env, "ORDER": order}).order == order.lower()

    def test_rejects_an_unknown_order(self, base_env):
        with pytest.raises(ConfigError, match="ORDER"):
            load_config({**base_env, "ORDER": "random"})

    def test_rejects_an_unknown_log_level(self, base_env):
        with pytest.raises(ConfigError, match="LOG_LEVEL"):
            load_config({**base_env, "LOG_LEVEL": "VERBOSE"})

    @pytest.mark.parametrize("level", ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"])
    def test_accepts_every_logging_level(self, base_env, level):
        """The documented set is the logging module's, CRITICAL included."""
        assert load_config({**base_env, "LOG_LEVEL": level.lower()}).log_level == level


class TestDryRunDefault:
    def test_absent_dry_run_means_the_script_writes(self, base_env):
        """Criterion 21: bool(os.getenv("DRY_RUN", "false")) is True in Python, which
        would silently switch writing off with the default configuration."""
        assert load_config(base_env).dry_run is False

    def test_explicit_false_means_the_script_writes(self, base_env):
        assert load_config({**base_env, "DRY_RUN": "false"}).dry_run is False
