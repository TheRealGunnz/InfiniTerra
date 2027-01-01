"""Trailers and teasers filed as the film or episode they advertise."""

import re

# the word has to end the name or lead into a number or a picture tag, so
# "Trailer Park Boys" and "The Teaser Method" are not caught; TSR1/TLR2 are
# the cinema labels for teaser and trailer
_TRAILER = re.compile(
    r"(?<![^\W_])(?:(?:TSR|TLR)[ ._-]?\d"
    r"|(?:teasers?|trailers?|тизеры?|трейлеры?)(?![^\W_])"
    r"(?=[\s._\-#№,()\[\]]*(?:$|\d|4k\b|uhd\b|hd\b|(?:mkv|mp4|mov|avi|webm)$)))", re.I)


def is_trailer(name: str | None) -> bool:
    if not name:
        return False
    m = _TRAILER.search(name.split("/")[-1])
    # "Film + Trailers" is the film with extras
    return bool(m) and "+" not in name.split("/")[-1][:m.start()]
