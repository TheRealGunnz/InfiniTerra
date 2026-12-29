"""TRaSH-Guides quality profiles -> InfiniTerra quality presets.

    python tools/trash_presets.py <TRaSH-Guides checkout or its docs/json>

Writes app/data/quality_presets.json. TRaSH-Guides data is MIT licensed; its
licence is app/data/TRASH-GUIDES-LICENSE (https://github.com/TRaSH-Guides/Guides).

A Radarr/Sonarr quality profile is an allowed-quality ladder plus "custom
formats": named conditions on the release name, each with a score; a release
scores the sum of the formats it matches and is refused below the profile's
minimum. InfiniTerra already has every piece of that, AIOStreams style:

- the ladder becomes the Resolution and Quality lists (Required and Preferred,
  best first);
- each custom format becomes one ranked regex pattern with the format's score,
  so InfiniTerra's "regexScore" is the *arr custom-format score;
- the minimum score becomes an Excluded stream expression on regexScore.

A format's conditions are folded into one pattern the way *arr evaluates
them: conditions of one kind form a group, a group passes when all its
required conditions hold (or, with none required, when any condition
matches), negation per condition, and the format matches when every group
passes. Release-title conditions are TRaSH's own regexes; release-group,
source, resolution and Radarr quality-modifier conditions are written as
regexes on the release name. Formats on language, indexer flags, size or
release type can't be read from a name, so they're left out (listed per
preset under "skipped")."""

import json
import re
import sys
from pathlib import Path

import regex

OUT = Path(__file__).resolve().parent.parent / "app" / "data" / "quality_presets.json"

# (id, label, radarr profile file, sonarr profile file, audience, note)
PRESETS = [
    ("web-1080p", "WEB 1080p", "web-1080p", "web-1080p", "all",
     "1080p WEB-DL and WEBRip only: small files that start fast."),
    ("web-2160p", "WEB 2160p", "web-2160p", "web-2160p", "all",
     "4K WEB-DL and WEBRip, with HDR and Dolby Vision ranked up."),
    ("hd-bluray-web", "HD Bluray + WEB", "hd-bluray-web", "web-1080p", "all",
     "720p and 1080p, Bluray encodes and WEB. Series use TRaSH's WEB 1080p."),
    ("uhd-bluray-web", "UHD Bluray + WEB", "uhd-bluray-web", "web-2160p", "all",
     "4K Bluray encodes and WEB. Series use TRaSH's WEB 2160p."),
    ("remux-web-1080p", "Remux + WEB 1080p", "remux-web-1080p", "remux-web-1080p", "all",
     "1080p Bluray remuxes (untouched disc quality, large) and WEB."),
    ("remux-web-2160p", "Remux + WEB 2160p", "remux-web-2160p", "remux-web-2160p", "all",
     "4K Bluray remuxes (untouched disc quality, very large) and WEB."),
    ("anime-remux-1080p", "Anime: Remux + WEB 1080p", "anime-remux-1080p", "anime-remux-1080p",
     "anime", "TRaSH's anime profile: fansub and BD groups by tier, up to 1080p."),
]

# TRaSH quality names -> (resolution, InfiniTerra quality)
def _quality(name: str) -> tuple[str, str] | None:
    n = name.lower()
    res = next((r for r in ("2160p", "1080p", "720p", "576p", "480p") if r in n), None)
    if n in ("raw-hd", "br-disk", "unknown") or "dvd-r" in n:
        return None
    if n == "dvd":
        return "480p", "DVDRip"
    if n == "sdtv":
        return "480p", "HDTV"
    kind = ("BluRay REMUX" if "remux" in n else "BluRay" if n.startswith("bluray")
            else "WEB-DL" if n.startswith("webdl") else "WEBRip" if n.startswith("webrip")
            else "HDTV" if n.startswith("hdtv") else None)
    return (res, kind) if res and kind else None


_ORDER_RES = ["2160p", "1080p", "720p", "576p", "480p"]
_ORDER_Q = ["BluRay REMUX", "BluRay", "WEB-DL", "WEBRip", "HDTV", "DVDRip"]


# --------------------------------------------------- conditions as regexes
_RES = {2160: r"\b(?:2160p|4k|uhd)\b", 1080: r"\b1080[pi]\b", 720: r"\b720p\b",
        576: r"\b576[pi]\b", 480: r"\b480[pi]\b", 360: r"\b360p\b"}
