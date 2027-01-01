"""Matching parsed torrent titles against canonical Cinemeta titles."""

import html
import base64
import binascii
import difflib
import re
import unicodedata

from .titles import ParsedTitle, parse_title

_WORDS = re.compile(r"[a-z0-9]+")


def _norm(s: str) -> set[str]:
    return set(_WORDS.findall(s.lower()))


def _tokens(s: str) -> list[str]:
    return _WORDS.findall(s.lower())


def title_matches(parsed_raw: str, canonical: str) -> bool:
    """Loose containment: all canonical title words must appear in the torrent
    name (order-insensitive).
    Edge case: a title whose words normalize to a single repeated token
    ("Lady Lady!!" → {lady}) — the word must occur ≥2× (or merged, e.g.
    "ladylady") or every "The Lady"-ish result slips through."""
    want_seq = [w for w in _tokens(canonical) if w not in {"the", "a", "an", "of", "and"}]
    want = set(want_seq)
    have = _norm(parsed_raw)
    if len(want) == 1 and len(want_seq) > 1:
        w = next(iter(want))
        toks = _tokens(parsed_raw)
        for i, tok in enumerate(toks[:5]):
            if tok == w and i + 1 < len(toks) and toks[i + 1] == w:
                return True
            if len(tok) > len(w) and tok.count(w) >= 2:
                return True
        return False
    return bool(want) and want <= have


_RE_SERIES_PACK = re.compile(
    r"\b(complete|season|series|miniseries)\b.*\bs\d{1,2}\b"
    r"|\bs\d{1,2}\b.*\b(complete|season|series)\b", re.I)
_RE_NOT_THIS = re.compile(r"\(\s*not\s+", re.I)


# longer versions released under a name of their own ("Avengers: Endgame
# Encore", "The Office Superfan Episodes"), often dated when they came out
_RERELEASE = re.compile(r"\b(?:encore|superfan)\b", re.I)


def rerelease_of(name: str, titles) -> bool:
    """The name carries such a word and the asked title itself does not."""
    return bool(_RERELEASE.search(name or "")) \
        and not any(_RERELEASE.search(t or "") for t in titles)


def movie_matches(p: ParsedTitle, canonical: str, year: int | None,
                  tol: int = 1, drop_no_year: bool = False) -> bool:
    if _RE_NOT_THIS.search(p.raw):
        return False
    if not title_matches(p.raw, canonical):
        return False
    if p.seasons or p.episodes or _RE_SERIES_PACK.search(p.raw):
        return False
    if not starts_with_title(p.raw, canonical, year):
        return False
    if year is None:
        return True
    if p.year is None:
        return not drop_no_year
    if rerelease_of(p.raw, [canonical]) and p.year > year:
        return True
    return abs(p.year - year) <= tol


def episode_matches(p: ParsedTitle, canonical: str, season: int, episode: int) -> bool:
    if not title_matches(p.raw, canonical) or not starts_with_title(p.raw, canonical) \
            or season_range_excludes(p.raw, season):
        return False
    if episode in p.episodes and (not p.seasons or season in p.seasons):
        return True
    if (season in p.seasons or _SEASON_RANGE.search(p.raw)) and not p.episodes:
        return True
    if not p.seasons and not p.episodes:
        return True
    return False


def another_show(filename: str, names) -> bool:
    """A file that states an episode under a name that isn't this show's:
    "Signal.S02E02" handed out as Bridezillas. A bare "E02.mkv" says nothing."""
    p = parse_title(filename)
    named = re.split(r"(?i)(?<![^\W_])s\d{1,2}[ ._-]?e\d", filename)[0].strip(" ._-([")
    return bool(p.episodes and named) and not any(
        title_matches(p.raw, n) and starts_with_title(p.raw, n) for n in names if n)


