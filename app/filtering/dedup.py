"""Finds copies of the same release and keeps the best."""

import math
from functools import cmp_to_key

import regex

from .attrs import strip_repost
from .config import FilterConfig
from .stream import Stream

_EXT = regex.compile(r"(?:mkv|mp4|avi|mov|wmv|flv|webm|m4v|mpg|mpeg|3gp|3g2|m2ts|ts|vob|ogv|ogm|"
                     r"divx|xvid|rm|rmvb|asf|mxf|mka|mks|mk3d|f4v|f4p|f4a|f4b)$", regex.I)
_JUNK = regex.compile(r"[^\p{L}\p{N}+]")
_FIELD = {"releaseGroup": "group", "visualTags": "visual", "audioTags": "audio",
          "audioChannels": "channels", "edition": "editions"}
_USENET = ("usenet", "stremio-usenet")


def _round(value: float, percent: float) -> str:
    """Values within about `percent` of each other become the same."""
    if value <= 0:
        return "0"
    step = math.log(1 + percent / 100)
    return str(math.floor(math.exp(math.floor(math.log(value) / step + 0.5) * step) + 0.5))


def keys_of(s: Stream, cfg) -> list[str]:
    out = []
    if "filename" in cfg.keys and s.filename:
        out.append("f:" + _JUNK.sub("", _EXT.sub("", strip_repost(s.filename))).lower())
    if "infoHash" in cfg.keys:
        if s.type in _USENET:
            if s.nzb_url:
                out.append("h:" + s.nzb_url)
        elif s.info_hash:
            out.append(f"h:{s.info_hash}{s.file_idx or 0}")
    if "smartDetect" in cfg.keys:
        parts = []
        for a in cfg.smartDetectAttributes:
            if a in ("size", "bitrate"):
                v = getattr(s, a)
                v = None if v is None else _round(v, cfg.smartDetectRounding)
            elif a == "remastered":
                v = "true" if "Remastered" in s.file.editions else None
            else:
                v = getattr(s.file, _FIELD.get(a, a))
                v = ",".join(sorted(v)) if isinstance(v, list) else v
            if v is not None and v is not False:
                parts.append(f"{a}={v}")
        if parts:
            out.append("s:" + "|".join(parts))
    return out


