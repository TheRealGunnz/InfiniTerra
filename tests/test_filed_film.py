from app.parsing.matching import filed_film

NAMES = ["Avengers: Doomsday", "Vingadores: Doutor Destino", "复仇者联盟5"]


def film(title, filename=None, idx=None, year=2026):
    return filed_film(title, filename, idx, NAMES, year)


def test_other_films_filed_under_the_id_are_dropped():
    assert not film("Rifftrax - The Avengers (2012) 2160p HDR  MKV -Mesc")
    assert not film("Avengers Infinity War 2018 IMAX 1080p WEB-DL")
    assert not film("Marvel Collection (2008-2019) 1080p", idx=3)


def test_this_film_stays():
    assert film("Avengers Doomsday 2026 1080p HDTS")
    assert film("Vingadores.Doutor.Destino.2026.1080p.CAM")
    assert film("复仇者联盟5 (2026)-BD-1080p.mp4")
    assert filed_film("MCU Collection 1080p", "Avengers Endgame 2019.mkv", 3,
                      ["Avengers: Endgame"], 2019)
    assert filed_film("Marvel Collection (2008-2019)", None, 3, ["Avengers: Endgame"], 2019)


def test_an_unknown_name_is_not_let_through_by_its_year():
    assert not film("Some Other Film 2026 1080p")
    assert not film("Неизвестный фильм (2026) WEB-DL")
    assert not film("Avengers Collection 2008-2027", "Iron.Man.2008.mkv", 3)
    assert film("Мстители / Avengers: Doomsday (2026) WEB-DL")
    assert not film("复仇者联盟5 (2012) 1080p")


def test_a_title_carried_among_other_words():
    assert not film("Doomsday Avengers 2026 [Bolly4u.org] WEB-DL 1080p")
    assert not filed_film("Avengers Doomsday 2026", None, None, ["Doomsday Avengers"], 2026)
    assert filed_film("The Godfather I 1972 720p BluRay", None, None, ["The Godfather"], 1972)
    assert filed_film("Avengers Endgame OPEN MATTE V2 (2019) 1080p", None, None,
                      ["Avengers: Endgame"], 2019)
    assert not filed_film("The Godfather Part III 1990", None, None, ["The Godfather"], 1972)
    assert not film("Avengers Infinity War DDP 5.1")
    assert filed_film("Avengers.End.Game.Hindi.2019.1080p", None, None, ["Avengers: Endgame"], 2019)


def test_folder_and_file_are_judged_apart():
    path = "Doomsday Avengers 2026 1080p/Doomsday.Avengers.2026.1080p.mp4"
    assert not film(path, path)
    assert film("Avengers Doomsday 2026/movie.mkv", "Avengers Doomsday 2026/movie.mkv")


def test_brackets_are_judged_apart():
    name = "Vengadores Doomsday (Avengers Doomsday) (2026)[1080p] Latino.mkv"
    assert not filed_film(name, name, None, ["Doomsday Avengers"], 2026)
    assert film(name, name)


def test_a_direct_file_of_another_show():
    from app.parsing.matching import another_show
    names = ["Bridezillas"]
    assert another_show("Signal.S02E02.1080p.WEB-DL.Hindi.x264-HDHub4u.Ag.mkv", names)
    assert not another_show("Bridezillas.S01E02.720p.mkv", names)
    assert not another_show("S01E02.mkv", names)
    assert not another_show("Episode 2.mkv", names)


def test_hdhub_heading_of_another_show():
    from app.parsing.matching import another_heading
    head = "🎬 Bridezillas (2004) • S01E03 [1080p] 📄 {} 🌐 Hindi"
    names = ["Bridezillas"]
    assert another_heading(head.format("Signal (Season 2) WEB-DL [Hindi] ALL EPiSODES"), names)
    assert another_heading(head.format("Signal.S02E02.1080p.mkv"), names)
    for own in ("Bridezillas (Season 1) WEB-DL", "Bridezillas.S01E03.mkv", "S01E03.mkv", "Episode 3"):
        assert not another_heading(head.format(own), names), own