_HEADING = re.compile(r"📄\s*([^\n📦🏷🌐]+)")
_HEADING_END = re.compile(r"(?i)[\(\[{|]|(?<![^\W_])(?:s\d{1,2}(?:[ ._-]?e\d+)?|season|(?:19|20)\d\d"
                          r"|\d{3,4}p|web[ ._-]?(?:dl|rip)|hdtv|bluray)(?![^\W_])")


def another_heading(text: str, names) -> bool:
    """HDHub's post heading or file name (its 📄 line) is for some other show:
    "Signal (Season 2) WEB-DL" listed as Bridezillas, under a title line the
    add-on wrote itself. A bare "S01E02" or "Episode 2" says nothing."""
    m = _HEADING.search(text)
    if not m:
        return False
    named = _HEADING_END.split(m[1])[0].strip(" ._-:")
    if not any(c.isalpha() for c in named) or re.fullmatch(r"(?i)(?:episode|ep|e)\W*\d+", named):
        return False
    return not any(title_matches(named, n) and starts_with_title(named, n) for n in names if n)


_ARTICLES = {"the", "a", "an", "of", "and"}
# tags in square brackets, and a leading group or site name ("www UIndex org -")
_TAGS = re.compile(r"\[[^\]]*\]|【[^】]*】")
_PREFIX = re.compile(
    r"^\s*(?:(?:\([^)]*\)|www[ .]+\S+?[ .]+[a-z]{2,6}\b|[\w-]+[ .](?:com|org|net|info)(?=\s*-))"
    r"\s*[-–_:]*\s*)+", re.I)
# what may follow a title in a release's name: numbering, year, edition, pack
# and quality words. Anything else is a longer, different title ("Alien
# Romulus", "Naruto Shippuden").
_AFTER_NAME = re.compile(
    r"(?:\d+|s\d+(?:e\d+)*|e\d+|ep\d*|episodes?|\d+x\d+|\d+(?:st|nd|rd|th)|seasons?|series"
    r"|part|vol|volume|specials?|complete|completa|collection|pack|all|full|tv|show|us|uk|au|nz"
    r"|snl|integrale|saison|temporada|staffel|stagione|sezon|web|webrip|webdl|hdtv|pdtv|dsr|dvd"
    r"|dvdrip|dvdscr|bdrip|brrip|bluray|blu|uhd|hd|sd|sdtv|remux|hdrip|hc|cam|ts|telesync|amzn"
    r"|nf|dsnp|hulu|atvp|hmax|max|pcok|pmtp|cr|imax|extended|unrated|uncut|uncensored|remastered"
    r"|directors?|theatrical|final|ultimate|special|anniversary|edition|cut|criterion|proper"
    r"|repack|internal|limited|readnfo|hybrid|hdr|hdr10|dv|sdr|10bit|8bit|3d|multi|dual|dubbed"
    r"|dub|sub|subbed|eng|english|french|vostfr|truefrench|german|ita|italian|spanish|latino"
    r"|castellano|hindi|tamil|telugu|korean|japanese|chinese|russian|rus|nordic|x26[45]|h26[45]"
    r"|h|x|hevc|avc|av1|xvid|divx|aac|ac3|dts|ddp?\d*|\d{3,4}[pi]|4k|2k|batch|end|ova|ona"
    r"|movie|film|the|encore|superfan|mkv|mp4|avi|cz|sk|en|de|fr|es|pl|hu|ua|nl|pt|br|se|no|fi|dk|ger|fre|spa"
    r"|ukr|cze|pol)$")

# "Seasons 1-10", "S01-S10", "S01-31", "Season 1 to 5"
_SEASON_RANGE = re.compile(
    r"\b(?:seasons?|s)[ ._]?(\d{1,2})[ ._]?(?:-|–|~|to|thru)[ ._]?(?:seasons?|s)?[ ._]?(\d{1,2})\b",
    re.I)


