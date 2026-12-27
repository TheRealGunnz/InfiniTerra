"""Direct-stream sources run by the local provider runner
(~/infiniterra-providers, a separate locked-down container): each one is a
community Nuvio provider served as a tiny Stremio addon at
{providers_url}/<id>, so it is read like any other direct-stream addon."""

from .addon import DirectAddonScraper

# id -> (name on the Sources tab, short tag for results)
RUNNER = {
    "4khdhub": ("4KHDHub", "4KH"),
    "moviesdrives": ("MoviesDrives", "MDR"),
    "hdhub4u": ("HDHub4u", "H4U"),
    "cinejoy": ("Cinejoy", "CJY"),
    "vidrock": ("VidRock", "VRK"),
    "kisskh": ("KissKH (Asian dramas)", "KKH"),
    "anikoto": ("Anikoto (anime)", "AKT"),
    "reanime": ("Reanime (anime)", "RAN"),
}
# also in the runner, left out until they work again (2026-12-26): moviebox
# (app API refuses us; the website only gives an ad clip), vidlink (returns
# MovieBox's source labels, not links), vidcore (decryption service fails), flystream
# (needs its companion server), sololatino (video hosts down or set a
# proof-of-work challenge). LaMovie is a native torrent source now (spanish.py).


def runner_scraper(name: str, base: str) -> DirectAddonScraper:
    return DirectAddonScraper(name, f"{base.rstrip('/')}/{name}", reads_kitsu=False, local=True)
