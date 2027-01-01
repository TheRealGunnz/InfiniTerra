from app.scrapers.streamhub import STREAMHUB, release_name
from app.source_status import SOURCES


def test_every_site_is_a_source_with_its_own_tag():
    assert len(STREAMHUB) == 35 and set(STREAMHUB) <= set(SOURCES)
    assert len({badge for _, badge, _ in STREAMHUB.values()}) == len(STREAMHUB)


def test_name_is_made_from_the_title_asked_for():
    s = {"description": "Серія 1 · Пуститися берега 1-7 сезон · 1920x1080"}
    assert release_name("Breaking Bad", 1, 1, s, "UAKino") == "Breaking Bad S01E01 1080p UAKino"