def season_range_excludes(raw: str, season: int) -> bool:
    """True when the name says which seasons it holds and this is not one."""
    ranges = [(int(a), int(b)) for a, b in _SEASON_RANGE.findall(raw)]
    ranges = [(a, b) for a, b in ranges if a < b]
    return bool(ranges) and not any(a <= season <= b for a, b in ranges)


def starts_with_title(raw: str, canonical: str, year: int | None = None) -> bool:
    """The exact title: "all the words are in there somewhere" let "Traffic
    Cops" and "... Don't Call the Cops" through for the show Cops. The name, or
    one of its "/" alternatives, has to begin with the title and go straight on
    to numbering, year or quality words. A film's release year also lets the
    title follow a translated one ("Le ali della liberta - The Shawshank
    Redemption 1994")."""
    want = "".join(w for w in _tokens(canonical) if w not in _ARTICLES)
    if not want:
        return True  # a title in another script: nothing to compare with
    initials = "".join(w[0] for w in _tokens(canonical))  # "SNL"
    name = _PREFIX.sub("", _TAGS.sub(" ", html.unescape(raw)))
    parts = [(p, False) for p in re.split(r"[/|=]", name)]
    # some list the original title in brackets after a translated one
    parts += [(p, False) for p in re.findall(r"\[([^\]]*)\]", html.unescape(raw))]
    if year:
        parts += [(p, True) for p in re.split(r" ?- ", name)[1:]]
    for part, translated in parts:
        words = [w for w in _tokens(_PREFIX.sub("", part)) if w not in _ARTICLES]
        got = ""
        for i, w in enumerate(words):
            got += w
            if got == want:
                rest = words[i + 1:]
                if translated:
                    if rest[:1] == [str(year)]:
                        return True
                elif not rest or _AFTER_NAME.match(rest[0]) \
                        or (len(initials) > 2 and rest[0] == initials):
                    return True
            if not want.startswith(got):
                break
    return False


# sources that find a show by searching its name, and mark what they found as
# the right one: their answer is checked like any other
NAME_SEARCHED = {"anipm", "animepahe", "kimcartoon", "wcotv"}
_EPISODE_TAIL = re.compile(r"\s*(?:\[[^\]]*\]|\bS\d+E\d+|\bEpisode \d+)\s*$", re.I)
_SEASON_TAIL = re.compile(r"\b(?:season (\d+)|(\d+)(?:st|nd|rd|th) season)\b", re.I)


def same_show(found: str, names, season: int | None = None) -> bool:
    """A name-searched result is this very show. With a season above 1, a
    source that only numbers episodes must name the season, or its episode is
    season 1's."""
    name = _EPISODE_TAIL.sub("", _EPISODE_TAIL.sub("", found))
    if season and season > 1 and not re.search(r"\bS\d+E\d+", found, re.I):
        m = _SEASON_TAIL.search(name)
        if not m or int(m.group(1) or m.group(2)) != season:
            return False
    plain = re.sub(r"\((?:\d{4}|tv|dub|sub)\)", " ", _SEASON_TAIL.sub(" ", name), flags=re.I)

    def key(x):
        return "".join(w for w in _tokens(x) if w not in _ARTICLES)

    wanted = {key(n) for n in names if n}
    # "One Piece 1999": some sources put the first year after the name
    undated = re.sub(r"\s+(?:19|20)\d\d\s*$", "", plain)
    return any(key(x) and key(x) in wanted for x in (plain, undated))


_FILM_PACK = re.compile(r"\b(?:collection|trilogy|duology|quadrilogy|anthology|saga|pack)\b"
                        r"|(?<!\d)(?:19|20)\d\d\s*[-–]\s*(?:19|20)\d\d(?!\d)", re.I)
_YEARS = re.compile(r"(?<!\d)(?:19|20)\d\d(?![\dp])")


_PARTS = re.compile(r"[/|()\[\]{}【】《》]|(?<!\d)(?:19|20)\d\d(?![\dp])")
_VIDEO_FILE = re.compile(r"\.(?:mkv|mp4|avi|m4v|mov|wmv|ts|webm)$", re.I)


