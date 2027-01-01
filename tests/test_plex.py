from app.scrapers.plex import is_free_page, pick

FREE = "<title>Watch Bridezillas - Season 1 • Episode 2 - X Full Episode Free Online - Plex</title> tv.plex.provider.vod"
SHOPS = "<title>Where to Watch Breaking Bad - Season 1 • Episode 2 - X Full Episode Online - Plex</title> Watch Free"


def test_only_a_page_that_is_free_on_plex():
    assert is_free_page(FREE, 1, 2)
    assert not is_free_page(FREE, 1, 3)
    assert not is_free_page(SHOPS, 1, 2)
    assert is_free_page("<title>Watch Night (1968) Full Movie Free on Plex</title>tv.plex.provider.vod", None, None)


def test_only_the_exact_title_and_year():
    found = [{"title": "Marriage Boot Camp: Bridezillas", "year": 2013, "slug": "marriage-boot-camp-bridezillas"},
             {"title": "Bridezillas", "year": 2004, "slug": "bridezillas"},
             {"title": "Bridezillas", "year": 2020, "slug": "bridezillas-2020"},
             {"title": "Bridezillas", "year": 2004, "slug": "../x"}]
    assert pick(found, ["Bridezillas"], 2004) == ["bridezillas"]


def test_links_to_the_player_of_this_title():
    from app.scrapers.plex import player_link
    url = "https://watch.plex.tv/show/x/season/1/episode/2"
    watch = ("/watch/show/x/season/1/episode/2?uri=provider%3A%2F%2Ftv.plex.provider.vod"
             "%2Flibrary%2Fmetadata%2F5d9c11c302391c001f5ef528")
    assert player_link(f'<a href="{watch}">Watch Free</a>', url) == "https://watch.plex.tv" + watch
    assert player_link("nothing", url) == url