_BLURAY = r"\b(?:blu-?ray|bd(?:rip|remux)?|br-?rip|bdmv|uhd[ .-]?bd)\b"
_WEBDL = r"\bweb(?:[ .-]?(?:dl|hd))?\b(?![ .-]?rip)"
_WEBRIP = r"\bweb[ .-]?rip\b"
_TV = r"\b(?:hdtv|pdtv|sdtv|tvrip|dsr)\b"
_DVD = r"\b(?:dvd(?:rip|r|5|9)?|dvd[ .-]?remux)\b"
_SOURCE = {
    "radarr": {1: r"\b(?:cam|camrip|hdcam)\b", 2: r"\b(?:ts|telesync|hdts)\b",
               3: r"\b(?:tc|telecine)\b", 4: r"\bworkprint\b", 5: _DVD, 6: _TV,
               7: _WEBDL, 8: _WEBRIP, 9: _BLURAY},
    "sonarr": {1: _TV, 2: r"\braw[ .-]?hd\b", 3: _WEBDL, 4: _WEBRIP, 5: _DVD,
               6: _BLURAY, 7: r"\bremux\b"},
}
_MODIFIER = {1: r"\bR[5-6]\b", 2: r"\b(?:scr|screener|dvdscr)\b", 3: r"\braw[ .-]?hd\b",
             4: r"\b(?:bdmv|bd(?:25|50|66|100)|complete[ .-]?(?:uhd[ .-]?)?blu-?ray)\b",
             5: r"\bremux\b"}
# a name that says no source (fansubs) or no resolution passes a condition on
# it: *arr would read the source from elsewhere, so only a contrary word refuses
_ANY = {"SourceSpecification": "|".join(dict.fromkeys(
            [*_SOURCE["radarr"].values(), *_SOURCE["sonarr"].values()])),
        "ResolutionSpecification": "|".join(_RES.values())}
_UNREADABLE = {"LanguageSpecification", "IndexerFlagSpecification", "SizeSpecification",
               "ReleaseTypeSpecification", "YearSpecification"}


def _group_rx(value: str) -> str:
    """A release-group condition, as a regex on the whole release name: the
    group after the last dash (scene style) or in brackets first (fansubs)."""
    m = re.fullmatch(r"\^\((.*)\)\$", value)
    inner = m.group(1) if m else value.strip("^$")
    return (rf"(?:-(?:{inner})(?:\.[a-z0-9]{{2,4}})?(?:\s*\[[^\]]*\])*\s*$"
            rf"|^\[(?:{inner})\])")


def _condition(app: str, spec: dict) -> str | None:
    kind, v = spec["implementation"], spec.get("fields", {}).get("value")
    if kind == "ReleaseTitleSpecification":
        return v
    if kind == "ReleaseGroupSpecification":
        return _group_rx(v)
    if kind == "ResolutionSpecification":
        return _RES.get(int(v))
    if kind == "SourceSpecification":
        return _SOURCE[app].get(int(v))
    if kind == "QualityModifierSpecification":
        return _MODIFIER.get(int(v))
    return None


def format_pattern(app: str, cf: dict) -> tuple[str | None, str]:
    """One custom format as a /pattern/i, or None and the reason."""
    groups: dict[str, list] = {}
    for spec in cf.get("specifications", []):
        if spec["implementation"] in _UNREADABLE:
            return None, spec["implementation"].replace("Specification", "").lower()
        rx = _condition(app, spec)
        if rx is None:
            return None, f"{spec['implementation']} {spec.get('fields', {}).get('value')}"
        try:
            regex.compile(rx, regex.I)
        except regex.error as e:
            return None, f"regex: {e}"
        groups.setdefault(spec["implementation"], []).append((rx, spec["negate"], spec["required"]))
    if not groups:
        return None, "no conditions"
    parts = []
    for kind, conds in groups.items():
        def look(rx, neg, kind=kind):
            if neg:
                return f"(?!.*(?:{rx}))"
            if kind in _ANY:
                return f"(?:(?=.*(?:{rx}))|(?!.*(?:{_ANY[kind]})))"
            return f"(?=.*(?:{rx}))"
        req = [look(rx, neg) for rx, neg, r in conds if r]
        if req:
            parts += req
        else:
            alts = [look(rx, neg) for rx, neg, _ in conds]
            parts.append(alts[0] if len(alts) == 1 else "(?:" + "|".join(alts) + ")")
    return "/^" + "".join(parts) + "/i", ""


