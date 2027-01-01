from app.debrid.base import CachedFile, pick_file
from app.parsing.unsafe import is_program


def test_programs_and_disguised_names():
    for n in ("Avengers 2160p Refl\u202evkm.exe", "Movie.mkv.exe", "setup.msi", "movie.scr",
              "Film \u202e4pm.zip"):
        assert is_program(n), n
    for n in ("Movie.2026.DVD.SCR", "movie.2026.hd.scr", "The.Bat", "Film.2026.1080p.mkv",
              "www.site.com - Film 2026"):
        assert not is_program(n), n


def test_a_program_is_never_the_file_played():
    exe = CachedFile(0, "Film/Film.exe", 900)
    assert pick_file([exe], None, None, None) is None
    assert pick_file([exe], 0, None, None) is None
    video = CachedFile(1, "Film/Film.mkv", 100)
    assert pick_file([exe, video], None, None, None) is None     # a trap, all of it


def test_a_fake_readme_video_and_what_comes_with_it():
    from app.parsing.unsafe import is_bait
    for n in ("readme.mkv", "Film/readme/readme.mkv", "READ ME.mp4", "How to play.avi"):
        assert is_bait(n), n
    assert not is_bait("Readme.If.You.Dare.2026.1080p.mkv")
    assert not is_bait("Film/readme.txt")
    exe, readme = CachedFile(0, "F/F.exe", 1200), CachedFile(1, "F/readme/readme.mkv", 1500)
    assert pick_file([exe, readme], 1, None, None) is None
    assert pick_file([readme], None, None, None) is None
