"""Monthly source audit (first run by hand 2026-12-27; a systemd timer runs it
on the 1st of each month: infiniterra-audit.timer).

Every source searches several known titles the way the pipeline asks them
(including the local-language titles regional sources get); every result is
graded (valid hash, on-title, seeders, size) and direct-stream links must
actually play. Catches what the status board can't: a site redesign that
still returns "results" whose names or links are junk.

A full run leaves its summary for the Discord bot, which posts it in
#monthly-audit and has it deleted here (app/audit_store.py: nothing builds
up but last month's grades). Naming sources runs just those and only prints
the summary, for testing. Read-only otherwise. Usage:
    .venv/bin/python -I tools/source_audit.py [source ...]
"""
import asyncio
import datetime as dt
import json
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import httpx  # noqa: E402

from app import audit_store  # noqa: E402
from app import source_status as ss  # noqa: E402
from app.metadata.localized import SOURCE_LANGS, local_names  # noqa: E402
from app.parsing.matching import episode_matches, movie_matches, title_matches  # noqa: E402
from app.parsing.titles import parse_title  # noqa: E402
from app.playcheck import any_plays  # noqa: E402
from app.scrapers.runner import RUNNER  # noqa: E402
from app.settings import get_settings  # noqa: E402


M = lambda n, i, y: dict(name=n, kind="movie", imdb=i, s=None, e=None, year=y)  # noqa: E731
S = lambda n, i, s, e: dict(name=n, kind="series", imdb=i, s=s, e=e, year=None)  # noqa: E731
A = lambda n, i, alias=None, s=None, e=None: dict(  # noqa: E731
    name=n, kind="anime", imdb=i, s=s, e=e, year=None, alias=alias)

OPP, SHAW = M("Oppenheimer", "tt15398776", 2023), M("The Shawshank Redemption", "tt0111161", 1994)
DUNE2, INTOUCH = M("Dune: Part Two", "tt15239678", 2024), M("The Intouchables", "tt1675434", 2011)
BB, SEV = S("Breaking Bad", "tt0903747", 1, 1), S("Severance", "tt11280740", 2, 1)
OP, FRIEREN = A("One Piece", "tt0388629"), A("Frieren", "tt22248376", alias="Sousou no Frieren")
GEN = [OPP, SHAW, BB, SEV]
# titles the user checked on each site by hand (2026-12-28)
GHOST, DEADPOOL = M("Ghost Soldier", "tt38686316", 2026), M("Deadpool & Wolverine", "tt6263850", 2024)
CASES = {
    "eztv": [BB, SEV], "yts": [OPP, SHAW],
    **dict.fromkeys(["nyaa", "animetosho", "tokyotosho", "subsplease", "nekobt"], [OP, FRIEREN]),
    "seadex": [dict(OP, imdb="anilist:21", kind="anime-id"),
               dict(FRIEREN, imdb="anilist:154587", kind="anime-id")],
    "tsukihime": [dict(OP, s=1, e=1, kind="anime-ep"), dict(FRIEREN, s=1, e=1, kind="anime-ep")],
    "tamilmv": [OPP, M("Vikram", None, 2022)],
    "onelou": [OPP, DUNE2],
    "pepetorrent": [INTOUCH, OPP],
    "ilcorsaroviola": [OPP, BB],
    **dict.fromkeys(["pelispanda", "cinecalidad", "lamovie"], [OPP, DUNE2]),
    "mejortorrent": [OPP],
    **dict.fromkeys(["nnmclub", "megapeer", "bitru", "rutor", "sktorrent", "rutracker"],
                    [INTOUCH, OPP]),
    "aniliberty": [A("Naruto Shippuden", None, alias="Naruto: Shippuuden"), FRIEREN],
    "kimcartoon": [S("One Piece", None, 1, 1), S("Frieren", None, 1, 1)],
    "wcotv": [S("The Wingfeather Saga", None, 4, 7), S("Courage the Cowardly Dog", "tt0220880", 1, 1)],
    "anipm": [S("One Piece", None, 1, 1), S("Frieren", None, 1, 1)],
    "miruro": [S("One Piece", "tt0388629", 1, 1), S("Frieren: Beyond Journey's End", "tt22248376", 2, 1)],
    "kisskh": [S("Perfect Crown", "tt39333617", 1, 1), S("A Business Proposal", "tt14819828", 1, 1)],
    **dict.fromkeys(["anikoto", "reanime"], [S("One Piece", "tt0388629", 1, 1),
                                             S("Frieren", "tt22248376", 1, 1)]),
    "moviesdrives": [OPP, M("RRR", "tt8178634", 2022), BB],
    **dict.fromkeys(["hdhub4u", "4khdhub", "hdhub"], [GHOST, OPP]),
    "cinejoy": [OPP, BB],
    "vidrock": [DEADPOOL],
    "orion": [OPP],     # 100 links a day: one title
}
from app.scrapers.streamhub import STREAMHUB  # noqa: E402
DIRECT = {"kimcartoon", "wcotv", "anipm", "miruro", "hdhub", *RUNNER, *STREAMHUB}


