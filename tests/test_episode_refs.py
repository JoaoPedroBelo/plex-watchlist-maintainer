"""Flattening plexapi Episode objects into EpisodeRef.

The stubs here mimic only the attributes the code actually reads, which is enough to
pin the behaviour that matters: never trust raw parentIndex, and never let an episode
with unusable numbering into the ordering.
"""

from __future__ import annotations

from datetime import date, datetime

from main import _to_ref


class FakeEpisode:
    """Stands in for plexapi.video.Episode.

    seasonNumber is a property on the real class that falls back to the season object
    when parentIndex is None, so it is modelled the same way here.
    """

    def __init__(
        self,
        *,
        rating_key: int = 500,
        index: int | None = 3,
        parent_index: int | None = 2,
        season_number: int | None = None,
        title: str = "Episódio",
        aired: object = None,
    ) -> None:
        self.ratingKey = rating_key
        self.index = index
        self.parentIndex = parent_index
        self.title = title
        self.originallyAvailableAt = aired
        self._season_number = season_number

    @property
    def seasonNumber(self) -> int | None:
        if isinstance(self.parentIndex, int):
            return self.parentIndex
        return self._season_number


class TestNumbering:
    def test_reads_season_and_episode(self):
        ref = _to_ref(FakeEpisode(parent_index=4, index=7), "Série")

        assert (ref.season, ref.episode) == (4, 7)
        assert ref.code == "S04E07"

    def test_resolves_the_season_when_parent_index_is_missing(self):
        """Libraries that hide seasons inside the show (skipParent) leave parentIndex as
        None. Reading it directly would drop every episode of the show."""
        episode = FakeEpisode(parent_index=None, season_number=3, index=5)

        ref = _to_ref(episode, "Série")

        assert ref is not None
        assert (ref.season, ref.episode) == (3, 5)

    def test_skips_an_episode_with_no_resolvable_season(self):
        episode = FakeEpisode(parent_index=None, season_number=None, index=5)

        assert _to_ref(episode, "Série") is None

    def test_skips_an_episode_with_no_number(self):
        assert _to_ref(FakeEpisode(index=None), "Série") is None


class TestAirDate:
    def test_converts_a_datetime_to_a_date(self):
        ref = _to_ref(FakeEpisode(aired=datetime(2024, 3, 9, 22, 30)), "Série")

        assert ref.aired == date(2024, 3, 9)

    def test_keeps_a_missing_air_date_as_none(self):
        """Criterion: episodes without an air date sort last, so None has to survive
        this far instead of being defaulted to something comparable."""
        ref = _to_ref(FakeEpisode(aired=None), "Série")

        assert ref.aired is None

    def test_passes_a_plain_date_through(self):
        ref = _to_ref(FakeEpisode(aired=date(2022, 1, 1)), "Série")

        assert ref.aired == date(2022, 1, 1)


class TestIdentity:
    def test_carries_the_rating_key_and_show_title(self):
        ref = _to_ref(FakeEpisode(rating_key=91234), "Andor")

        assert ref.rating_key == 91234
        assert ref.show_title == "Andor"

    def test_renders_a_readable_label(self):
        ref = _to_ref(FakeEpisode(parent_index=1, index=2, title="That Would Be Me"), "Andor")

        assert str(ref) == "Andor S01E02 — That Would Be Me"