def _groups(streams: list[Stream], cfg) -> list[list[Stream]]:
    """Results that share any key, also through a third one."""
    parent = list(range(len(streams)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    first: dict[str, int] = {}
    for i, s in enumerate(streams):
        for k in keys_of(s, cfg):
            if k in first:
                parent[find(i)] = find(first[k])
            else:
                first[k] = i
    out: dict[int, list[Stream]] = {}
    for i, s in enumerate(streams):
        out.setdefault(find(i), []).append(s)
    return list(out.values())


def _place(order: list[str], value) -> float:
    return order.index(value) if value in order else math.inf


class _Judge:
    """Which of two copies is better: -1 the first, 1 the second, 0 neither."""

    def __init__(self, cfg: FilterConfig, services, addons):
        self.cfg, self.services, self.addons = cfg, services, addons
        self.ties = {t.type: t.position for t in reversed(cfg.deduplicator.tiebreakers)}

    def _tie(self, a, b, kind, position):
        if self.ties.get("torrent_seeders") == position and kind in ("p2p", "uncached") \
                and a.seeders is not None and b.seeders is not None and a.seeders != b.seeders:
            return b.seeders - a.seeders
        if self.ties.get("usenet_age") == position and kind in _USENET \
                and a.age is not None and b.age is not None and abs(a.age - b.age) > 24:
            return a.age - b.age
        return 0

    def compare(self, a: Stream, b: Stream, kind: str) -> int:
        def by(x, y):
            return (x > y) - (x < y)
        if self.cfg.deduplicator.libraryBehaviour == "prefer" and a.library != b.library:
            return -1 if a.library else 1
        types = self.cfg.preferredStreamTypes
        return (by(_place(self.services, a.service), _place(self.services, b.service))
                or self._tie(a, b, kind, "before_addon")
                or by(_place(self.addons, a.addon_id), _place(self.addons, b.addon_id))
                or self._tie(a, b, kind, "after_addon")
                or by(_place(types, a.type), _place(types, b.type)))

    def best(self, streams, kind) -> Stream:
        return min(streams, key=cmp_to_key(lambda a, b: self.compare(a, b, kind)))


def _split(group: list[Stream], behaviour: str) -> tuple[list[Stream], dict[str, list[Stream]]]:
    """Results to leave alone, and the others by kind."""
    alone, kinds = [], {}
    for s in group:
        if s.skips("dedup") or s.type == "info":
            alone.append(s)
            continue
        kind = s.type
        if s.service and kind in ("debrid", *_USENET):
            # some services cannot tell; those are given the benefit of the doubt
            kind = "uncached" if s.cached is False else "cached"
        kinds.setdefault(kind, []).append(s)
    cached, uncached = kinds.get("cached"), kinds.get("uncached")
    sure = any(s.cached for s in cached or ())
    if sure and behaviour != "keep_all":
        kinds.pop("p2p", None)
    if behaviour == "aggressive" and (sure or "p2p" in kinds):
        kinds.pop("uncached", None)
    elif behaviour == "conservative" and cached and uncached:
        ready = {s.service for s in cached}
        left = [s for s in uncached if s.service not in ready]
        kinds["uncached"] = left
        if not left:
            del kinds["uncached"]
    return alone, kinds


def _union(lists) -> list[str]:
    return list(dict.fromkeys(x for lst in lists for x in lst))


def _merge(winner: Stream, group: list[Stream], fields: list[str]) -> None:
    others = [s for s in group if s is not winner]
    if not others:
        return
    f = winner.file
    if "languages" in fields or "subtitles" in fields:
        # what a probe of the file said beats what names claim
        pool = [winner, *others]
        for tier in ("probe", "indexer", "addon"):
            best = [s for s in pool if s.file.media_quality == tier]
            if best:
                pool = best
                break
        probed = pool[0].file if pool[0].file.media_quality == "probe" else None
        if probed:
            probed = next((s.file for s in pool
                           if s.file.audio_tracks or s.file.subtitle_tracks), probed)
        sources = [probed] if probed else [s.file for s in pool]
        for what, tracks in (("languages", "audio_tracks"), ("subtitles", "subtitle_tracks")):
            if what in fields:
                setattr(f, what, _union(getattr(x, what) for x in sources))
                if probed:
                    setattr(f, tracks, getattr(probed, tracks))
        f.media_quality = pool[0].file.media_quality or f.media_quality
    if "library" in fields:
        winner.library = winner.library or any(s.library for s in others)
    if "idMatched" in fields:
        winner.id_matched = winner.id_matched or any(s.id_matched for s in others)
    if "seadex" in fields and not winner.seadex:
        winner.seadex = max((s.seadex for s in others if s.seadex),
                            key=lambda x: (x[0], x[1] == "hash"), default=None)
    if "sizes" in fields:
        for a in ("size", "folder_size"):
            if getattr(winner, a) is None:
                setattr(winner, a, max((getattr(s, a) or 0 for s in others), default=0) or None)


def deduplicate(cfg: FilterConfig, streams: list[Stream], services: list[str],
                addons: list[str]) -> list[Stream]:
    dd = cfg.deduplicator
    if not dd.enabled:
        return streams
    judge = _Judge(cfg, services, addons)
    keep = {s.id: s for s in streams if s.addon_id in dd.excludeAddons}
    for group in _groups(streams, dd):
        alone, kinds = _split(group, dd.multiGroupBehaviour)
        winners = []
        for kind, members in kinds.items():
            mode = getattr(dd, kind, "disabled")
            if mode == "disabled":
                alone += members
                continue
            if dd.libraryBehaviour == "exclusive":
                members = [s for s in members if s.library] or members
            if mode == "per_service" and kind == "p2p":
                mode = "single_result"
            part = {"per_service": lambda s: s.service, "per_addon": lambda s: s.addon_id}.get(
                mode, lambda s: None)
            parts: dict = {}
            for s in members:
                parts.setdefault(part(s), []).append(s)
            winners += [judge.best(p, kind) for p in parts.values()]
        if dd.merge.enabled:
            for w in winners:
                _merge(w, group, dd.merge.fields)
        keep.update((s.id, s) for s in alone + winners)
    return list(keep.values())
