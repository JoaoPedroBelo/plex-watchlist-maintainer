"""Fixtures and test doubles shared by the test suite.

The decision logic lives in sync.py and is tested against plain data, with no Plex server
and no mocking of plexapi's object graph. Everything that talks to the network is tested
against the small doubles at the bottom of this file.
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime
from pathlib import Path

import pytest
from plexapi.exceptions import BadRequest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture
def base_env(tmp_path) -> dict[str, str]:
    """The minimum viable environment: the token plus the server name, which is required
    even when PLEX_BASEURL is set. STATE_PATH is redirected into the test's tmp_path so a
    test can never touch a real state file."""
    return {
        "PLEX_TOKEN": "abc123token",
        "PLEX_SERVER_NAME": "Home Server",
        "STATE_PATH": str(tmp_path / "state.json"),
    }


@pytest.fixture(autouse=True)
def restore_logging():
    """setup_logging() replaces the root handlers, which would leave caplog deaf for
    every test that runs afterwards."""
    root = logging.getLogger()
    handlers = list(root.handlers)
    level = root.level
    app_level = logging.getLogger("watchlist").level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)
    logging.getLogger("watchlist").setLevel(app_level)


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    """The retry schedule is 5 s / 15 s / 45 s. Waiting for it would make the suite take
    a minute per failure path, so the sleep is neutralised everywhere."""
    import main

    monkeypatch.setattr(main.time, "sleep", lambda _seconds: None)


# ---------------------------------------------------------------------------
# Test doubles for the Plex objects
# ---------------------------------------------------------------------------


class FakeSection:
    def __init__(self, key: int, title: str, section_type: str = "show") -> None:
        self.key = key
        self.title = title
        self.type = section_type


class FakeLibrary:
    def __init__(self, sections: list[FakeSection], results: list | None = None) -> None:
        self._sections = sections
        self._results = results or []
        self.searches: list[dict] = []

    def sections(self) -> list[FakeSection]:
        return list(self._sections)

    def search(self, **kwargs) -> list:
        self.searches.append(kwargs)
        guid = kwargs.get("guid")
        return [show for show in self._results if getattr(show, "guid", None) == guid]


class FakeView:
    """One entry of /status/sessions/history/all. viewedAt is a naive local datetime,
    which is what plexapi produces (datetime.fromtimestamp in utils.py)."""

    def __init__(self, viewed_at: datetime, title: str = "An Episode") -> None:
        self.viewedAt = viewed_at
        self.title = title
        self.type = "episode"


class FakeServer:
    def __init__(
        self,
        *,
        sections: list[FakeSection] | None = None,
        results: list | None = None,
        friendly_name: str = "Home Server",
        history: list[FakeView] | None = None,
    ) -> None:
        self.library = FakeLibrary(sections or [FakeSection(1, "TV Shows")], results)
        self.friendlyName = friendly_name
        self._history = list(history or [])
        self.history_calls: list[dict] = []

    def history(self, **kwargs) -> list[FakeView]:
        """Mirrors the server's contract: sorted newest first, and `viewedAt>` is a
        strict comparison — an entry exactly on the watermark must not come back, or the
        same view would trigger a pass over and over."""
        self.history_calls.append(kwargs)
        mindate = kwargs.get("mindate")
        entries = [v for v in self._history if mindate is None or v.viewedAt > mindate]
        entries.sort(key=lambda view: view.viewedAt, reverse=True)
        maxresults = kwargs.get("maxresults")
        return entries[:maxresults] if maxresults else entries


class FakeAccount:
    """Records every watchlist write, in order, so tests can assert on what was written
    and — more importantly — on what was not."""

    def __init__(self, items: list | None = None, *, reject: set[str] | None = None) -> None:
        self._items = list(items or [])
        self._reject = reject or set()
        self.added: list[str] = []
        self.removed: list[str] = []

    def watchlist(self, **kwargs) -> list:
        self.last_watchlist_kwargs = kwargs
        return list(self._items)

    def addToWatchlist(self, item) -> None:  # noqa: N802 — plexapi's name
        if item.title in self._reject:
            raise BadRequest("already on watchlist")
        self.added.append(item.title)
        self._items.append(item)

    def removeFromWatchlist(self, item) -> None:  # noqa: N802 — plexapi's name
        if item.title in self._reject:
            raise BadRequest("not on watchlist")
        self.removed.append(item.title)
        self._items = [i for i in self._items if i.title != item.title]

    def ping(self) -> bool:
        return True
