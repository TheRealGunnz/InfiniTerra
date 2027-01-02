from .addon import DirectAddonScraper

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


def runner_scraper(name: str, base: str) -> DirectAddonScraper:
    return DirectAddonScraper(name, f"{base.rstrip('/')}/{name}", reads_kitsu=False, local=True)
