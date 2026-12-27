"""Anime filename parsing via anitopy — the [Group] Title - ep (res) [hash]
grammar, which the standard title parser can't handle."""

import anitopy

import re

from .titles import _RES_PATTERNS

_BATCH = re.compile(r"\b(?:batch|complete)\b", re.IGNORECASE)


class ParsedAnime:
    def __init__(self, raw: str):
        try:
            d = anitopy.parse(raw) or {}
        except Exception:
            d = {"video_resolution": None}
        self.raw = raw
        self.title: str = d.get("anime_title") or ""
        self.season: int | None = None
        if d.get("anime_season"):
            try:
                self.season = int(d["anime_season"])
            except (TypeError, ValueError):
                pass
        ep = d.get("episode_number")
        eps = ep if isinstance(ep, list) else ([ep] if ep else [])
        self.episodes: list[int] = []
        self.episode_range: tuple[int, int] | None = None
        try:
            nums = [int(x) for x in eps]
        except (TypeError, ValueError):
            nums = []
        if len(nums) == 2 and nums[0] != nums[1]:
            self.episode_range = (nums[0], nums[1])
        elif nums:
            self.episodes = nums
        self.resolution = "unknown"
        vr = d.get("video_resolution")
        probe = (vr if isinstance(vr, str) else raw)
        for canonical, pattern in _RES_PATTERNS:
            if pattern.search(probe):
                self.resolution = canonical
                break
        else:
            for canonical, pattern in _RES_PATTERNS:
                if pattern.search(raw):
                    self.resolution = canonical
                    break
        season_pack = self.season is not None and not self.episodes and not self.episode_range
        self.is_batch = (self.episode_range is not None or season_pack
                         or _BATCH.search(raw) is not None)

    def has_episode(self, ep: int) -> bool:
        if ep in self.episodes:
            return True
        if self.episode_range and self.episode_range[0] <= ep <= self.episode_range[1]:
            return True
        return self.is_batch and not self.episodes and not self.episode_range


def parse_anime(raw: str) -> ParsedAnime:
    return ParsedAnime(raw)
