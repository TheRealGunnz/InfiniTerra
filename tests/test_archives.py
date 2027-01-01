from app.debrid.base import CachedFile, only_archives, pick_file


def file(name):
    return CachedFile(name=name, size=1, file_id=0)


def test_a_pack_cached_as_one_zip_is_not_played():
    zipped = [file("S14E1.avi/S14E1.avi.zip")]
    assert only_archives(zipped) and pick_file(zipped, 718, 1, 13) is None


def test_videos_beside_an_archive_still_play():
    files = [file("Show.S01E13.mkv"), file("subs.zip")]
    assert not only_archives(files) and pick_file(files, 0, 1, 13) is files[0]
    assert not only_archives([]) and not only_archives([file("")])
