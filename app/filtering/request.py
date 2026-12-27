"""What was asked for, as far as the filters care."""

from dataclasses import dataclass, field
from datetime import date, datetime, timezone


def to_date(v) -> date | None:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


@dataclass
class Request:
    type: str                                   # "movie" or "series"
    is_anime: bool = False
    season: int | None = None
    episode: int | None = None
    title: str = ""
    titles: list[tuple[str, str | None]] = field(default_factory=list)  # with language code
    year: int | None = None
    year_end: int | None = None
    release_years: list[int] = field(default_factory=list)
    season_year: int | None = None
    country: str | None = None
    genres: list[str] = field(default_factory=list)
    runtime: int | None = None                  # minutes
    original_language: str | None = None        # a name from LANGUAGES
    release_date: date | None = None
    episode_date: date | None = None
    episode_dates: list[str] = field(default_factory=list)
    episode_titles: list[tuple[str, str | None]] = field(default_factory=list)
    absolute_episode: int | None = None
    relative_episode: int | None = None
    other_season: int | None = None             # the same episode in another numbering
    other_episode: int | None = None
    seasons: dict[int, int] = field(default_factory=dict)       # episodes in each season
    digital_dates: list[date] = field(default_factory=list)
    any_release_dates: bool = False             # whether release dates are known at all
    conflicts: list[tuple[int | None, str | None]] = field(default_factory=list)
    next_air_date: date | None = None
    first_aired: date | None = None
    last_aired: date | None = None
    # SeaDex: hashes and groups it calls best, and everything it lists
    best_hashes: set[str] = field(default_factory=set)
    all_hashes: set[str] = field(default_factory=set)
    best_groups: set[str] = field(default_factory=set)
    all_groups: set[str] = field(default_factory=set)

    @property
    def query_type(self) -> str:
        if self.is_anime:
            return "anime.movie" if self.type == "movie" else "anime.series"
        return self.type

    def in_scope(self, types: list[str]) -> bool:
        """An empty list means every type; anime has to be named as well."""
        return not types or (self.type in types and (not self.is_anime or "anime" in types))

    def expression_context(self) -> dict:
        today = datetime.now(timezone.utc).date()

        def days(d):
            return (today - d).days if d else None
        when = self.release_date if self.type == "movie" else \
            self.episode_date or self.release_date
        latest = max(self.seasons, default=None)
        return {
            "queryType": self.query_type, "isAnime": self.is_anime, "season": self.season,
            "episode": self.episode, "genres": list(self.genres), "title": self.title,
            "year": self.year, "yearEnd": self.year_end, "runtime": self.runtime,
            "daysSinceRelease": days(when), "absoluteEpisode": self.absolute_episode,
            "originalLanguage": self.original_language,
            "hasSeaDex": bool(self.all_hashes or self.all_groups),
            "hasNextEpisode": self.next_air_date is not None,
            "daysUntilNextEpisode": None if not self.next_air_date
            else (self.next_air_date - today).days,
            "daysSinceFirstAired": days(self.first_aired),
            "daysSinceLastAired": days(self.last_aired), "latestSeason": latest,
            "ongoingSeason": self.next_air_date is not None and self.season == latest,
        }
