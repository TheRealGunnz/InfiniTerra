import pytest

from app.parsing.matching import other_series

COPS = dict(names=["Cops"], year=1989, country="United States", season=1)


@pytest.mark.parametrize("name", [
    "Cops S01E04 720p VHSRip AAC 2.0 x264.mkv", "Cops.S01E04.Broward.County.FL.4.mkv",
    "Cops 1989 Season S01-S32 Pack", "Cops.1989.Season.S01-S36.Pack-copsTvFan",
    "Cops S01-S28", "Cops Season 1 Episode 1-6", "Cops US S01E04 WEB",
    "[group] Cops - S01E04", "Копы / Cops / S01E04", "s01E4.avi", "04 - Broward County.mp4"])
def test_the_show_itself_stays(name):
    assert not other_series(name, None, **COPS)


@pytest.mark.parametrize("name", [
    "Cops UK Bodycam Squad S01E04 720p WEB x264", "The Cops S01-S03 complete (BBC, 1999-2001)",
    "Cops.2025.S01E04.1080p.WEB.h264-BETTY.mkv", "Road.Cops.S01E04.720p.HDTV.x264",
    "Rookie Cops - Temporada 1 [HDTV 720p][Cap.104]", "Rookie.Cops.S01E04.1080p.ITA.mkv",
    "Cops.Reloaded.S01E04.HDTV.mp4", "Swift.&.Shift.Couriers.S01E04.PDTV.avi"])
def test_another_show_goes(name):
    assert other_series(name, None, **COPS)


def test_titles_with_years_and_numbers():
    assert not other_series("1923.S01E01.1080p", None, ["1923"], 2022, None, 1)
    assert not other_series("Class of 2007 S01E01", None, ["Class of 2007"], 2023, None, 1)
    assert not other_series("The.Daily.Show.2026.03.04.S01E01", None, ["The Daily Show"], 1996, None, 1)
    assert not other_series("Vincenzo.2021.E01.2160p.mp4", None, ["Vincenzo"], 2021, None, 1)
    assert not other_series("Strip Mall 2-01 Title", None, ["Strip Mall"], 2000, None, 2)


@pytest.mark.parametrize("name,show,year", [
    ("빈센조 Vincenzo.S01E01.1080p", "Vincenzo", 2021),
    ("Vincenzo.A.K.A.Binsenjo.S01E01.KOREAN.1080p", "Vincenzo", 2021),
    ("Декстер: Воскрешение / Dexter: Resurrection / Сезон: 2", "Dexter: Resurrection", 2025),
    ("Breaking Bad 1ª Temporada (2008) BDRip", "Breaking Bad", 2008),
    ("Breaking Bad 1 Temporada BDRip", "Breaking Bad", 2008),
    ("Los Simpsons 1x06 - La depresión", "The Simpsons", 1989),
    ("Simpsons S01E06", "The Simpsons", 1989),
    ("The.Office.Extended.Cut.S03E01", "The Office", 2005)])
def test_other_ways_of_writing_the_same_show(name, show, year):
    assert not other_series(name, None, [show], year, "United States", 1)


def test_short_file_names_go_by_the_pack_and_dashed_numbers_count():
    assert not other_series("The Simpsons S01", "SB.S01E06.avi", ["The Simpsons"], 1989, None, 1)
    assert other_series("Cops 25-04.mp4", None, **COPS)
    assert other_series("Cops S01E04", "Road.Cops.S01E04.mkv", **COPS)


def test_a_pack_of_the_show_may_name_its_files_another_way():
    assert not other_series("Во все тяжкие / Breaking Bad / S01",
                            "Vo.vse.tyazhkie.S01E02.avi", ["Breaking Bad"], 2008, None, 1)
    assert other_series("Cops S01", "Road.Cops.S01E04.mkv", **COPS)


def test_season_folders_and_language_tags():
    assert not other_series("1 сезон", "S01E06 Moaning Lisa.mkv", ["The Simpsons"], 1989, None, 1)
    assert not other_series("Die Simpsons GERMAN All Seasons 01-24", None, ["The Simpsons"], 1989, None, 1)
    assert other_series("Breaking.In.S01E02.720p", None, ["Breaking Bad"], 2008, None, 1)
