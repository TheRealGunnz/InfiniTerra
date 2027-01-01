import asyncio

from app import waiting


def test_the_lines():
    got = waiting.lines("TorBox", {"state": "downloading", "percent": 6.4, "eta": 4800})
    assert got[:3] == ["Still downloading on TorBox", "6% done", "Time left: about 1 h 20 min"]
    assert waiting.lines("TorBox", {"state": "queued"})[1] == "Not started yet"
    assert waiting.time_left(None) == "Time left: not known yet"
    assert waiting.time_left(70) == "Time left: about 1 minute"


def test_a_notice_is_a_video(tmp_path, monkeypatch):
    monkeypatch.setattr(waiting, "folder", lambda: tmp_path)
    name = asyncio.run(waiting.notice(["Still downloading", "4% done: 50% of 'x'"]))
    assert name and (tmp_path / name).read_bytes()[4:8] == b"ftyp"
    assert [p.name for p in tmp_path.iterdir()] == [name]
