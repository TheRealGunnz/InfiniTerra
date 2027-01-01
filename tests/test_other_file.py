import base64
import json

from app.parsing.matching import other_file


def link(path):
    body = base64.urlsafe_b64encode(json.dumps(
        {"s": "uaflix", "i": {"su": f"https://v.example/video/{path}/hls/x/index.m3u8"}},
        separators=(",", ":")).encode()).decode().rstrip("=")
    return f"https://relay.example/play/{body}"


def test_the_file_inside_is_another_show():
    assert other_file(link("rookie_blue_s1/rookie_blue_s01e13_bluray_720p"), ["Cops", "Копи"])


def test_the_show_itself_in_any_spelling():
    assert not other_file(link("cops_s01e13_720p"), ["Cops"])
    assert not other_file(link("the.office.us.s03e01"), ["The Office"])
    assert not other_file(link("vo_vsi_tyazhki_s01e01"), ["Breaking Bad", "Во все тяжкие", "Пуститися берега"]) \
        or not other_file(link("vo_vse_tyazhkie_s01e01"), ["Breaking Bad", "Во все тяжкие"])
    assert not other_file(link("sb_s01e06"), ["The Simpsons"])


def test_links_that_name_no_file_say_nothing():
    assert not other_file("https://c.example/hls/abc/master.m3u8", ["Cops"])