def queries(c, by_id, local=()):
    if c["kind"].startswith("anime"):
        return [c["name"]] + ([c["alias"]] if c.get("alias") else [])

    def of(name):
        if c["kind"] == "movie":
            return [f"{name} {c['year']}", name] if c["year"] else [name]
        return [f"{name} S{c['s']:02d}E{c['e']:02d}", f"{name} S{c['s']:02d}", name]
    qs = of(c["name"])
    if by_id:
        return qs[:1]
    for n in local:
        qs += [q for q in of(n) if q not in qs]
    return qs


def relevant(c, raw, names):
    try:
        p = parse_title(raw)
    except Exception:
        return False
    if c["kind"] == "movie":
        return any(movie_matches(p, n, c["year"]) for n in names)
    if c["kind"] == "series":
        return any(episode_matches(p, n, c["s"], c["e"]) for n in names)
    return any(title_matches(raw, n) for n in names + ([c["alias"]] if c.get("alias") else []))


async def run_case(name, c):
    scraper = ss._scraper(name)
    by_id = getattr(scraper, "by_id", False)
    kind = "series" if c["kind"] in ("anime", "anime-ep") else (
        "anime" if c["kind"] == "anime-id" else c["kind"])
    sup = getattr(scraper, "supports", None)
    if sup and kind not in sup and not (kind == "anime" and "series" in sup):
        return dict(case=c["name"], skipped=f"source doesn't do {kind}")
    local = []
    if name in SOURCE_LANGS and str(c.get("imdb") or "").startswith("tt"):
        async with httpx.AsyncClient() as lc:
            local = (await local_names(lc, c["imdb"], kind, c["name"], [name])).get(name, [])
    seen = ss._Recorder()
    out, began, err = {}, time.monotonic(), ""
    patience = ss._PATIENCE.get(name, ss.PATIENCE) + 10
    play = None
    try:
        async with httpx.AsyncClient(transport=seen, follow_redirects=False,
                                     timeout=httpx.Timeout(patience, connect=10),
                                     headers={"User-Agent": get_settings().http_user_agent}) as client:
            for q in queries(c, by_id, local):
                try:
                    res = await asyncio.wait_for(
                        scraper.search(client, q, kind, c["imdb"], c["s"], c["e"]), patience)
                except asyncio.TimeoutError:
                    err = err or "timeout"
                    res = []
                for t in res or []:
                    out.setdefault(t.info_hash or f"nohash{len(out)}", t)
                if by_id:
                    break
                await asyncio.sleep(1.5)
        if name in DIRECT and out:
            ok, why = await any_plays(out.values())
            play = ("plays: " if ok else "doesn't play: ") + why
    except Exception as e:
        err = f"{type(e).__name__}: {e}"[:120]
    took = time.monotonic() - began
    ts = list(out.values())
    names = [c["name"], *local]
    rel = ts if name in DIRECT else [t for t in ts if relevant(c, t.title, names)]
    return dict(case=c["name"] + (f" S{c['s']:02d}E{c['e']:02d}" if c["s"] else ""),
                local_titles=local, n=len(ts), valid_hash=sum(1 for t in ts if t.info_hash),
                relevant=len(rel), seeders=sum(1 for t in ts if t.seeders is not None),
                seeded=sum(1 for t in ts if (t.seeders or 0) > 0),
                size=sum(1 for t in ts if t.size), took=round(took, 1),
                problem=err or seen.problem, play=play,
                sample=[t.title[:90] for t in ts[:3]],
                off=[t.title[:90] for t in ts if t not in rel][:4])


_ONE_AT_A_TIME = asyncio.Lock()     # Torrentio 429s when asked many at once


async def audit(name, sem):
    if name.startswith("torrentio"):
        async with _ONE_AT_A_TIME:
            return await _audit(name, sem)
    return await _audit(name, sem)


