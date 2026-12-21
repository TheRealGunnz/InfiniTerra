from dataclasses import dataclass, field

from .attrs import File


@dataclass(eq=False)
class Stream:
    id: str
    type: str
    addon_id: str = ""
    addon: str = ""
    service: str | None = None
    cached: bool | None = None
    filename: str | None = None
    folder: str | None = None
    size: int | None = None
    folder_size: int | None = None
    age: float | None = None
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
    exempt: bool = False
    file: File = field(default_factory=File)
    passthrough: bool | set = field(default_factory=set)
    seadex: tuple[bool, str] | None = None
    regex_matched: tuple[int, str | None] | None = None
    ranked_regexes: list[str] = field(default_factory=list)
    regex_score: float | None = None
    keyword_matched: bool = False
    expr_matched: tuple[int, str | None] | None = None
    ranked_exprs: list[str] = field(default_factory=list)
    expr_score: float | None = None
    payload: object = None

    def skips(self, stage: str) -> bool:
        return self.passthrough is True or stage in (self.passthrough or ())

    def effective(self, what: str) -> list[str]:
        return getattr(self.file, what) or ["Unknown"]