def _plain(text: str) -> str:
    """Letters and numbers of any script, without accents or case."""
    text = unicodedata.normalize("NFKD", html.unescape(text)).casefold()
    return "".join(c for c in text if c.isalnum())


def _named(text: str, known: set[str], year: int) -> bool:
    """A part of the name is exactly one of the titles (for names in other
    scripts, or with several titles side by side), and no other year is given."""
    years = [int(y) for y in _YEARS.findall(text)]
    if years and not any(abs(y - year) <= 1 for y in years):
        return False
    return any(_plain(part) in known for part in _PARTS.split(text) if _plain(part))


_SMALL = {"the", "a", "an", "of", "and"}


def _words(text: str) -> list[str]:
    text = unicodedata.normalize("NFKD", html.unescape(text)).casefold()
    return re.findall(r"[^\W_]+", "".join(c for c in text if not unicodedata.combining(c)))


def _in_order(wanted: list[str], words: list[str]) -> bool:
    rest = iter(words)
    return all(w in rest for w in wanted)


def _carries(text: str, names, year: int) -> bool:
    """The name has one of the titles in it, among whatever else it says:
    "Godfather Part I 1972", "Avengers 4 Endgame". The words of a title of two
    or more real words have to come in its order ("Doomsday Avengers" is
    another film); a shorter one ("The Godfather") has to stand as written and
    be dated the film's year."""
    years = [int(y) for y in _YEARS.findall(text)]
    dated = any(abs(y - year) <= 1 for y in years)
    if years and not dated:
        return False
    # what's in brackets is judged on its own: "Vengadores Doomsday (Avengers
    # Doomsday)" must not read as "Doomsday Avengers"
    return any(_holds(part, names, dated) for part in re.split(r"[/|()\[\]{}【】]", text))


def _holds(text: str, names, dated: bool) -> bool:
    words = _words(text)
    joined, plain = f" {' '.join(words)} ", _plain(text)
    for name in names:
        theirs = _words(name)
        real = [w for w in theirs if w not in _SMALL and not w.isdigit()]
        if not theirs:
            continue
        if any(ord(c) > 0x2E7F for c in name):      # Chinese and the like: no spaces
            if dated and len(_plain(name)) >= 2 and _plain(name) in plain:
                return True
        elif len(real) >= 2:
            if _in_order(real, words) or _plain(name) in plain:     # "End Game"
                return True
        elif dated and f" {' '.join(theirs)} " in joined:
            return True
    return False


def filed_film(title: str, filename: str | None, file_idx, names, year: int | None) -> bool:
    """A film an addon found by its IMDb id: their databases file other films
    under it ("Rifftrax - The Avengers (2012)" as Avengers: Doomsday), so the
    name has to carry one of the film's titles (`names`: every language's),
    with no other year, or be a collection spanning its year with a file pointed at."""
    if not year:
        return True
    # folder and file each on their own: across "Doomsday Avengers/Doomsday
    # Avengers" the words "Avengers ... Doomsday" would seem to be in order
    texts = [part for x in (filename, title) if x for part in x.split("/") if part.strip()]
    known = {_plain(n) for n in names} - {""}
    if any(movie_matches(parse_title(x), n, year) for x in texts for n in names
           if n.isascii()) or any(_named(x, known, year) or _carries(x, names, year)
                                  for x in texts):
        return True
    # a video file's own name settles it; only an unnamed pick rests on the pack
    if filename and _VIDEO_FILE.search(filename) and filename != title:
        return False
    if file_idx is None or not _FILM_PACK.search(title):
        return False
    years = [int(y) for y in _YEARS.findall(title)]
    return not years or min(years) <= year <= max(years)


# ------------------------------------------------ a TV episode: the exact show

