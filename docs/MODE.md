# The Mode tab

Everything here works as it does in AIOStreams, with the same setting names and
defaults, so a configuration can be explained with either project's docs.

## What InfiniTerra returns

- **Also return P2P results** — with a debrid service, P2P results are off
  unless ticked. Without one, every result is P2P.
- **Kinds of results** — a quick set for Filters → Stream type → Excluded. The
  tab shows what is hidden now.

## Auto-play (`autoPlay`)

Stremio plays the next episode from the result in the same *binge group* as the
one being watched. On by default.

| Match by | Group |
|---|---|
| The same kind of file (`matchingFile`, default) | `infiniterra\|` + the chosen details, e.g. `infiniterra\|1080p\|WEB-DL\|NTb` |
| The same place in the list (`matchingIndex`) | `infiniterra\|<position>` |
| Whatever comes first (`firstFile`) | `infiniterra` |

Details to match: resolution, quality and release group by default; also
encode, audio tags, visual tags, languages, service, cached or not, type,
source, size group (AIOStreams' buckets) and the exact torrent.

## "Are you still there?" (`areYouStillThere`)

Off by default. After *N* episodes of one series in a row (3 by default), the
next one comes back without a binge group, so Stremio waits for a click. The
count starts over after a break longer than the cooldown (60 minutes), and after
each check. It is counted per configuration and series, in memory.

## Next episode

- **Look up the next episode in advance** (`prepareNextEpisode`) — opening an
  episode also searches for the next one; the answer is kept for three hours.
- **Add it to my debrid service while I watch** (`forceCacheNextEpisode`) —
  pressing play on a debrid result looks up the next episode (ignoring "exclude
  uncached") and adds the result picked by `precacheSelector` to the service.
  The default, `count(cached(streams)) == 0 ? uncached(streams) : []`, adds an
  uncached one only when nothing is cached. `precacheSingleStream` (on) adds
  one, otherwise up to three. Once per episode an hour.

## Get results ready (`preloadStreams`)

Off by default. When the list is shown, the results picked by the selector
(default `slice(streams, 0, 2)`) have their debrid links fetched in the
background, as pressing play would, so playback starts at once; an uncached
one starts downloading on the service. Only one by default (`singleStream`),
otherwise up to five. Only debrid results can be readied. The formatter's
`stream.preloading` is true for them. No video passes through the server.

## Extra rows

- **Download link** (`externalDownloads`) — a row under each result with a
  link, which opens it in the browser. Not for P2P results or links needing
  headers.
- **Errors** (`hideErrors` off) — a `[❌]` row when a debrid service turns down
  the key or can't be reached (the answer is kept for an hour, ten minutes when
  bad) or a usenet service is set up wrong.
- **Statistics** (`statistics`) — off by default; before or after the results.
  🧩 Sources (found, shown, time, ✅/❌/⏱️), 🔍 Removal Reasons, ⏱️ Timing.
  `showFilterStatsOnNoStreams` (on) shows why when nothing is left, even with
  statistics off; when nothing was found at all, a "No results" row says so.

## Use it inside AIOStreams

**Return plain torrents for AIOStreams** (`emitRawStreams`) returns every result
as a torrent, for AIOStreams to resolve with Service Wrap; debrid services here
aren't used and the debrid-only options grey out. The AIOStreams preset button
saves a config that does just that (it needs the access key, like any new
config) and gives its manifest URL.
