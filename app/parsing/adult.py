"""Keeps adult releases out of film and series results. A marker the request
itself carries ("xXx", an episode called "The One with the Free Porn") does
not count against a release."""

import re
from pathlib import Path

_MARKERS = re.compile(
    r"\b(?:xxx|porn|porno|pornhub|hentai|onlyfans|blowjob|handjob|deepthroat|creampie|cumshot"
    r"|cumswap|gangbang|milf|fuck(?:s|ed|ing)?|busty|brazzers|blacked(?: ?raw)?|bangbros"
    r"|naughty ?america|reality ?kings|evil ?angel|digital ?playground|povcentral|tushy ?raw"
    r"|bang ?bus|fake ?taxi|anal|nsfw|jav|blowbang|pornstars?|cumshots?|cumming|squirting"
    r"|tushy|vixen|nubiles?(?: ?films)?|mofos|team ?skeet|pure ?taboo|adult ?time|dorcel|sex ?art"
    r"|met ?art|femjoy|legal ?porno|anal ?vids|many ?vids|fansly|chaturbate|stripchat|x ?videos"
    r"|x ?hamster|pov ?d|wow ?girls|x ?art|hegre|kink ?com|8 ?teen ?sex|big ?tits|big ?cocks?"
    r"|step ?(?:mom|sis|sister|daughter) ?(?:sex|fucks?)|p2p ?xc|xxxclub)\b")


def _words(s: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", s.lower()))


def is_adult(names, asked=()) -> bool:
    """True when any of the release's names (torrent, folder, file) carries an
    adult marker that none of the asked titles does."""
    allowed = set()
    for a in asked:
        allowed.update(m.group().replace(" ", "") for m in _MARKERS.finditer(_words(a or "")))
    return any(m.group().replace(" ", "") not in allowed
               for n in names if n for m in _MARKERS.finditer(_words(n)))


# categories as the sources name them: "XXX", "Porn", The Pirate Bay's 5xx and
# Newznab's 6000s are passed in by the parser that knows the numbering
def adult_category(label) -> bool:
    return bool(re.search(r"xxx|porn|\badult\b|hentai", str(label or ""), re.I))


def newznab_adult(*ids) -> bool:
    return any(str(i).isdigit() and 6000 <= int(i) < 7000 for i in ids)


_GENRES = {"adult", "hentai", "porn", "pornography"}


def adult_request(genres) -> bool:
    return any(str(g).strip().lower() in _GENRES for g in genres or [])


# releases a source filed as adult. Remembered, so that the same release found
# elsewhere under an innocent name, or played from an old link, stays blocked
_FILE = Path("data/adult-hashes.txt")
_blocked: set[str] | None = None


def _known() -> set[str]:
    global _blocked
    if _blocked is None:
        try:
            _blocked = set(_FILE.read_text().split())
        except OSError:
            _blocked = set()
    return _blocked


def blocked(info_hash: str) -> bool:
    return (info_hash or "").lower() in _known()


def block(hashes) -> None:
    new = {h.lower() for h in hashes if h} - _known()
    if not new:
        return
    _known().update(new)
    try:
        _FILE.parent.mkdir(parents=True, exist_ok=True)
        with _FILE.open("a") as f:
            f.write("".join(h + "\n" for h in sorted(new)))
    except OSError:
        pass  # still blocked until the next restart
