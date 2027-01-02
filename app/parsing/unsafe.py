import re
from pathlib import Path

_PROGRAM = re.compile(
    r"\.(?:exe|msi|msix|appx|apk|jar|vbs|vbe|wsf|hta|ps1|lnk|pif|cpl|dmg|pkg)\s*$", re.I)
_SCRIPT = re.compile(r"(?<!dvd)(?<!bd)(?<!hd)(?<!web)\.(?:scr|bat|cmd)\s*$")
_DISGUISE = re.compile("[\u202d\u202e]")

_DECOY = re.compile(
    r"(?:^|[/\\])\W*(?:read[ ._-]*me|read[ ._-]*this|how[ ._-]*to[ ._-]*(?:play|watch|open)"
    r"|instructions?|password|codec)\W*\.(?:mkv|mp4|avi|mov|wmv|m4v|webm|ts|mpg)\s*$", re.I)

_FILE = Path(__file__).resolve().parents[2] / "data" / "unsafe-hashes.txt"
_blocked: set[str] | None = None


def is_program(name: str | None) -> bool:
    return bool(name) and bool(_PROGRAM.search(name) or _SCRIPT.search(name)
                               or _DISGUISE.search(name))


def is_bait(name: str | None) -> bool:
    return is_program(name) or bool(name and _DECOY.search(name))


def _known() -> set[str]:
    global _blocked
    if _blocked is None:
        try:
            _blocked = set(_FILE.read_text().split())
        except OSError:
            _blocked = set()
    return _blocked


def unsafe(info_hash: str | None) -> bool:
    return (info_hash or "").lower() in _known()


def mark_unsafe(hashes) -> None:
    new = {h.lower() for h in hashes if h} - _known()
    if new:
        _known().update(new)
        try:
            with _FILE.open("a") as f:
                f.write("".join(h + "\n" for h in sorted(new)))
        except OSError:
            pass