_TV_WORD = re.compile(r"[^\W_]+")
# what says "a season or episode of the show named just before"
_TV_MARK = (r"s\d{1,2}(?:\s?e\d{1,4})*|\d{1,2}x\d{1,3}|seasons?|series|temporada|stagione|"
            r"saison|staffel|сезон\w*|сезоны|e\d{1,4}|ep|episode|cap|capitulo|complete")
_TV_NEXT = re.compile(rf"(?:{_TV_MARK}|all|pack|integrale|part|vol|\d{{3,4}}p|4k|web|hdtv|"
                      r"bluray|webrip|dvdrip|bdrip|hdrip|multi|extended|uncut|unrated|"
                      r"remastered|superfan|encore|german|french|latino|castellano|italian|ita|eng|rus|"
                      r"dubbed|dual|sd|hd|\d{1,2}[ao]?)$")
_TV_STATED = re.compile(rf"(?:^| )(?:s\d{{1,2}}(?:\s?e\d{{1,4}})*|\d{{1,2}}x\d{{2,3}}|seasons?|"
                        r"temporada|stagione|saison|staffel|сезон\w*|e\d{1,4})(?= |$)")
_TV_SITE = re.compile(r"(?i)^\s*(?:www\.[\w.-]+\s*[-–:]*\s*|\[[^\]]*\]\s*|【[^】]*】\s*)+")
_TV_SPLIT = re.compile(r"[/|\[\](){}【】《》]|\s[-–]\s|(?i:(?<![^\W_])a[. _]?k[. _]?a(?![^\W_]))")
_TV_ARTICLES = ("los", "las", "les", "die", "el", "la", "le")
_TV_DASHED = re.compile(r"^(.*?)[ ._](\d{1,2})-(\d{2})(?![-\d])")


def _tv_words(text: str) -> list[str]:
    text = unicodedata.normalize("NFKD", text.lower().replace("&", " and "))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return _TV_WORD.findall(re.sub(r"['’`]", "", text))


def _is_show(words: list[str], names: list[list[str]], year, country, season) -> bool:
    for name in names:
        if words[:len(name)] != name:
            continue
        rest = words[len(name):]
        if rest and country and rest[0] == country:
            rest = rest[1:]
        if rest and re.fullmatch(r"(?:19|20)\d\d", rest[0]):
            y = int(rest[0])
            dated = len(rest) > 2 and rest[1].isdigit() and rest[2].isdigit()
            if year and not dated and abs(y - year) > 1:
                continue        # the same name, another series
            return True
        if rest and re.fullmatch(r"\d{1,2}[ao]?", rest[0]):
            if len(rest) > 1 and re.fullmatch(r"temporada|stagione|saison|staffel|season|сезон\w*",
                                              rest[1]):
                return True
        elif not rest or _TV_NEXT.match(rest[0]):
            return True
        # "2-01 Title" packs: season and episode
        if season is not None and len(rest) > 1 and rest[0].isdigit() \
                and int(rest[0]) == season and rest[1].isdigit():
            return True
    return False


