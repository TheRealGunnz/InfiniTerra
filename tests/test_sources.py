from app.parsing.anime import parse_anime
from app.scrapers.addon import addon_video_id, stream_title


def test_incomplete_is_not_a_batch():
    assert not parse_anime("[Group] Show [English] [Incomplete]").is_batch
    assert parse_anime("[Group] Show (Complete) [1080p]").is_batch
    assert parse_anime("[Group] Show Batch [1080p]").is_batch


def test_stream_title_prefers_the_file_name():
    s = {"description": "💿 BluRay 🎞️ HEVC\n💾 9.5 GB 👤 78\n📄 Show S01E01.mkv",
         "behaviorHints": {"filename": "Show S01E01.mkv"}}
    assert stream_title(s) == "Show S01E01.mkv"


def test_stream_title_reads_the_file_line():
    assert stream_title({"description": "📄 Show.S01E01.2160p.mkv\n💾 5 GB"}) == "Show.S01E01.2160p.mkv"


def test_stream_title_falls_back_to_the_first_line():
    assert stream_title({"title": "Show 2019 1080p\n👤 5 💾 2 GB ⚙️ ThePirateBay"}) == "Show 2019 1080p"


def test_addon_video_ids():
    assert addon_video_id("tt1", "movie", None, None, False) == "tt1"
    assert addon_video_id("tt1", "series", 2, 3, False) == "tt1:2:3"
    assert addon_video_id("kitsu:12", "series", None, 4, True) == "kitsu:12:4"
    assert addon_video_id("kitsu:12", "series", None, 4, False) is None
    assert addon_video_id("anilist:21", "series", None, 4, True) is None
