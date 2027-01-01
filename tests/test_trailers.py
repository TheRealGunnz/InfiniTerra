from app.debrid.base import CachedFile, pick_file
from app.parsing.trailers import is_trailer


def test_trailers_are_recognised():
    for n in ("01 AvengersDoomsday_TSR1.1_3840x1600_HEVC.mkv", "Film (2026) Teaser.mkv",
              "Film - Official Trailer 2 1080p.mp4", "Film (2019) Trailer №2.mkv", "Avengers: Doomsday Тизеры 1,2,3 (4K)"):
        assert is_trailer(n), n
    for n in ("Trailer.Park.Boys.S01E01.mkv", "The Teaser Method 2024.mkv",
              "Film 2019 1080p + Trailers", "Film.2026.1080p.mkv"):
        assert not is_trailer(n), n


def test_a_trailer_is_never_played_as_the_film():
    teaser = CachedFile(0, "F/F_TSR1.1.mkv", 500)
    film = CachedFile(1, "F/F.mkv", 400)
    assert pick_file([teaser], 0, None, None) is None
    assert pick_file([teaser, film], None, None, None) is film