def other_series(title: str, filename: str | None, names, year: int | None,
                 country: str | None, season: int | None) -> bool:
    """True when the result names a season or episode of a show that isn't
    exactly this one ("Cops UK Bodycam Squad", "Road Cops" for "Cops"). A name
    that states no show ("s01E04.avi") says nothing."""
    known = [w for w in (_tv_words(n) for n in names if n) if w]
    if not known:
        return False
    for name in [n for n in known if n[0] == "the" and len(n) > 1]:
        known += [name[1:], *([a, *name[1:]] for a in _TV_ARTICLES)]
    code = {"united states": "us", "usa": "us", "us": "us", "united kingdom": "uk",
            "gb": "uk", "uk": "uk"}.get(str(country or "").split(",")[0].strip().lower())
    def judge(text):
        """True: another show. False: this one. None: names no show."""
        if not text:
            return None
        text = text.strip().split("\n")[0]
        text = re.sub(r"(?i)\.(?:mkv|mp4|avi|m4v|mov|wmv|ts|webm)$", "", text)
        text = _TV_SITE.sub("", text) or text
        words = _tv_words(text)
        mark = _TV_STATED.search(" ".join(words))
        if not mark or not mark.start() \
                or " ".join(words)[:mark.start()].strip().isdigit():
            m = _TV_DASHED.match(text)      # "Cops 25-04": season 25
            if m and season is not None and int(m[2]) != season \
                    and _is_show(_tv_words(m[1]), known, year, code, season):
                return True
            return None
        parts = [words, *(_tv_words(p) for p in _TV_SPLIT.split(text))]
        # "빈센조 Vincenzo": the name in each script on its own as well
        parts += [[w for w in p if w.isascii()] for p in list(parts)
                  if any(not w.isascii() for w in p)]
        return not any(p and _is_show(p, known, year, code, season) for p in parts)

    said = judge(filename)
    if said is None:
        return bool(judge(title))
    if said and title:
        # a pack of this show whose files are named some other way ("SB.S01E06",
        # a transliteration). A name that adds to ours ("Road Cops") is not that
        head = _tv_words(_TV_SITE.sub("", title.split("\n")[0]))
        parts = [head, *(_tv_words(x) for x in _TV_SPLIT.split(title.split("\n")[0]))]
        ours = {w for n in known for w in n if w not in ("the", "a", "of", "and")}
        theirs = _tv_words(re.split(r"(?i)s\d{1,2}[ ._-]?e\d|\d{1,2}x\d\d", filename)[0])
        if not ours & set(theirs) and judge(title) is not True \
                and any(x and _is_show(x, known, year, code, season) for x in parts):
            return False
    return said


# ------------------------- the file a relay's link plays, whatever it is labelled

_EMBEDDED = re.compile(r"(?i)(?:^|/)([a-z][a-z0-9._-]*?)[._-]s\d{1,2}[._-]?e\d{1,3}(?![0-9])")
_ROMAN = dict(zip("абвгдеёжзиійклмнопрстуфхцчшщыэюяєїґь ъ".replace(" ", ""),
                  ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "i", "i", "k", "l",
                   "m", "n", "o", "p", "r", "s", "t", "u", "f", "h", "ts", "ch", "sh",
                   "sch", "y", "e", "yu", "ya", "ye", "yi", "g", "", ""]))


def _packed(url: str) -> str:
    """The address, with what a "/play/<base64>" relay link carries inside."""
    out = [url]
    for part in re.findall(r"/play/([A-Za-z0-9_-]{40,})", url):
        try:
            out.append(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
                       .decode("utf-8", "replace"))
        except (ValueError, binascii.Error):
            pass
    return "\n".join(out)


def other_file(url: str, names) -> bool:
    """True when the video a link plays is filed as an episode of another show
    ("rookie_blue_s01e13" handed out as Cops). Sites also name files by the
    sound of a translated title, so those count, spelt loosely."""
    text = _packed(url).replace("\\/", "/")
    found = [m for m in _EMBEDDED.findall(text)]
    if not found:
        return False
    spelt = []
    for n in names:
        if not n:
            continue
        roman = "".join(_ROMAN.get(c, c) for c in n.lower())
        words = [w for w in _tv_words(roman) if w not in ("the", "a")]
        if words:
            spelt.append("".join(words))
    if not spelt:
        return False
    for head in found:
        words = [w for w in _tv_words(head.replace("_", " "))
                 if w not in ("the", "a") and not re.fullmatch(r"(?:19|20)\d\d|us|uk", w)]
        got = "".join(words)
        # a short code ("sb", "bb") names nothing
        if len(got) <= 4 or any(
                got == s or difflib.SequenceMatcher(None, got, s).ratio() >= 0.75
                for s in spelt):
            return False
    return True
