import re

_TRAILER = re.compile(
    r"(?<![^\W_])(?:(?:TSR|TLR)[ ._-]?\d"
    r"|(?:teasers?|trailers?|тизеры?|трейлеры?)(?![^\W_])"
    r"(?=[\s._\-#№,()\[\]]*(?:$|\d|4k\b|uhd\b|hd\b|(?:mkv|mp4|mov|avi|webm)$)))", re.I)


def is_trailer(name: str | None) -> bool:
    if not name:
        return False
    m = _TRAILER.search(name.split("/")[-1])
    return bool(m) and "+" not in name.split("/")[-1][:m.start()]
