"""One playable result, as the filters see it."""

from dataclasses import dataclass, field

from .attrs import File


@dataclass(eq=False)
class Stream:
    id: str
    type: str                       # one of constants.STREAM_TYPES
    addon_id: str = ""              # the source it came from, "torrentio"
    addon: str = ""                 # the same as shown to people, "Torrentio"
    service: str | None = None
    cached: bool | None = None      # only meaningful with a service
    filename: str | None = None
    folder: str | None = None
    size: int | None = None
    folder_size: int | None = None
    age: float | None = None        # hours since it was posted
    seeders: int | None = None
    private: bool = False
    info_hash: str | None = None
    file_idx: int | None = None
    nzb_url: str | None = None
    indexer: str | None = None
    duration: float | None = None
    bitrate: float | None = None
    message: str | None = None
    library: bool = False
    id_matched: bool = False
    release_score: int = 0
    exempt: bool = False            # source with no release name to judge by
    file: File = field(default_factory=File)
    # set while filtering
    passthrough: bool | set = field(default_factory=set)
    seadex: tuple[bool, str] | None = None          # (best release, "hash" or "group")
    regex_matched: tuple[int, str | None] | None = None
    ranked_regexes: list[str] = field(default_factory=list)
    regex_score: float | None = None
    keyword_matched: bool = False
    expr_matched: tuple[int, str | None] | None = None
    ranked_exprs: list[str] = field(default_factory=list)
    expr_score: float | None = None
    # whatever is needed to build the link in the end
    payload: object = None

    def skips(self, stage: str) -> bool:
        return self.passthrough is True or stage in (self.passthrough or ())

    def effective(self, what: str) -> list[str]:
        """The values of a tag category, ["Unknown"] when there are none."""
        return getattr(self.file, what) or ["Unknown"]
