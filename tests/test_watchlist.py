"""Reading the watchlist.

Criterion 12 (a watchlist longer than one page is processed whole) has exactly one
executable verification: a stub of account.watchlist() that answers in two pages. There is
no practical way for the user to get past Discover's page size of 100 just to test it by
hand, so this file is that criterion's only proof.
"""

from __future__ import annotations

import logging

import pytest
from plexapi.exceptions import BadRequest, Unauthorized

from main import TransientError, read_watchlist, revalidate_account

PAGE_SIZE = 100


class PagedAccount:
    """Stub of MyPlexAccount.

    plexapi paginates internally (X-Plex-Container-Start / Size) until the results are
    exhausted and returns the flattened list, so the double models the flattened result
    and records whether `maxresults` was passed — which is the only way to truncate the
    list by accident.
    """

    def __init__(self, pages: list[list[object]]) -> None:
        self.pages = pages
        self.maxresults_seen: list[object] = []
        self.libtypes: list[object] = []

    def watchlist(self, libtype=None, maxresults=None, **kwargs):  # noqa: ARG002
        self.maxresults_seen.append(maxresults)
        self.libtypes.append(libtype)
        return [item for page in self.pages for item in page]

    def ping(self) -> bool:
        return True


class FailingAccount:
    def __init__(self, error: Exception, *, alive: bool = True) -> None:
        self.error = error
        self.alive = alive
        self.pings = 0

    def watchlist(self, libtype=None, **kwargs):  # noqa: ARG002
        raise self.error

    def ping(self) -> bool:
        self.pings += 1
        return self.alive


def two_pages() -> PagedAccount:
    first = [object() for _ in range(PAGE_SIZE)]
    second = [object() for _ in range(37)]
    return PagedAccount([first, second])


class TestPagination:
    def test_every_item_of_both_pages_is_returned(self):
        """Criterion 12: the processed total matches the real total."""
        account = two_pages()

        assert len(read_watchlist(account)) == PAGE_SIZE + 37

    def test_maxresults_is_never_passed(self):
        account = two_pages()

        read_watchlist(account)

        assert account.maxresults_seen == [None]

    def test_no_libtype_is_requested(self):
        """Asking for libtype="show" is what made every film on the watchlist invisible.
        See tests/test_movies.py and ADR-013."""
        account = two_pages()

        read_watchlist(account)

        assert account.libtypes == [None]

    def test_the_page_count_is_observable_in_debug(self, caplog):
        account = two_pages()

        with caplog.at_level(logging.DEBUG, logger="watchlist"):
            read_watchlist(account)

        assert "137" in caplog.text

    def test_an_empty_watchlist_is_not_an_error(self):
        assert read_watchlist(PagedAccount([[]])) == []


class TestClassification:
    def test_a_transient_failure_stays_transient_when_the_account_still_answers(self):
        account = FailingAccount(BadRequest("500"), alive=True)

        with pytest.raises(TransientError) as caught:
            read_watchlist(account)

        assert caught.value.reason == "watchlist-unreachable"
        assert caught.value.attempts == 3
        assert account.pings == 1

    def test_a_failure_becomes_authentication_when_the_account_stops_answering(self):
        """It is not verified that Discover answers 401 with an invalid token. The light
        plex.tv call is what turns a fake "transient" into the real diagnosis."""
        account = FailingAccount(BadRequest("400"), alive=False)

        with pytest.raises(Unauthorized):
            read_watchlist(account)

    def test_unauthorized_is_never_retried(self):
        account = FailingAccount(Unauthorized("401"))

        with pytest.raises(Unauthorized):
            read_watchlist(account)

        assert account.pings == 0


class TestRevalidateAccount:
    def test_a_live_account_is_silent(self):
        assert revalidate_account(FailingAccount(BadRequest("x"), alive=True)) is None

    def test_a_dead_account_raises_unauthorized(self):
        with pytest.raises(Unauthorized):
            revalidate_account(FailingAccount(BadRequest("x"), alive=False))

    def test_an_inconclusive_ping_is_not_an_authentication_verdict(self):
        class Exploding:
            def ping(self):
                raise TimeoutError("rede em baixo")

        assert revalidate_account(Exploding()) is None
