"""Fixtures and test doubles shared by the test suite.

The selection rules are tested against plain EpisodeRef values, with no Plex server and
no mocking of plexapi's object graph. Everything that talks to the network is tested
against the small doubles at the bottom of this file, which record the calls they receive
so the tests can assert on the *order* of the writes — the part of the reconciliation
that is load-bearing.
"""

from __future__ import annotations

import logging
import sys
from datetime import date
from pathlib import Path

import pytest
from plexapi.exceptions import NotFound

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from main import EpisodeRef  # noqa: E402


def ep(
    season: int,
    episode: int,
    *,
    show: str = "Série",
    title: str | None = None,
    aired: date | None = None,
    rating_key: int | None = None,
) -> EpisodeRef:
    """Build an episode reference. rating_key defaults to a value derived from the
    position, so tests can assert on identity without bookkeeping."""
    return EpisodeRef(
        rating_key=rating_key if rating_key is not None else season * 1000 + episode,
        show_title=show,
        season=season,
        episode=episode,
        title=title if title is not None else f"Episódio {episode}",
        aired=aired,
    )


def season(number: int, count: int, *, show: str = "Série") -> list[EpisodeRef]:
    """A whole season, episodes 1..count."""
    return [ep(number, index, show=show) for index in range(1, count + 1)]


@pytest.fixture
def base_env() -> dict[str, str]:
    """The minimum viable environment: the token plus the server name, which is required
    even when PLEX_BASEURL is set."""
    return {"PLEX_TOKEN": "abc123token", "PLEX_SERVER_NAME": "Casa"}


@pytest.fixture(autouse=True)
def restore_logging():
    """setup_logging() replaces the root handlers, which would leave caplog deaf for
    every test that runs afterwards."""
    root = logging.getLogger()
    handlers = list(root.handlers)
    level = root.level
    app_level = logging.getLogger("pendentes").level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)
    logging.getLogger("pendentes").setLevel(app_level)


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    """The retry schedule is 5 s / 15 s / 45 s. Waiting for it would make the suite take
    a minute per failure path, so the sleep is neutralised everywhere."""
    import main

    monkeypatch.setattr(main.time, "sleep", lambda _seconds: None)


# ---------------------------------------------------------------------------
# Test doubles for the Plex objects
# ---------------------------------------------------------------------------


class FakeItem:
    """A playlist member. `type` matters: a playlist holding anything that is not an
    episode was put together by the user and must never be deleted."""

    def __init__(
        self,
        rating_key: int,
        *,
        item_type: str = "episode",
        show: str = "Série",
        season: int = 1,
        episode: int = 1,
    ) -> None:
        self.ratingKey = rating_key
        self.type = item_type
        self.grandparentTitle = show
        self.seasonEpisode = f"s{season:02d}e{episode:02d}"


class FakePlaylist:
    """Records every mutation in `calls`, in order, so tests can assert that removeItems
    comes before addItems and that reload() happens after each mutation."""

    def __init__(
        self,
        items: list[FakeItem] | None = None,
        *,
        title: str = "Pendentes (auto)",
        smart: bool = False,
        summary: str = "",
        rating_key: int = 9000,
    ) -> None:
        self._items = list(items or [])
        self.title = title
        self.smart = smart
        self.summary = summary
        self.ratingKey = rating_key
        self.calls: list[tuple] = []

    def items(self) -> list[FakeItem]:
        return list(self._items)

    def reload(self) -> None:
        self.calls.append(("reload",))

    def addItems(self, items) -> None:  # noqa: N802 — plexapi's name
        self.calls.append(("add", [item.ratingKey for item in items]))
        self._items.extend(items)

    def removeItems(self, item) -> None:  # noqa: N802 — plexapi's name
        if item not in self._items:
            raise NotFound("item nao esta na playlist")
        self.calls.append(("remove", item.ratingKey))
        self._items.remove(item)

    def delete(self) -> None:
        self.calls.append(("delete",))

    def editSummary(self, summary: str) -> None:  # noqa: N802 — plexapi's name
        self.calls.append(("summary", summary))
        self.summary = summary

    @property
    def keys(self) -> list[int]:
        return [item.ratingKey for item in self._items]

    @property
    def mutations(self) -> list[str]:
        return [call[0] for call in self.calls]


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


class FakeServer:
    def __init__(
        self,
        *,
        playlists: list[FakePlaylist] | None = None,
        sections: list[FakeSection] | None = None,
        results: list | None = None,
        friendly_name: str = "Casa",
    ) -> None:
        self._playlists = list(playlists or [])
        self.library = FakeLibrary(sections or [FakeSection(1, "TV Shows")], results)
        self.friendlyName = friendly_name

    def playlists(self, title: str | None = None, **kwargs) -> list[FakePlaylist]:
        """Mirrors plexapi: `title` is a partial server-side match and `title__iexact` is
        the client-side exact filter that main.py relies on."""
        exact = kwargs.get("title__iexact")
        found = self._playlists
        if title is not None:
            found = [p for p in found if title.casefold() in p.title.casefold()]
        if exact is not None:
            found = [p for p in found if p.title.casefold() == exact.casefold()]
        return list(found)
