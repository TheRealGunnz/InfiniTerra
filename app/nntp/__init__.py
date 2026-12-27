"""Native usenet playback — Phase 1: direct-video NZBs only
(no RAR archives, no PAR2 repair). Streams NNTP segments over HTTP."""

from .nzb import NzbFile, fetch_nzb, pick_video
from .pool import NNTPPool
from .stream import stream_file

__all__ = ["NzbFile", "fetch_nzb", "pick_video", "NNTPPool", "stream_file"]
