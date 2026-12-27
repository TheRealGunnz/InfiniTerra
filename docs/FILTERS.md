# Filters, sorting and duplicates

Everything here is set on the **Filters** and **Results** tabs of `/configure`.
The settings use AIOStreams' names and values, so an exported AIOStreams
configuration can be pasted under *Filters → Copy or paste settings*.

## What happens to a result, in order

1. The title, year and episode are checked as they always were.
2. *Included* expressions and tags mark what the next step must leave alone.
3. The filters remove results.
4. Duplicates are collapsed.
5. Keywords, regex and expressions give points and marks.
6. The list is sorted.
7. *Excluded* and *Required* expressions run on the sorted list.
8. Result limits cut it.

The log line `infiniterra.filters` says for each request how many results were
removed, and by what.

## The four lists

| List | Effect |
|---|---|
| Excluded | removes a result with any of the values |
| Required | keeps only results with at least one of them |
| Included | protects a result from the other filters |
| Preferred | removes nothing; gives the order for sorting |

`Unknown` stands for results that don't say.

## Sections

| Section | Notes |
|---|---|
| Cache | Hide cached or uncached results, wholly or by service, source or stream type. Services that can't tell (Real-Debrid, AllDebrid, Debrid-Link, …) count as "not known" and are never hidden as uncached. |
| Resolution, Quality, Encode, Stream type, Visual tag, Audio tag, Audio channel, Language, Subtitle, Network, Edition, Indexer, Service, Release group, Keyword | The four lists. *Original* language follows the title. |
| Seeders, Age | Keep, remove or always keep a range. |
| Matching | Stricter title, year, episode and episode-title rules, each for chosen kinds and sources. |
| Regex, Stream expression | Own entries, ranked entries with points, and synced lists. Entries of a synced list can be switched off or given other points. |
| Size, Bitrate | By movies, series and anime, for every resolution or one. 1 GB = 1,000,000,000 bytes. |
| Result limits | *Must fit every limit* counts each limit by itself; *counts against all limits together* counts each combination. |
| Duplicates | Same file name, same torrent, or alike in chosen details. |
| Miscellaneous | Season packs, SeaDex, media info (RemuxDB), digital release dates, TMDB key. |

## What it looks up

Only what the settings need: AniList, SeaDex and Sonarr's public database for
titles; TMDB with a key; Wikidata if `INFINITERRA_LOOKUP_CONTACT` is set;
RemuxDB if media info is on; the user's debrid library if a setting uses it.
All together may take 5 seconds at most; what isn't back by then is left out,
and a rule that lacks its facts lets the result pass.

## Safety

Patterns and expressions come from strangers, so each has a time limit per
request. Synced lists are fetched from public addresses only, once an hour;
an old copy is used for a day when the site is down.

## Differences from AIOStreams

- A result about which nothing is known isn't a duplicate of another such one.
- Result limits don't count results that another limit already removed.
- "Failover" of AIOStreams doesn't exist here, so its options aren't offered.
- The last sort key *releaseScore*, the limit per service and resolution, and
  the Network, Edition, Indexer and Service lists are InfiniTerra's own.

## Older configurations

Those saved before these filters are translated each time they are used and
become the new kind when saved (`app/filtering/config.py`, `migrate`).

`tests/data/aiostreams_filter_cases.json.gz` holds random cases with the
answers of AIOStreams' own code; `tests/test_filtering.py` compares them.

## Gunnz Preferred Build

Filters → **Gunnz Preferred Build** sets Filters, Results and Mode in one click
for smart TVs and binge-watching. It is built to the strictest TV playback
rules found (LG webOS 26), so its results play on almost any smart TV. It keeps your
language lists and TMDB key, and doesn't touch Sources, Services or the
Formatter. The settings are in `app/filtering/builds.py` with the reasons;
`GET /api/filters/builds/gunnz` serves them, with the source order worked out
from the latest source checks.

- TV preset `webos26_all`: FLAC and VC-1 locked out (LG's webOS 26 AV format
  page). TrueHD and DTS are allowed and ranked after DD+/DD/AAC; if a result
  plays silent or won't start, pick plain `webos26` (which blocks them, per
  RTINGS' 2026 B6/C6/G6 reviews) under TV preset.
- Bitrate minimums per resolution (4K 6 Mbps, 1440p 4, 1080p 1.5, 720p 0.8)
  to drop fakes; no maximum. No CAM/TS/SCR, 3D or AI upscales; BluRay REMUX is preferred
  right after WEB-DL.
- Sorted by resolution (2160p, 1080p, 720p, 576p, 480p … Unknown, 1440p last),
  cached, stream type (debrid, usenet, P2P, direct links last), language,
  quality, encode, visual tag, audio tag, release quality, seeders, source.
- 3 per resolution, 9 in all: a resolution with fewer hands its places down.
- Uncached debrid and P2P under 5 seeders hidden; one result per file.
- Exact title, year and season/episode matching; unreleased films hidden;
  samples, trailers, bonus discs and soundtracks removed.
- Mode: auto-play the same release, next episode looked up and added to the
  debrid service, the top result readied; no statistics, reasons, errors or
  download rows.

Speed work that came with it, for every configuration:
- every source's first query goes first, fastest sources first by the latest
  checks; sources that look up by ID are asked once, not once per query;
- with "exclude uncached" on, the search keeps going for 4× as many results
  for up to 2 seconds, then stops once there are enough to fill the list;
- a season pack's file names are read once, not on every search (this took
  seconds on cartoon packs with hundreds of files);
- direct-link sites are the last fallback: when the list has a size limit they
  start in the background, and are used when the list comes up short.

## TV presets

Filters → TV preset picks the TV the add-on is used on. The list lives in
`app/filtering/tv.py`, with the sources for each entry.

- What the TV can't play goes into the Excluded lists for Encode, Visual tag and Audio tag
  and is locked there (🔒). It can't be added to Required, Included or Preferred.
- The lock holds on the server too: `tvPreset` is saved with the filters, every load adds the
  values back to Excluded, and those results are removed before any Included list or include
  expression is checked.
- Picking another TV, or none, gives back what only the old one had locked out.
- Results whose names don't say what they contain are kept, as the filters can't know.

A format is locked out when the maker says the TV can't play it, or doesn't list it at all for
video files (TrueHD on LG, Samsung, Sony and the TCL and lower Hisense models, for example).
Android and Google TV entries assume Stremio's own player, which uses the TV's decoders.

## Results tab

- **What each request uses** shows, for movies, series and anime, which sort list applies and
  whether cached and uncached results are sorted apart. It warns when cached/uncached lists are
  set but can't be used.
- Each key says what its direction does ("larger first", "newer first", ...). Descending is
  AIOStreams' direction: for Age it means older first.
- **Source order** (`sourceOrder`, saved with the filters) is the order the "Source" key sorts
  by and that duplicate ties use. Unset, it is the order sources appear on the Sources tab.
- Saved settings take effect on the next request: the 15-minute results cache is keyed by the
  settings too.
- **How your results will look** is a floating guide on the Results tab (open beside the page
  on wide screens, a button on smaller ones). It says in plain words what each sort key does and
  shows eight made-up movie, episode or anime results in the order the current settings give,
  each with the key that put it above the next. Results the filters would hide are listed apart.
  It updates as settings change: `POST /api/filters/sort-example` runs the real scoring and
  sorting (`app/filtering/example.py`) on the sample results.
