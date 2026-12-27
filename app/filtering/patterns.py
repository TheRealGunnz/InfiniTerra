"""User-written regular expressions and keywords, run safely: each test is
limited to a few milliseconds, and a whole request to a few seconds."""

import time
from functools import lru_cache

import regex

MAX_PATTERN = 20000
TEST_TIMEOUT = 0.05
REQUEST_BUDGET = 3.0
EXPRESSION_BUDGET = 5.0


class PatternError(ValueError):
    pass


def split_pattern(text: str) -> tuple[str, str]:
    """`/body/flags` or a bare body. The flag `n` is ours: "does not match"."""
    m = regex.match(r"^/(.+)/([gimuyn]*)$", text)
    return (m[1], m[2]) if m else (text, "")


@lru_cache(maxsize=4000)
def compile_pattern(text: str) -> regex.Pattern:
    if len(text) > MAX_PATTERN:
        raise PatternError(f"longer than {MAX_PATTERN} characters")
    body, flags = split_pattern(text)
    # JavaScript writes (?<name>…) and \u{1F600}, and lets [ stand in a set
    body = regex.sub(r"\\u\{([0-9a-fA-F]{1,6})\}",
                     lambda m: regex.escape(chr(min(int(m[1], 16), 0x10FFFF))), body)
    f = regex.V0 | (0 if "u" in flags else regex.ASCII)
    f |= regex.I if "i" in flags else 0
    f |= regex.M if "m" in flags else 0
    try:
        return regex.compile(body, f)
    except (regex.error, OverflowError, RecursionError) as e:
        raise PatternError(str(e)) from e


def negated(text: str) -> bool:
    return "n" in split_pattern(text)[1]


def keyword_pattern(words: list[str]) -> str:
    escaped = [regex.sub(r"\s", r"[\\s.\\-_]?",
                         regex.sub(r"([-\[\]{}()*+?.,\\^$|/])", r"\\\1", w)) for w in words]
    return rf"/(?:^|(?<![^ \[(_\-.]))({'|'.join(escaped)})(?=[ \[(\)\]_.-]|$)/i"


class Matcher:
    """Runs patterns for one request. A pattern that takes too long is dropped
    for the rest of the request and counts as not matching."""

    def __init__(self):
        self.left = REQUEST_BUDGET
        self.expression_time = EXPRESSION_BUDGET
        self.dropped: set[str] = set()
        self.seen: dict[tuple[str, str], bool] = {}

    def test(self, pattern: regex.Pattern, text: str | None) -> bool:
        if not text or pattern.pattern in self.dropped or self.left <= 0:
            return False
        key = (pattern.pattern + str(pattern.flags), text)
        if key not in self.seen:
            start = time.perf_counter()
            try:
                self.seen[key] = pattern.search(text[:600], timeout=TEST_TIMEOUT,
                                                concurrent=True) is not None
            except TimeoutError:
                self.dropped.add(pattern.pattern)
                self.seen[key] = False
            self.left -= time.perf_counter() - start
        return self.seen[key]

    def any(self, patterns, texts) -> bool:
        return any(self.test(p, t) for t in texts for p in patterns)
