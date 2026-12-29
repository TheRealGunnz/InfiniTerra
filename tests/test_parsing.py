from app.parsing import parse_title
from app.parsing.anime import parse_anime


def test_resolution_normalization():
    assert parse_title("Movie.2024.2160p.BluRay.x265").resolution == "2160p"
    assert parse_title("Movie.2024.4K.WEB-DL").resolution == "2160p"
    assert parse_title("Movie.2024.UHD.Remux").resolution == "2160p"
    assert parse_title("Movie.2024.1080i.HDTV").resolution == "1080p"
    assert parse_title("Movie.2024.2K.WEB").resolution == "1440p"


def test_rm4k_not_2160p():
    p = parse_title("The Shawshank Redemption (1994) RM4K (1080p BluRay x265 HEVC)")
    assert p.resolution == "1080p"


def test_unknown_when_absent():
    assert parse_title("Movie.2024.WEB-DL.x264").resolution == "unknown"


def test_season_episode():
    p = parse_title("Show.Name.S02E05.1080p.WEB-DL")
    assert p.seasons == [2] and p.episodes == [5]


def test_season_pack():
    p = parse_title("Show.Name.S01.1080p.BluRay")
    assert p.seasons == [1] and p.episodes == []


def test_trash_detection():
    assert parse_title("Movie.2024.CAM.x264").is_trash
    assert parse_title("Movie.2024.TELESYNC").is_trash
    assert not parse_title("Movie.2024.1080p.WEB-DL").is_trash


def test_anime_absolute_episode():
    p = parse_anime("[SubsPlease] Sousou no Frieren - 28 (1080p) [A1B2C3D4].mkv")
    assert p.title == "Sousou no Frieren" and p.resolution == "1080p"
    assert p.has_episode(28) and not p.has_episode(5)


def test_anime_range_and_batch():
    p = parse_anime("[Erai-raws] Solo Leveling S2 - 01~13 [1080p]")
    assert p.has_episode(7) and not p.has_episode(20) and p.is_batch
    assert parse_anime("[Judas] Cowboy Bebop (Season 1) [BD 1080p]").has_episode(5)


def test_anime_defensive_parse():
    p = parse_anime("][[ ~~~~") 
    assert p.episodes == []


def test_anime_trailing_dash_does_not_hang():
    # this exact name froze the server on 2026-12-29
    p = parse_anime("Kusuriya no Hitorigoto - 02 (720p)(Multiple Subtitle)(48BEE40B)-")
    assert p.has_episode(2)


def test_stuck_name_is_skipped(monkeypatch):
    import anitopy

    from app.parsing import timelimit

    def stuck(_):
        while True:
            pass

    monkeypatch.setattr(timelimit, "LIMIT", 0.2)
    monkeypatch.setattr(anitopy, "parse", stuck)
    p = parse_anime("[Group] Show - 01")
    assert p.title == "" and not p.has_episode(1)
