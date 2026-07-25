"""Which episode represents a show in the playlist.

This is the most important function in the project and the one the specification went
back and forth on. Each test names the acceptance criterion it covers
(docs/specs/spec-plex-pendentes.md §9).
"""

from __future__ import annotations

from conftest import ep, season

from main import choose_episode, exclusion_reason, highest_watched


class TestHighestWatched:
    def test_returns_none_when_nothing_was_watched(self):
        assert highest_watched([], include_specials=False) is None

    def test_uses_numbering_not_insertion_order(self):
        watched = [ep(5, 10), ep(1, 1), ep(3, 4)]

        assert highest_watched(watched, include_specials=False) == (5, 10)

    def test_ignores_season_zero_when_specials_are_excluded(self):
        watched = [ep(2, 3), ep(0, 99)]

        assert highest_watched(watched, include_specials=False) == (2, 3)

    def test_counts_season_zero_when_specials_are_included(self):
        watched = [ep(2, 3), ep(0, 99)]

        assert highest_watched(watched, include_specials=True) == (2, 3)


class TestOnDeckPath:
    def test_prefers_on_deck_when_it_moves_forward(self):
        on_deck = ep(2, 4)
        watched = season(1, 10) + season(2, 3)
        unwatched = [ep(2, 4), ep(2, 5)]

        assert choose_episode(on_deck, watched, unwatched, False) == on_deck

    def test_uses_on_deck_for_a_show_never_started(self):
        on_deck = ep(1, 1)

        assert choose_episode(on_deck, [], season(1, 10), False) == on_deck

    def test_skips_on_deck_from_season_zero_when_specials_excluded(self):
        """Criterion: season 0 is excluded by default, and the server's On Deck does not
        know about that setting."""
        on_deck = ep(0, 1)
        unwatched = [ep(0, 1), ep(1, 1)]

        assert choose_episode(on_deck, [], unwatched, False) == ep(1, 1)

    def test_accepts_on_deck_from_season_zero_when_specials_included(self):
        on_deck = ep(0, 1)
        unwatched = [ep(0, 1), ep(1, 1)]

        assert choose_episode(on_deck, [], unwatched, True) == on_deck


class TestFallbackWhenOnDeckIsNone:
    def test_falls_back_when_the_show_fell_out_of_the_on_deck_window(self):
        """The whole reason this script exists: the server's On Deck window is 16 weeks
        by default, so shows finished months ago return None."""
        watched = season(1, 10) + [ep(2, 1), ep(2, 2)]
        unwatched = [ep(2, 3), ep(2, 4)]

        assert choose_episode(None, watched, unwatched, False) == ep(2, 3)

    def test_picks_the_first_episode_when_nothing_was_ever_watched(self):
        assert choose_episode(None, [], season(1, 5), False) == ep(1, 1)

    def test_returns_none_when_everything_was_watched(self):
        assert choose_episode(None, season(1, 10), [], False) is None


class TestAcceptanceCriteria:
    def test_criterion_10_half_played_episode_is_the_one_chosen(self):
        """An episode left half-played has viewCount == 0, so unwatched() returns it and
        it counts as pending."""
        half_played = ep(3, 5)
        watched = season(3, 4)

        assert choose_episode(None, watched, [half_played, ep(3, 6)], False) == half_played

    def test_criterion_11_skipped_first_season_never_goes_back(self):
        """Season 1 skipped, season 2 partially watched: the choice must come from
        season 2, never from season 1."""
        watched = [ep(2, 1), ep(2, 2), ep(2, 3)]
        unwatched = season(1, 10) + [ep(2, 4), ep(2, 5)]

        chosen = choose_episode(None, watched, unwatched, False)

        assert chosen == ep(2, 4)
        assert chosen.season == 2

    def test_criterion_11_with_a_fully_watched_second_season(self):
        watched = season(2, 10)
        unwatched = season(1, 10) + [ep(3, 1)]

        assert choose_episode(None, watched, unwatched, False) == ep(3, 1)

    def test_criterion_16_rewatching_an_early_episode_keeps_pointing_forward(self):
        """Watched up to season 5, then revisited an episode of season 1. The server
        offers S01E02 as On Deck; accepting it would walk the list backwards."""
        watched = season(1, 10) + season(2, 10) + season(3, 10) + season(4, 10) + season(5, 8)
        unwatched = [ep(5, 9), ep(5, 10)]
        on_deck_from_server = ep(1, 2)

        chosen = choose_episode(on_deck_from_server, watched, unwatched, False)

        assert chosen == ep(5, 9)
        assert chosen.season == 5

    def test_criterion_16_when_the_rewatch_left_nothing_ahead(self):
        """Same rewatch, but the show is finished: nothing is pending, so it stays out
        of the playlist instead of pointing at season 1."""
        watched = season(1, 10) + season(2, 10)
        unwatched = []

        assert choose_episode(ep(1, 2), watched, unwatched, False) is None

    def test_nothing_pending_above_the_last_watched_is_excluded(self):
        """Only older gaps are left. Going back would contradict §6, so the show does
        not enter the playlist."""
        watched = [ep(3, 1)]
        unwatched = [ep(1, 4), ep(2, 7)]

        assert choose_episode(None, watched, unwatched, False) is None

    def test_only_specials_pending_is_excluded_by_default(self):
        assert choose_episode(None, season(1, 10), [ep(0, 1)], False) is None


class TestExclusionReason:
    def test_explains_a_fully_watched_show(self):
        assert exclusion_reason(None, season(1, 3), [], False) == "todos os episodios vistos"

    def test_explains_specials_only(self):
        reason = exclusion_reason(None, season(1, 3), [ep(0, 1)], False)

        assert "temporada 0" in reason

    def test_explains_a_gap_below_the_last_watched(self):
        reason = exclusion_reason(None, [ep(3, 1)], [ep(1, 4)], False)

        assert "S03E01" in reason
