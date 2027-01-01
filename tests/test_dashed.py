from app.debrid.base import CachedFile, lacks_episode, pick_file

PACK = [CachedFile(i, f"show/{n}.mp4", size) for i, (n, size) in enumerate(
    [("1-01 Pilot", 100), ("2-01 Back Again", 400), ("2-02 Fun", 400), ("2-10 Dive", 900)])]


def test_season_dash_episode_names():
    assert pick_file(PACK, None, 2, 1) is PACK[1]
    assert pick_file(PACK, 3, 2, 1) is PACK[1]      # a wrong index doesn't win
    assert pick_file(PACK, None, 1, 1) is PACK[0]
    assert pick_file(PACK, None, 2, 7) is None and lacks_episode(PACK, 2, 7)


def test_one_such_name_is_not_a_numbering():
    files = [CachedFile(0, "1-23 Kalari.mkv", 5), CachedFile(1, "extra.mkv", 1)]
    assert pick_file(files, None, 2, 1) is files[0]
