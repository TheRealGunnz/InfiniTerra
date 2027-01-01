"""Extended cuts come through and lead the list (2026-12-29)."""

from app.filtering.attrs import parse_file
from app.parsing.matching import movie_matches
from app.parsing.titles import parse_title


def _movie(name):
    return movie_matches(parse_title(name), "Avengers: Endgame", 2019)


def test_encore_is_the_same_film():
    assert _movie("Avengers Endgame Encore (2026) 1080p WEBRip")
    assert _movie("Avengers - Endgame Encore 2019 WEB-DL 2160p")
    assert not _movie("Avengers Endgame 2026 1080p")
    assert not _movie("Avengers Doomsday Encore 2026")
    assert "Extended Edition" in parse_file("Avengers Endgame Encore 2026 1080p").editions


def test_encore_and_superfan_can_be_filtered_on():
    from app.filtering.constants import EDITIONS
    encore = parse_file("Avengers Endgame Encore 2026 1080p").editions
    fan = parse_file("The Office US S01E01 Superfan Episode 1080p").editions
    assert encore == ["Encore Edition", "Extended Edition"]
    assert fan == ["Superfan Edition", "Extended Edition"]
    assert {*encore, *fan} <= set(EDITIONS)


def test_none_is_the_regular_version():
    from types import SimpleNamespace
    from app.filtering.engine import editions

    def of(name):
        return editions(SimpleNamespace(file=parse_file(name)))

    assert "None" in of("Film 2019 1080p") and "Unknown" in of("Film 2019 1080p")
    assert "None" in of("Film 2019 IMAX REPACK 1080p")
    assert "None" not in of("Film 2019 Extended 1080p")
    assert "Unrated" in of("Film 2019 UNRATED 1080p") and "None" not in of("Film 2019 UNRATED")


def test_every_spelling_fills_the_edition_field():
    for n in ("Film 2026 Extended Cut 1080p", "Film.2026.Extended.Cut.1080p",
              "Film_2026_Extended_cut_1080p", "Film 2026 ExtendedCut 1080p",
              "Film 2026 Extended-Edition 1080p", "Film.2026.Ext.Cut.1080p",
              "Film.2026.EXTENDED.1080p"):
        assert parse_file(n).editions == ["Extended Edition"], n
    assert parse_file("Film_2026_Special_Edition").editions == ["Special Edition"]
    assert parse_file("Film.2026.The.Final.Cut").editions == ["Final Cut"]
