"""Porn showing up for Cops S15E01 (2026-12-29)."""

from app.parsing.adult import is_adult
from app.parsing.matching import episode_matches, movie_matches
from app.parsing.titles import parse_title


def _episode(name, show="Cops", s=15, e=1):
    return episode_matches(parse_title(name), show, s, e)


def test_adult_releases_are_dropped():
    for name in ("BlackedRaw.26.05.16.Knockout.Babes.Two.Cops.XXX.2160p",
                 "Athenea Rose And Alicia Trece Cumswap Cops 8k Povcentral",
                 "Busty Cops Protect And Serve"):
        assert is_adult((name,), ["Cops"])


def test_titles_that_use_the_word_stay():
    assert not is_adult(("xXx.2002.1080p",), ["xXx"])
    assert not is_adult(("Friends.S04E17.The.One.With.The.Free.Porn",),
                        ["Friends", "The One with the Free Porn"])
    assert not is_adult(("Cops.S15E01.720p", None), ["Cops"])


def test_unnumbered_names_must_begin_with_the_show():
    for name in ("Lilly Jade - Case No 8004841 - Tape Me Up, Just Don't Call the Cops MP4-2160p",
                 "Future Cops", "Miss And Mrs Cops", "Stray Dog: Kerberos Panzer Cops"):
        assert not _episode(name)
    for name in ("Cops", "COPS (1989) Complete 1080p", "[site] Cops Collection", "Копы / Cops",
                 "www.site.org - Cops Seasons 1-31"):
        assert _episode(name)
    assert _episode("The Office US Complete", "The Office")
    assert _episode("Saturday Night Live - SNL - Complete Seasons 1-5", "Saturday Night Live", 3)
    assert _episode("Hra o Truny = Game of Thrones (2011-2017)", "Game of Thrones")


def test_movie_without_a_year_must_begin_with_the_title():
    def movie(name):
        return movie_matches(parse_title(name), "Heat", 1995)
    assert movie("Heat 1080p BluRay") and movie("Heat.1995.Remastered")
    assert not movie("Some Other Release In The Heat")


def test_only_the_exact_title():
    assert not _episode("Traffic Cops S15E01 720p HDTV")
    assert _episode("Cops S15E01 720p HDTV") and _episode("Cops.15x01.HDTV")
    assert _episode("Cops.US.S15E01") and _episode("Cops (1989) S15E01")

    def movie(name):
        return movie_matches(parse_title(name), "Alien", 1979)
    assert movie("Alien.1979.Directors.Cut.1080p") and not movie("Alien Romulus 1979")


def test_pack_must_hold_the_season_and_episode():
    assert not _episode("Cops Seasons 1-10")
    assert _episode("Cops Season 1-31 + Specials") and _episode("Cops S01-S31")
    from app.debrid.base import CachedFile, pick_file
    pack = [CachedFile(i, f"Cops S06E{i:02}.mkv", 100, None) for i in (12, 13)]
    assert pick_file(pack, 1, 15, 1) is None
    assert pick_file(pack, None, 6, 13).name == "Cops S06E13.mkv"


def test_name_searched_sources_are_checked():
    from app.parsing.matching import same_show
    assert not same_show("Magical Girl Spec-ops Asuka Episode 1", ["Cops"], 15)
    assert not same_show("KochiKame: Tokyo Beat Cops Episode 1", ["Cops"], 15)
    assert same_show("The Simpsons S15E1", ["The Simpsons"], 15)
    assert same_show("One Piece 1999 Episode 100", ["One Piece"])
    assert same_show("Frieren Episode 3", ["Frieren"], 1)
    assert not same_show("Frieren Episode 3", ["Frieren"], 2)


def test_prefixes_and_translated_titles_stay():
    assert _episode("www UIndex org - Breaking Bad S02E01 2160p", "Breaking Bad", 2, 1)
    assert _episode("Grey&#x27;s Anatomy S23E05 720p", "Grey's Anatomy", 23, 5)
    assert movie_matches(parse_title("Побег [The Shawshank Redemption, 1994]"), "The Shawshank Redemption", 1994)
    name = "Le ali della liberta - The Shawshank Redemption (1994) 2160p"
    assert movie_matches(parse_title(name), "The Shawshank Redemption", 1994)
    assert not movie_matches(parse_title("BBC Oppenheimer The Father of the Bomb"), "Oppenheimer", 2023)


def test_lone_file_from_another_season_is_not_offered():
    from app.debrid.base import CachedFile, lacks_episode
    one = [CachedFile(0, "S14E1.avi/S14E1.avi.zip", 100, None)]
    assert lacks_episode(one, 15, 1, "COPS -- Season 1-25 -- Complete")
    assert lacks_episode(one, 15, 1)
    assert not lacks_episode(one, 14, 1, "COPS -- Season 1-25 -- Complete")


def test_sources_labels_and_adult_titles(tmp_path, monkeypatch):
    from app.parsing import adult
    monkeypatch.setattr(adult, "_FILE", tmp_path / "h.txt")
    monkeypatch.setattr(adult, "_blocked", None)
    assert adult.adult_category("XXX") and not adult.adult_category("Movies")
    assert adult.newznab_adult("6040") and not adult.newznab_adult("5040", "2000")
    assert adult.adult_request(["Adult"]) and not adult.adult_request(["Action"])
    adult.block(["AB" * 20])
    assert adult.blocked("ab" * 20) and not adult.blocked("cd" * 20)
    monkeypatch.setattr(adult, "_blocked", None)      # survives a restart
    assert adult.blocked("AB" * 20)


def test_tpb_marks_porn_categories():
    from app.scrapers.tpb import TPBScraper
    row = ('<tr><a href="https://x/browse/{}">c</a><a href="magnet:?xt=urn:btih:' + "a" * 40 +
           '" title="m">m</a><a title="Details for Name">n</a></tr>')
    assert TPBScraper._parse(row.format(505))[0].adult
    assert not TPBScraper._parse(row.format(205))[0].adult
