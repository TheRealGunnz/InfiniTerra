"""NZB fetch + parse — returns the file list (largest video = playback target)
with ordered segment message-ids. Phase 1 skips RAR archives entirely."""

import re
from dataclasses import dataclass, field

from ..urlvalidate import safe_xml

import httpx


VIDEO_EXT = re.compile(r"\.(mkv|mp4|m4v|avi|mov|webm)$", re.I)
RAR_EXT = re.compile(r"\.(rar|r\d\d|par2|rev)$", re.I)


@dataclass
class NzbSegment:
    msg_id: str
    enc_size: int
    num: int = 0


@dataclass
class NzbFile:
    name: str
    subject: str
    segments: list[NzbSegment] = field(default_factory=list)

    @property
    def enc_total(self) -> int:
        return sum(s.enc_size for s in self.segments)


async def fetch_nzb(client: httpx.AsyncClient, url: str) -> list[NzbFile]:
    from ..urlvalidate import revalidated_get, url_allowed
    if not await url_allowed(url):
        raise RuntimeError("nzb url blocked")
    r = await revalidated_get(client, url, timeout=30)
    r.raise_for_status()
    if len(r.content) > 20_000_000:
        raise RuntimeError("nzb too large")
    return parse_nzb(r.text)


def parse_nzb(text: str) -> list[NzbFile]:
    root = safe_xml(text)
    if root.tag.endswith("error"):
        raise RuntimeError(f"nzb fetch: {root.get('code')} {root.get('description')}")
    out = []
    for f in root.iter():
        if not f.tag.endswith("file"):
            continue
        subject = f.get("subject") or ""
        name = _name_from_subject(subject)
        segs = []
        for g in f.iter():
            if not g.tag.endswith("segments"):
                continue
            for s in g:
                if s.tag.endswith("segment") and s.text:
                    segs.append(NzbSegment(
                        s.text.strip(), int(s.get("bytes") or 0),
                        int(s.get("number") or 0)))
        segs.sort(key=lambda s: s.num or _segnum(s.msg_id))
        out.append(NzbFile(name=name, subject=subject, segments=segs))
    return out


def pick_video(files: list[NzbFile], file_idx: int | None = None,
               season: int | None = None,
               episode: int | None = None) -> NzbFile | None:
    """Direct-video file selection — RAR/par2 entries rejected upstream.
    S/E-aware: prefers a file matching sNNeNN when multiple video files
    exist (multi-episode NZBs); falls back to largest."""
    if not files:
        return None
    video = [f for f in files
             if VIDEO_EXT.search(f.name or "")
             and "sample" not in (f.name or "").lower()]
    if not video:
        return None
    if file_idx is not None and 0 <= file_idx < len(video):
        return video[file_idx]
    if season is not None and episode is not None and len(video) > 1:
        from ..parsing.titles import parse_title
        for f in video:
            p = parse_title(f.name)
            if episode in p.episodes and (not p.seasons or season in p.seasons):
                return f
        for f in video:
            if ep_match(f.name, episode):
                return f
    return max(video, key=lambda f: f.enc_total)


_RE_BARE_EP = re.compile(r"(?<![a-zA-Z0-9])e(\d{1,3})(?![a-zA-Z0-9])", re.I)


def ep_match(name: str, episode: int) -> bool:
    """Bare 'eNN' episode fallback — show.e05.mkv style names the global
    title parser doesn't cover."""
    m = _RE_BARE_EP.search(name)
    return bool(m) and int(m.group(1)) == episode


def _name_from_subject(subject: str) -> str:
    m = re.search(r'"([^"]+)"', subject)
    if m:
        return m.group(1)
    m = re.search(r"([\w.\-]+\.(?:mkv|mp4|m4v|avi|mov|webm|rar|r\d\d|par2))",
                  subject, re.I)
    return m.group(1) if m else subject


def _segnum(msg_id: str) -> int:
    return int(re.sub(r"\D", "", msg_id) or 0)
