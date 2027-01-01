from app.scrapers.sitereaders import is_embed, pick_base, season_of


def test_anitube_season_and_exact_title():
    assert season_of("Поза межами часу 2 сезон") == ("Поза межами часу", 2)
    assert season_of("Чорна конюшина (сезон 2)") == ("Чорна конюшина", 2)
    found = ["Чорна конюшина", "Чорна конюшина: Меч короля магів"]
    assert pick_base(found, []) == "чорнаконюшина"
    assert pick_base(["Заклинання Фрірен", "Фрірен, що проводжає"], []) is None


def test_only_known_video_hosts_are_opened():
    assert is_embed("https://ashdi.vip/vod/1") and not is_embed("https://example.com/ok.ru/1")