# ------------------------------------------------------------- profiles
def _load(d: Path, app: str):
    cfs = {}
    for f in (d / app / "cf").glob("*.json"):
        c = json.loads(f.read_text())
        cfs[c["trash_id"]] = c
    groups = [json.loads(f.read_text()) for f in sorted((d / app / "cf-groups").glob("*.json"))]
    return cfs, groups


def profile(d: Path, app: str, name: str, cache: dict):
    if app not in cache:
        cache[app] = _load(d, app)
    cfs, groups = cache[app]
    p = json.loads((d / app / "quality-profiles" / f"{name}.json").read_text())
    score_set = p.get("trash_score_set") or "default"
    chosen = dict(p.get("formatItems") or {})              # name -> trash_id
    for g in groups:
        if p["trash_id"] not in (g.get("quality_profiles", {}).get("include") or {}).values():
            continue
        if str(g.get("default")).lower() != "true":
            continue
        for c in g["custom_formats"]:
            if c.get("required") or c.get("default"):
                chosen.setdefault(c["name"], c["trash_id"])
    formats, skipped = [], []
    for fname, tid in chosen.items():
        cf = cfs.get(tid)
        if not cf:
            continue
        sc = cf.get("trash_scores", {})
        score = sc.get(score_set, sc.get("default", 0))
        if not score:
            continue
        pat, why = format_pattern(app, cf)
        if pat is None:
            skipped.append({"name": cf["name"], "score": score, "why": why})
            continue
        formats.append({"name": cf["name"], "score": score, "pattern": pat})
    ladder = []
    for item in p["items"]:
        if not item.get("allowed"):
            continue
        for q in item.get("items") or [item["name"]]:
            got = _quality(q)
            if got and got not in ladder:
                ladder.append(got)
    return {"profile": p["name"], "trash_id": p["trash_id"],
            "minScore": p.get("minFormatScore", 0), "ladder": ladder,
            "formats": formats, "skipped": skipped,
            "description": re.sub(r"<br>\s*", " ", p.get("trash_description", "")).strip()}


def build(d: Path) -> dict:
    cache: dict = {}
    out = []
    for pid, label, radarr, sonarr, audience, note in PRESETS:
        movies = profile(d, "radarr", radarr, cache)
        series = profile(d, "sonarr", sonarr, cache)
        ladder = movies["ladder"] + [q for q in series["ladder"] if q not in movies["ladder"]]
        # best first; TRaSH puts WEBRip and WEB-DL in one equal group, where
        # the scores decide, and WEB-DL is the better of the two
        res = sorted(dict.fromkeys(r for r, _ in ladder), key=_ORDER_RES.index)
        qual = sorted(dict.fromkeys(q for _, q in ladder), key=_ORDER_Q.index)
        if {(r, q) for r in res for q in qual} != set(ladder):
            print(f"  {pid}: the ladder isn't a plain grid; lists allow a little more", file=sys.stderr)
        # one pattern per format name; Radarr's version where both apps have one
        formats, seen = [], set()
        for f in movies["formats"] + series["formats"]:
            if f["name"] not in seen:
                seen.add(f["name"])
                formats.append(f)
        skipped = {s["name"]: s for s in movies["skipped"] + series["skipped"]
                   if s["name"] not in seen}
        out.append({"id": pid, "label": label, "audience": audience, "note": note,
                    "from": {"radarr": movies["profile"], "sonarr": series["profile"]},
                    "resolutions": res, "qualities": qual,
                    "minScore": min(movies["minScore"], series["minScore"]),
                    "formats": sorted(formats, key=lambda f: -f["score"]),
                    "skipped": sorted(skipped.values(), key=lambda s: -abs(s["score"]))})
        print(f"  {pid}: {len(formats)} formats, {len(skipped)} skipped, "
              f"{res} x {qual}", file=sys.stderr)
    return {"source": "TRaSH-Guides (https://github.com/TRaSH-Guides/Guides), MIT License",
            "presets": out}


def main():
    root = Path(sys.argv[1])
    d = root if (root / "radarr").is_dir() else root / "docs" / "json"
    data = build(d)
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB)", file=sys.stderr)


if __name__ == "__main__":
    main()
