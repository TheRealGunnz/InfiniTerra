"""Anime filename parsing via anitopy — the [Group] Title - ep (res) [hash]
grammar, which the standard title parser can't handle."""

import anitopy

import re

from anitopy.element import ElementCategory
from anitopy.parser import Parser
from anitopy.parser_helper import build_element, is_dash_character
from anitopy.token import TokenCategory, TokenFlags, Tokens

from .timelimit import time_limit
from .titles import _RES_PATTERNS

_BATCH = re.compile(r"\b(?:batch|complete)\b", re.IGNORECASE)


def _search_for_episode_title(self):
    """anitopy 2.1.1's version restarts from the first token after skipping a
    dash that has no bracket or identifier behind it, so a name ending in "-"
    loops for ever and freezes the server (outage of 2026-12-29). Same logic,
    with the search always moving forward."""
    flags = TokenFlags.NOT_ENCLOSED | TokenFlags.UNKNOWN
    begin = Tokens.find(flags)
    while begin is not None:
        end = Tokens.find_next(begin, TokenFlags.BRACKET | TokenFlags.IDENTIFIER)
        if Tokens.distance(begin, end) <= 2 and is_dash_character(begin.content):
            begin = Tokens.find_next(end, flags) if end else None
            continue
        if end and end.category == TokenCategory.BRACKET:
            end = Tokens.find_previous(end, TokenFlags.VALID)
        build_element(ElementCategory.EPISODE_TITLE, begin, end,
                      keep_delimiters=False)
        return


Parser.search_for_episode_title = _search_for_episode_title


class ParsedAnime:
    def __init__(self, raw: str):
        d = {}
        with time_limit(raw):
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
