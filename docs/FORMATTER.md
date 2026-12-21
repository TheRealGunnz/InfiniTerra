# Formatter

The Formatter tab decides how each result's **name** (the short column on the
left in Stremio) and **description** look. Leave both templates empty for
InfiniTerra's built-in look.

## Same language as AIOStreams

`app/formatting.py` is a port of AIOStreams' formatter engine
(`packages/core/src/formatters`: parser, compiler, modifiers, fields, sentinels,
comparators and the size, bitrate, duration and date helpers). Any AIOStreams
template renders the same here. The guides:

- Formatter: https://aiostreams.org/reference/custom-formatter
- Stream expressions (SEL), used on the Filters tab and shown by the formatter
  through `stream.seMatched`, `stream.rseMatched`, `stream.seScore` and
  `stream.nSeScore`: https://aiostreams.org/reference/stream-expressions

`tests/test_formatting.py` renders 1,296 cases that AIOStreams' own engine
rendered, kept in `tests/data/aiostreams_formatter_cases.json.gz`: every preset
on 26 results, the snippets, targeted modifier cases and 537 random templates.
The output has to match character for character.

Two deliberate differences: a negative number given to `::star` or `::pstar`
makes AIOStreams throw (the whole result fails to render), where InfiniTerra
draws no stars; and a template may be up to 15,000 characters
(AIOStreams' default `MAX_FORMATTER_TEMPLATE_LENGTH`).

## Presets and snippets

`app/data/formatter.json` holds AIOStreams' presets (`BUILTIN_FORMATTER_DEFINITIONS`
with the names and descriptions from `FORMATTER_DETAILS`), its 21 snippets
(`SNIPPETS`) and its service names (`SERVICE_DETAILS`), exported from the
AIOStreams build. Minimalistic is InfiniTerra's default.

## The values

`build_value()` fills every field AIOStreams has, from the filtering `Stream`
and `Request`, the same way `convertStreamToParseValue` does: languages and
tags sorted by the person's preferred/required/included lists, `Original`
read as the title's own language, `nSeScore`/`nRegexScore` against the best
score among the results, and so on.

InfiniTerra has no data for these, so they are always empty or false:
`stream.proxied`, `freeleech`, `failovers`, `preloading`, `regraded`,
`uncensored`, `unrated`, `hasChapters`, `site`, `dvLevel`, `folderSeasons`,
`folderEpisodes`, `metadata.episodeRuntime`, `anilistId`, `malId` and
`addon.manifestUrl`. `addon.name` is always "InfiniTerra"; the site a result
came from is `stream.indexer` (and `addon.presetId`). Direct-link sources with
no resolution show `DS`.

## The page

- The preset menu is filled from `GET /api/format/presets`, shows each preset's
  description and switches to Custom as soon as a template is edited.
- The preview (`POST /api/format-preview`, public, 240 a minute per address)
  renders the templates on made-up Movie, Episode or Anime results, matched
  against the page's Filters settings and services, and draws them like
  Stremio's list. It updates as you type.
- "Build your own" inserts snippets and any field at the cursor, and explains
  modifiers, checks, groups, tools, tracks and SEL with links to both guides.