async def _audit(name, sem):
    async with sem:
        if name in ("dmm", "cometnet"):
            ok, detail = await ss.local(name)
            res = [dict(case="local check", ok=ok, detail=detail)]
            try:
                res.append(await run_case(name, OPP))
            except Exception as e:
                res.append(dict(case="Oppenheimer", error=str(e)[:100]))
            return name, res
        if ss.paused(name):
            return name, [dict(case="-", skipped="needs a key the server doesn't have")]
        res = []
        for c in CASES.get(name, GEN):
            try:
                res.append(await run_case(name, c))
            except Exception:
                res.append(dict(case=c["name"], error=traceback.format_exc(limit=1)[-200:]))
            await asyncio.sleep(2)
        return name, res


def grade(name, cases):
    """("ok" | "degraded" | "failing", reasons)."""
    run = [c for c in cases if "n" in c]
    if not run:
        skipped = [c.get("skipped") or c.get("error") for c in cases]
        local = [c for c in cases if c.get("case") == "local check"]
        if local and not local[0].get("ok"):
            return "failing", [local[0].get("detail")]
        return ("ok" if all(c.get("skipped") for c in cases) else "failing"), [s for s in skipped if s]
    why = []
    total = sum(c["n"] for c in run)
    if total == 0:
        probs = sorted({c["problem"] for c in run if c["problem"]})
        return "failing", ["found nothing" + (f" ({', '.join(probs)})" if probs else "")]
    if name in DIRECT:
        plays = [c["play"] for c in run if c.get("play")]
        if plays and not any(p.startswith("plays") for p in plays):
            return "failing", ["links don't play: " + plays[0]]
    else:
        rel = sum(c["relevant"] for c in run)
        if rel == 0:
            return "failing", ["every result is off-target"]
        if rel / total < 0.2:
            why.append(f"only {rel}/{total} results on-title")
        if sum(c["valid_hash"] for c in run) < total:
            why.append("some results lack a hash")
    empty = [c["case"] for c in run if c["n"] == 0]
    if empty:
        why.append("nothing for " + ", ".join(empty))
    slow = max(c["took"] for c in run)
    if slow > 25:
        why.append(f"slow ({slow:.0f} s)")
    return ("degraded" if why else "ok"), why


def summary(report, grades, previous):
    day = dt.date.today().isoformat()
    lines = [f"# Source audit {day}", ""]
    counts = {k: sum(1 for g, _ in grades.values() if g == k) for k in ("ok", "degraded", "failing")}
    lines.append(f"{len(grades)} sources: {counts['ok']} ok, {counts['degraded']} degraded, "
                 f"{counts['failing']} failing.")
    if previous:
        was = previous.get("grades", {})
        worse = [n for n, (g, _) in grades.items()
                 if was.get(n, ["ok"])[0] == "ok" and g != "ok"]
        better = [n for n, (g, _) in grades.items() if was.get(n, ["ok"])[0] != "ok" and g == "ok"]
        lines += ["", f"Since {previous.get('date', 'the last audit')}:",
                  f"- got worse: {', '.join(worse) or 'none'}",
                  f"- recovered: {', '.join(better) or 'none'}"]
    for level in ("failing", "degraded"):
        rows = [(n, why) for n, (g, why) in sorted(grades.items()) if g == level]
        if rows:
            lines += ["", f"## {level.title()}", ""]
            lines += [f"- **{n}**: {'; '.join(why)}" for n, why in rows]
    lines += ["", "## Ok", "", ", ".join(n for n, (g, _) in sorted(grades.items()) if g == "ok")]
    return "\n".join(lines) + "\n"


async def main():
    partial = sys.argv[1:]
    names = partial or [n for n in ss.SOURCES if ss.available(n)]
    sem = asyncio.Semaphore(6)
    report = dict(await asyncio.gather(*(audit(n, sem) for n in names)))
    grades = {n: grade(n, cs) for n, cs in report.items()}
    day = dt.date.today().isoformat()
    previous = None if partial else audit_store.last_grades()
    text = summary(report, grades, previous)
    if partial:
        # testing: the details too, nothing saved
        for n, cs in report.items():
            for c in cs:
                if "n" in c:
                    print(f"{n:16} {c['case'][:30]:30} n={c['n']:<4} on-title={c['relevant']:<4} "
                          f"{c['took']:5.1f}s {c['problem'] or ''} {c.get('play') or ''}")
    else:
        counts = {k: sum(1 for g, _ in grades.values() if g == k) for k in ("ok", "degraded", "failing")}
        audit_store.save(day, text, counts, {n: list(g) for n, g in grades.items()})
    print(text)


if __name__ == "__main__":
    asyncio.run(main())
