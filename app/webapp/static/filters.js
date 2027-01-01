"use strict";
// The Filters and Results tabs. Everything on them edits one object, the
// `filtering` part of a configuration; its key names are AIOStreams'.
const Filters = (() => {
  let F = null, O = null;
  const MASKED = "__it_keep__";
  const LIST_HELP = {excluded: "Excluded", required: "Required", included: "Included", preferred: "Preferred"};
  const LISTS = Object.keys(LIST_HELP);
  const TYPES = [["movie", "Movies"], ["series", "Series"], ["anime", "Anime"]];
  const STREAM_LABELS = {p2p: "P2P", live: "Live", "stremio-usenet": "Raw NZB (Stremio plays it)", archive: "Archive",
    usenet: "Usenet", debrid: "Debrid", http: "Direct link", external: "External", youtube: "YouTube",
    error: "Error", statistic: "Statistic", info: "Info"};
  const SERVICE_LABELS = {realdebrid: "Real-Debrid", debridlink: "Debrid-Link", premiumize: "Premiumize",
    alldebrid: "AllDebrid", torbox: "TorBox", easydebrid: "EasyDebrid", debrider: "Debrider", putio: "put.io",
    pikpak: "PikPak", offcloud: "Offcloud", seedr: "Seedr", deepbrid: "Deepbrid", torrin: "Torrin",
    stremthru: "StremThru", easynews: "Easynews", nzbdav: "NzbDAV", altmount: "AltMount",
    nntp: "My usenet provider (NNTP)", stremthru_newz: "StremThru Newz"};
  const CATS = [["Resolutions", "Resolution"], ["Qualities", "Quality"], ["Encodes", "Encode"],
    ["StreamTypes", "Stream type"], ["VisualTags", "Visual tag"], ["AudioTags", "Audio tag"],
    ["AudioChannels", "Audio channel"], ["Languages", "Language"], ["Subtitles", "Subtitle"]];
  const CATS2 = [["Networks", "Network"], ["Editions", "Edition"], ["Indexers", "Indexer"], ["Services", "Service"]];
  // key: [name, what it looks at, "best first" when descending, when ascending]
  const PREF = (what) => [`in your Preferred ${what}, in their order`, `not in your Preferred ${what} first`];
  const SORT_INFO = {
    cached: ["Cached", "ready to play now", "cached first", "uncached first"],
    library: ["Library", "already in your debrid account", "in your account first", "not in your account first"],
    resolution: ["Resolution", "Filters → Resolution", ...PREF("resolutions")],
    quality: ["Quality", "Filters → Quality", ...PREF("qualities")],
    encode: ["Encode", "Filters → Encode", ...PREF("encodes")],
    visualTag: ["Visual tag", "Filters → Visual tag", ...PREF("visual tags")],
    audioTag: ["Audio tag", "Filters → Audio tag", ...PREF("audio tags")],
    audioChannel: ["Audio channel", "Filters → Audio channel", ...PREF("channels")],
    language: ["Language", "Filters → Language", ...PREF("languages")],
    subtitle: ["Subtitle", "Filters → Subtitle", ...PREF("subtitles")],
    streamType: ["Stream type", "Filters → Stream type", ...PREF("stream types")],
    releaseGroup: ["Release group", "Filters → Release group", ...PREF("groups")],
    indexer: ["Indexer", "Filters → Indexer", ...PREF("indexers")],
    network: ["Network", "Filters → Network", ...PREF("networks")],
    edition: ["Edition", "Filters → Edition", ...PREF("editions")],
    service: ["Service", "the order of your services on the Sources tab", "in your service order, no service last", "no service first"],
    addon: ["Source", "the source order below", "in the source order", "in the source order, turned around"],
    size: ["Size", "file size", "larger first", "smaller first"],
    bitrate: ["Bitrate", "estimated from size and runtime", "higher first", "lower first"],
    seeders: ["Seeders", "peers sharing the torrent", "more first", "fewer first"],
    age: ["Age", "how long ago it was posted", "older first", "newer first"],
    private: ["Private", "from a private tracker", "private first", "public first"],
    seadex: ["SeaDex", "anime releases picked on seadex.moe", "best, then alternatives first", "not on SeaDex first"],
    releaseScore: ["Release rating", "InfiniTerra's built-in rating of the release group", "better rated first", "worse rated first"],
    keyword: ["Keyword", "Filters → Keyword, Preferred", "matching first", "not matching first"],
    regexPatterns: ["Regex", "Filters → Regex, Preferred", "matching first, in their order", "not matching first"],
    regexScore: ["Regex points", "Filters → Regex, Ranked", "more points first", "fewer points first"],
    streamExpressionMatched: ["Expression", "Filters → Stream expression, Preferred", "matching first, in their order", "not matching first"],
    streamExpressionScore: ["Expression points", "Filters → Stream expression, Ranked", "more points first", "fewer points first"]};
  const sortName = k => SORT_INFO[k]?.[0] || k;
  const sortSays = (k, dir) => (SORT_INFO[k] || [])[dir === "asc" ? 3 : 2] || dir;

  // ---------------------------------------------------------------- helpers
  function h(tag, props, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
      else if (k in e && k !== "list") e[k] = v;
      else e.setAttribute(k, v);
    }
    e.append(...kids.flat().filter(x => x != null));
    return e;
  }
  const at = path => path.split(".").reduce((o, k) => o == null ? o : o[k], F);
  function put(path, v) {
    const keys = path.split("."), last = keys.pop();
    const o = keys.reduce((x, k) => x[k] && typeof x[k] === "object" ? x[k] : (x[k] = {}), F);
    if (v === null || v === undefined) delete o[last]; else o[last] = v;
    touched();
  }
  const hint = (...t) => h("p", {className: "hint"}, ...t);
  const row = (...kids) => h("div", {className: "row"}, ...kids);
  const name = (text, cls) => h("div", {className: "fl-name " + (cls || "")}, text);

  function sources() {
    const names = t => (document.getElementById(t)?.value || "").split("\n")
      .filter(l => l.includes("|")).map(l => l.split("|")[0].trim()).filter(Boolean);
    const im = document.getElementById("im-enable")?.checked ? [document.getElementById("im-type").value] : [];
    return [...new Set([...PROVIDERS, ...names("addon-src"), ...im, ...names("newznab-src"), "easynews"])];
  }
  // the sources turned on, for the source order
  function enabledSources() {
    const ticked = [...document.querySelectorAll("#providers input:checked")].map(i => i.value);
    const usenet = document.getElementById("unet-enable")?.checked;
    const typed = sources().filter(v => !PROVIDERS.includes(v) && (v !== "easynews" || usenet));
    return [...new Set([...ticked, ...typed])];
  }
  let drawSources = () => {};
  const services = () => Object.keys(SERVICE_LABELS);
  const label = (kind, v) => (kind === "stream" ? STREAM_LABELS[v] : kind === "service" ? SERVICE_LABELS[v] : null) || v;

  // --------------------------------------------------------------- controls
  function check(path, text) {
    return h("label", {}, h("input", {type: "checkbox", checked: !!at(path), onchange: e => put(path, e.target.checked)}), " " + text);
  }
  function pick(path, text, options) {
    return h("label", {}, text + " ", h("select", {onchange: e => put(path, e.target.value)},
      options.map(([v, t]) => h("option", {value: v, selected: at(path) === v}, t))));
  }
  function numb(path, text, {min = 0, max, step = 1, scale = 1, blank = null} = {}) {
    const v = at(path);
    return h("label", {}, text + " ", h("input", {type: "number", className: "narrow", min, step, ...(max != null ? {max} : {}),
      value: v == null || (blank === null && !v) ? "" : +(v / scale).toFixed(4),
      onchange: e => {
        let n = parseFloat(e.target.value);
        if (!isNaN(n)) { n = Math.max(min, max != null ? Math.min(n, max) : n); e.target.value = n; }
        put(path, isNaN(n) ? blank : n * scale);
      }}));
  }
  // two boxes; an empty one means no limit on that side
  function range(path, text, scale, top, step = 1) {
    const box = side => h("input", {type: "number", min: 0, step, placeholder: side ? "no maximum" : "no minimum",
      "aria-label": `${text}, ${side ? "highest" : "lowest"}`, className: "narrow"});
    const lo = box(0), hi = box(1), cur = at(path);
    if (cur) { if (cur[0] > 0) lo.value = +(cur[0] / scale).toFixed(3); if (cur[1] < top) hi.value = +(cur[1] / scale).toFixed(3); }
    const save = () => {
      const a = parseFloat(lo.value), b = parseFloat(hi.value);
      put(path, isNaN(a) && isNaN(b) ? null : [isNaN(a) ? 0 : Math.max(0, a * scale), isNaN(b) ? top : Math.max(0, b * scale)]);
    };
    lo.onchange = hi.onchange = save;
    return h("div", {className: "range"}, h("span", {}, text), lo, h("span", {className: "hint"}, "to"), hi);
  }
  function lines(path, text, rows = 3, placeholder = "one per line") {
    return h("label", {}, text, h("textarea", {rows, placeholder, spellcheck: false, value: (at(path) || []).join("\n"),
      onchange: e => put(path, [...new Set(e.target.value.split("\n").map(x => x.trim()).filter(Boolean))])}));
  }
  // moving things in a list by mouse; the buttons do it on a phone
  function draggable(box, done) {
    let held = null;
    box.addEventListener("dragstart", e => { held = e.target.closest?.(".pref-item"); e.stopPropagation(); });
    box.addEventListener("dragover", e => {
      if (!held) return;
      e.preventDefault();
      const after = [...box.querySelectorAll(".pref-item")].filter(i => i !== held)
        .find(i => e.clientY < i.getBoundingClientRect().top + i.offsetHeight / 2);
      box.insertBefore(held, after || null);
    });
    box.addEventListener("dragend", () => { if (held) done([...box.querySelectorAll(".pref-item")].map(i => +i.dataset.i)); held = null; });
  }
  const mover = (list, i, save) => [[-1, "▲", "Move up"], [1, "▼", "Move down"]].map(([d, sign, title]) =>
    h("button", {type: "button", className: "mini", title, "aria-label": title, disabled: !list[i + d], onclick: () => {
      const l = [...list]; [l[i], l[i + d]] = [l[i + d], l[i]]; save(l);
    }}, sign));
  // a list of known values: chips plus a menu to add one
  function chips(path, options, {ordered = false, kind = null, onadd = null, redraw = null} = {}) {
    const box = h("div", {className: "chips" + (ordered ? " ordered" : "")});
    const draw = () => {
      const list = at(path) || [], lock = tvLock(path);
      const all = (typeof options === "function" ? options() : options).filter(v => !lock.other.includes(v));
      const save = l => { put(path, [...new Set([...lock.mine.filter(v => list.includes(v)), ...l])]); draw(); };
      const left = all.filter(v => !list.includes(v));
      const add = v => { const l = [...list, ...v]; put(path, l); if (onadd) onadd(v); draw(); };
      const items = h("div", {className: "chip-list"}, list.map((v, i) =>
        h("div", {className: "pref-item", draggable: ordered, "data-i": i}, h("span", {}, label(kind, v)),
          h("span", {className: "tools"}, ordered ? mover(list, i, save) : null,
            lock.mine.includes(v) ? h("span", {className: "mini locked", title: "Your TV can't play it. Change the TV preset to unlock."}, "🔒")
              : h("button", {type: "button", className: "mini", title: "Remove", "aria-label": `Remove ${label(kind, v)}`,
              onclick: () => save(list.filter(x => x !== v))}, "✕")))));
      if (ordered) draggable(items, order => save(order.map(i => list[i])));
      box.replaceChildren(items,
        h("select", {"aria-label": "Add a value", disabled: !left.length, onchange: e => e.target.value && add([e.target.value])},
          h("option", {value: ""}, left.length ? "Add…" : "All added"), left.map(v => h("option", {value: v}, label(kind, v)))),
        h("div", {className: "chip-ends"},
          left.length ? h("button", {type: "button", className: "mini", onclick: () => add(left)}, "Add all") : null,
          list.length > lock.mine.length ? h("button", {type: "button", className: "mini", onclick: () => save([])}, "Clear") : null));
    };
    draw();
    if (redraw) redraw[path] = draw;
    return box;
  }
  // excluded / required / included / preferred of one property
  function four(cat) {
    const options = O.categories[cat] || (cat === "Indexers" ? () => ["Unknown", ...sources()] : cat === "Services" ? services : null);
    const kind = cat === "StreamTypes" ? "stream" : cat === "Services" ? "service" : null, redraw = {};
    const grid = h("div", {className: "fl-grid"});
    for (const l of LISTS) {
      if (l === "preferred" && cat === "Services") continue;     // their order is the Sources tab's
      const path = l + cat;
      const box = h("div", {className: `fl-box fl-${l}`}, name(LIST_HELP[l]));
      if (options) box.append(chips(path, options, {ordered: l === "preferred", kind, redraw, onadd: v => {
        // a value can't be both thrown out and wanted
        for (const other of l === "excluded" ? ["required", "included", "preferred"] : ["excluded"]) {
          const cur = F[other + cat] || [], rest = cur.filter(x => !v.includes(x));
          if (rest.length !== cur.length) { put(other + cat, rest); redraw[other + cat]?.(); }
        }
      }}));
      else box.append(lines(path, "", 4));
      grid.append(box);
    }
    return grid;
  }
  // a list of small records, such as patterns with a name and points
  function records(path, fields, blankRow) {
    const box = h("div", {className: "records"});
    const draw = () => {
      const list = at(path) || [];
      const save = l => { put(path, l); draw(); };
      const items = list.map((r, i) => h("div", {className: "record"},
        fields.map(f => {
          const set = v => { if (v === null || v === "") delete r[f.key]; else r[f.key] = v; touched(); };
          if (f.type === "check") return h("label", {className: "inline"}, h("input", {type: "checkbox", checked: r[f.key] ?? f.default,
            onchange: e => set(e.target.checked)}), " " + f.text);
          if (f.type === "long") return h("textarea", {rows: 2, spellcheck: false, value: r[f.key] || "", placeholder: f.text,
            "aria-label": f.text, onchange: e => set(e.target.value)});
          return h("input", {type: f.type || "text", className: f.type === "number" ? "narrow" : "", value: r[f.key] ?? "",
            placeholder: f.text, "aria-label": f.text, step: "any",
            onchange: e => set(f.type === "number" ? (e.target.value === "" ? null : parseFloat(e.target.value)) : e.target.value.trim())});
        }),
        h("span", {className: "tools"}, mover(list, i, save),
          h("button", {type: "button", className: "mini", title: "Remove", "aria-label": "Remove", onclick: () => save(list.filter((_, j) => j !== i))}, "✕"))));
      box.replaceChildren(...items, h("button", {type: "button", className: "ghost small",
        onclick: () => save([...list, {...blankRow}])}, "+ Add"));
    };
    draw();
    return box;
  }

  async function ask(body) {
    const r = await fetch("/api/filters/check", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : `the server answered ${r.status}`);
    return d;
  }
  const textOf = x => typeof x === "string" ? x : x.pattern ?? x.expression ?? "";
  // checks every pattern or expression of a section, and its synced lists
  function checker(what) {
    const regex = what === "Regex", field = regex ? "patterns" : "expressions";
    const suffix = regex ? "RegexPatterns" : "StreamExpressions";
    const out = h("div", {className: "findings", role: "status"});
    const btn = h("button", {type: "button", className: "ghost", onclick: async () => {
      out.replaceChildren("Checking…");
      const places = [], texts = [], urls = [];
      for (const l of [...LISTS, "ranked"]) {
        (F[l + suffix] || []).forEach((x, i) => { if (textOf(x).trim() && !textOf(x).startsWith("<SYNCED:")) { places.push(`${l} ${i + 1}`); texts.push(textOf(x)); } });
        urls.push(...(F["synced" + l[0].toUpperCase() + l.slice(1) + what + "Urls"] || []));
      }
      try {
        const d = await ask({[field]: texts.slice(0, 500), urls: [...new Set(urls)].slice(0, 20)});
        const bad = d[field].map((e, i) => e && `${places[i]}: ${e}`).filter(Boolean);
        d.urls.forEach((u, i) => u.error && bad.push(`${[...new Set(urls)][i]}: ${u.error}`));
        const found = d.urls.reduce((n, u) => n + u.count, 0);
        out.replaceChildren(...(bad.length ? bad.map(b => h("p", {className: "err"}, b))
          : [h("p", {className: "ok"}, texts.length || urls.length ? `No problems in ${texts.length} of yours${urls.length ? ` and ${found} synced` : ""}.` : "Nothing to check yet.")]));
      } catch (e) { out.replaceChildren(h("p", {className: "err"}, `Could not check: ${e.message}`)); }
    }}, "Check for mistakes");
    return h("div", {}, h("div", {className: "actions"}, btn), out);
  }

  // what a synced list holds, with a switch and points for each entry
  function viewer(what) {
    const regex = what === "Regex", field = regex ? "pattern" : "expression", store = regex ? "regexOverrides" : "selOverrides";
    const box = h("div", {});
    const urls = [...new Set([...LISTS, "ranked"].flatMap(l => F["synced" + l[0].toUpperCase() + l.slice(1) + what + "Urls"] || []))];
    const same = (o, x) => o[field] === x[field] || (regex && x.name && o.originalName === x.name);
    const change = (x, patch) => {
      const list = (F[store] || []).filter(o => !same(o, x)), old = (F[store] || []).find(o => same(o, x));
      const o = {...(old || {[field]: x[field], ...(regex && x.name ? {originalName: x.name} : {})}), ...patch};
      for (const k of ["score", "disabled"]) if (o[k] == null) delete o[k];
      put(store, "score" in o || "disabled" in o || o.name ? [...list, o] : list);
    };
    const show = async url => {
      const out = h("div", {className: "synced"}, "Loading…");
      box.replaceChildren(out);
      try {
        const {items, error} = (await ask({urls: [url], items: true})).urls[0];
        if (!items?.length) { out.replaceChildren(h("p", {className: "err"}, error || "The list is empty.")); return; }
        const search = h("input", {type: "text", placeholder: `Search ${items.length} entries`, "aria-label": "Search", oninput: () => draw()});
        const list = h("div", {});
        const draw = () => {
          const q = search.value.toLowerCase();
          const hits = items.filter(x => !q || `${x.name || ""} ${x[field]}`.toLowerCase().includes(q));
          list.replaceChildren(...hits.slice(0, 100).map(x => {
            const o = (F[store] || []).find(v => same(v, x)) || {};
            return h("div", {className: "synced-row"},
              h("label", {className: "inline"}, h("input", {type: "checkbox", checked: !(o.disabled ?? x.enabled === false),
                onchange: e => change(x, {disabled: e.target.checked ? (x.enabled === false ? false : null) : true})}),
                h("span", {title: x[field] || ""}, " " + (x.name || (x[field] || "").slice(0, 90)))),
              h("input", {type: "number", step: "any", className: "narrow", "aria-label": "Points", placeholder: x.score ?? "points", value: o.score ?? "",
                onchange: e => change(x, {score: e.target.value === "" ? null : parseFloat(e.target.value)})}));
          }), hits.length > 100 ? hint(`${hits.length - 100} more. Search to find them.`) : "");
        };
        draw();
        out.replaceChildren(search, list);
      } catch (e) { out.replaceChildren(h("p", {className: "err"}, `Could not load: ${e.message}`)); }
    };
    return block("Change entries of a synced list",
      urls.length ? h("select", {onchange: e => e.target.value && show(e.target.value)}, h("option", {value: ""}, "Choose a list…"),
        urls.map(u => h("option", {value: u}, u))) : hint("Add a list above, then reopen this section."), box,
      (F[store] || []).length ? h("button", {type: "button", className: "ghost small", onclick: e => { put(store, []); e.target.remove(); box.replaceChildren(); }},
        `Undo all ${F[store].length} changes`) : null);
  }
  function synced(what) {
    return block("Synced lists",
      hint("Addresses of JSON lists that others maintain, one per line. They are fetched again every hour. Find some on the ",
        h("a", {href: `https://community.aiostreams.org/browse?kind=${what === "Regex" ? "regexes" : "expressions"}`, target: "_blank", rel: "noopener"}, "AIOStreams community site"), "."),
      h("div", {className: "fl-grid wide"}, [...LISTS, "ranked"].map(l =>
        h("div", {className: `fl-box fl-${l}`}, name(LIST_HELP[l] || "Ranked"),
          lines("synced" + l[0].toUpperCase() + l.slice(1) + what + "Urls", "", 2, "https://…")))), viewer(what));
  }
  function scope(path) {
    return h("div", {className: "fl-grid"},
      h("div", {className: "fl-box"}, name("Only for"), hint("Empty means everything."),
        TYPES.map(([v, t]) => h("label", {}, h("input", {type: "checkbox", checked: (at(path + ".requestTypes") || []).includes(v),
          onchange: e => { const cur = (at(path + ".requestTypes") || []).filter(x => x !== v);
            put(path + ".requestTypes", e.target.checked ? [...cur, v] : cur); }}), " " + t))),
      h("div", {className: "fl-box"}, name("Only from these sources"), hint("Empty means all."), chips(path + ".addons", sources)));
  }
  const block = (title, ...kids) => h("div", {className: "block"}, h("h4", {}, title), ...kids);
  function perType(path, scale, top, step) {
    return [["movies", "Movies"], ["series", "Series"], ["anime", "Anime"]].map(([k, t]) => range(`${path}.${k}`, t, scale, top, step));
  }
  function bySize(path, scale, top, step, unit) {
    const pickRes = h("div", {}), used = Object.keys(at(path + ".resolution") || {});
    const add = r => pickRes.append(block(`${r} only`, ...perType(`${path}.resolution.${r}`, scale, top, step)));
    used.filter(r => Object.keys(at(`${path}.resolution.${r}`) || {}).length).forEach(add);
    return [block(`Every resolution (${unit})`, ...perType(path + ".global", scale, top, step)), pickRes,
      h("label", {}, "Give one resolution its own limits ", h("select", {onchange: e => { if (!e.target.value) return; add(e.target.value);
        e.target.selectedOptions[0].remove(); e.target.value = ""; }}, h("option", {value: ""}, "Choose…"),
        O.categories.Resolutions.filter(r => !used.includes(r)).map(r => h("option", {value: r}, r))))];
  }
  const DEDUP = [["disabled", "Keep every copy"], ["single_result", "One copy"], ["per_service", "One per service"], ["per_addon", "One per source"]];

  // --------------------------------------------------------------- sections
  const SECTIONS = [
    ["Cache", ["excludeUncached", "excludeCached"], () => [
      hint("Cached means the debrid service already has it, so it plays at once. Real-Debrid, AllDebrid and some others don't tell; their results are shown as not known and stay."),
      check("excludeUncached", "Hide everything uncached"), check("excludeCached", "Hide everything cached"),
      ...[["Uncached", "uncached"], ["Cached", "cached"]].map(([K, t]) => block(`Hide only some ${t} results`,
        h("div", {className: "fl-grid"},
          h("div", {className: "fl-box"}, name("Services"), chips(`exclude${K}FromServices`, services, {kind: "service"})),
          h("div", {className: "fl-box"}, name("Sources"), chips(`exclude${K}FromAddons`, sources)),
          h("div", {className: "fl-box"}, name("Stream types"), chips(`exclude${K}FromStreamTypes`, ["debrid", "usenet", "p2p", "http"], {kind: "stream"}))),
        pick(`exclude${K}Mode`, "When more than one of these is set, hide what matches", [["or", "any of them"], ["and", "all of them"]])))]],
    ...CATS.map(([c, t]) => [t, LISTS.map(l => l + c), () => [four(c),
      c === "Languages" ? h("div", {}, hint("“Original” follows the title's own language. “Dual Audio” and “Multi” are what the release name says."),
        check("languageInference.enabled", "When a release names no language, take it from the title it uses (a French title means French)"),
        h("div", {className: "row"}, [["title", "film or show titles"], ["episodeTitle", "episode titles"]].map(([v, t2]) =>
          h("label", {}, h("input", {type: "checkbox", checked: (at("languageInference.sources") || []).includes(v), onchange: e => {
            const cur = (at("languageInference.sources") || []).filter(x => x !== v);
            put("languageInference.sources", e.target.checked ? [...cur, v] : cur); }}), ` from ${t2}`))), hint("Neither ticked means both.")) : null,
      c === "VisualTags" ? hint("“DV Only” is Dolby Vision without an HDR fallback. “HDR+DV” has both.") : null]]),
    ["Seeders", ["requiredSeederRange", "excludeSeederRange", "includeSeederRange"], () => [
      range("requiredSeederRange", "Keep only", 1, O.max.seeders), range("excludeSeederRange", "Remove", 1, O.max.seeders),
      range("includeSeederRange", "Always keep", 1, O.max.seeders),
      block("Apply to", hint("Empty means all of them."), chips("seederRangeTypes", ["p2p", "cached", "uncached"]))]],
    ["Age", ["requiredAgeRange", "excludeAgeRange", "includeAgeRange"], () => [hint("In days since it was posted, for sources that say."),
      range("requiredAgeRange", "Keep only", 24, O.max.age), range("excludeAgeRange", "Remove", 24, O.max.age),
      range("includeAgeRange", "Always keep", 24, O.max.age),
      block("Apply to", hint("Empty means all of them."), chips("ageRangeTypes", ["usenet", "debrid", "p2p"]))]],
    ["Matching", ["titleMatching", "yearMatching", "seasonEpisodeMatching", "episodeTitleMatching"], () => [
      hint("Every result is already checked against the title. These rules are stricter."),
      block("Title", check("titleMatching.enabled", "Compare titles closely"),
        row(pick("titleMatching.mode", "Titles must", [["exact", "be the same"], ["contains", "contain it"]]),
          numb("titleMatching.similarityThreshold", "How alike (%)", {max: 100, scale: 0.01, blank: 0.85}),
          pick("titleMatching.ambiguousResults", "Same name as another film or show", [["keep", "keep"], ["discard", "remove"]])), scope("titleMatching")),
      block("Year", check("yearMatching.enabled", "Check the year"),
        row(numb("yearMatching.tolerance", "Years it may be off", {max: 100, blank: 1}), check("yearMatching.strict", "Remove results without a year")),
        h("div", {className: "row"}, h("span", {}, "…for"), TYPES.map(([v, t]) => h("label", {}, h("input", {type: "checkbox",
          checked: (at("yearMatching.strictTypes") || []).includes(v), onchange: e => { const cur = (at("yearMatching.strictTypes") || []).filter(x => x !== v);
            put("yearMatching.strictTypes", e.target.checked ? [...cur, v] : cur); }}), " " + t))),
        check("yearMatching.useInitialAirDate", "For series, only accept the year the show began"), scope("yearMatching")),
      block("Season and episode", check("seasonEpisodeMatching.enabled", "Check the season and episode"),
        check("seasonEpisodeMatching.strict", "Remove results that name neither"), scope("seasonEpisodeMatching")),
      block("Episode title", check("episodeTitleMatching.enabled", "Compare episode titles when a release names one"),
        numb("episodeTitleMatching.similarityThreshold", "How alike (%)", {max: 100, scale: 0.01, blank: 0.8}), scope("episodeTitleMatching"))]],
    ["Keyword", LISTS.map(l => l + "Keywords"), () => [four("Keywords"), hint("Whole words in the file name, folder name, indexer or release group. Capitals don't matter.")]],
    ["Release group", LISTS.map(l => l + "ReleaseGroups"), () => [four("ReleaseGroups"), hint("“Unknown” stands for results that name no group.")]],
    ...CATS2.map(([c, t]) => [t, LISTS.map(l => l + c), () => [four(c)]]),
    ["Regex", [...LISTS, "ranked"].map(l => l + "RegexPatterns").concat([...LISTS, "ranked"].map(l => `synced${l[0].toUpperCase()}${l.slice(1)}RegexUrls`)), () => [
      hint("A pattern may be written as ", h("code", {}, "/pattern/flags"), ". They look at the file name, folder name, indexer and release group."),
      h("div", {className: "fl-grid wide"}, ["excluded", "required", "included"].map(l =>
        h("div", {className: `fl-box fl-${l}`}, name(LIST_HELP[l]), lines(l + "RegexPatterns", "", 4)))),
      block("Preferred", hint("Order counts: the first is best. Sort by “regexPatterns” to use them."),
        records("preferredRegexPatterns", [{key: "name", text: "Name"}, {key: "pattern", text: "Pattern", type: "long"}], {name: "", pattern: ""})),
      block("Ranked", hint("Each match adds its points. Sort by “regexScore” to use them."),
        records("rankedRegexPatterns", [{key: "name", text: "Name"}, {key: "pattern", text: "Pattern", type: "long"},
          {key: "score", text: "Points", type: "number"}], {name: "", pattern: "", score: 0})),
      synced("Regex"), checker("Regex")]],
    ["Stream expression", [...LISTS, "ranked"].map(l => l + "StreamExpressions").concat([...LISTS, "ranked"].map(l => `synced${l[0].toUpperCase()}${l.slice(1)}StreamExpressionUrls`)), () => [
      hint("Rules written in AIOStreams' expression language. They pick results from the whole list, for example ",
        h("code", {}, "size(resolution(streams, '1080p'), '20GB')"), " or ",
        h("code", {}, "count(cached(streams)) > 5 ? uncached(streams) : []"), ". ",
        h("a", {href: "https://aiostreams.org/reference/stream-expressions", target: "_blank", rel: "noopener"}, "Language reference")),
      ...[["excluded", "Excluded", "Removes what it picks."], ["required", "Required", "Keeps only what one of them picks."],
        ["included", "Included", "Protects what it picks from the other filters."],
        ["preferred", "Preferred", "The first is best. Sort by “streamExpressionMatched”."],
        ["ranked", "Ranked", "Adds points to what it picks. Sort by “streamExpressionScore”."]].map(([l, t, help]) =>
        block(t, hint(help), records(l + "StreamExpressions", [{key: "expression", text: "Expression", type: "long"},
          ...(l === "ranked" ? [{key: "score", text: "Points", type: "number"}] : []),
          {key: "enabled", text: "on", type: "check", default: true}], {expression: "", ...(l === "ranked" ? {score: 0} : {})}))),
      synced("StreamExpression"), checker("StreamExpression")]],
    ["Size", ["size"], () => bySize("size", 1e9, O.max.size, 0.1, "GB")],
    ["Bitrate", ["bitrate"], () => [hint("Megabits a second, worked out from the size and the running time."),
      check("bitrate.useMetadataRuntime", "Use the title's usual running time when the source gives none"),
      ...bySize("bitrate", 1e6, O.max.bitrate, 0.1, "Mbps")]],
    ["Result limits", ["resultLimits"], () => [hint("The most results of each kind. Empty means no limit."),
      pick("resultLimits.mode", "A result", [["independent", "must fit every limit"], ["conjunctive", "counts against all limits together"]]),
      hint("Together: “5 per resolution, 2 per quality” then allows 2 of each resolution-and-quality pair, not 2 of a quality overall."),
      h("div", {className: "limits"}, [["global", "In all"], ["resolution", "Per resolution"], ["quality", "Per quality"], ["service", "Per service"],
        ["serviceResolution", "Per service and resolution"], ["addon", "Per source"], ["streamType", "Per stream type"],
        ["indexer", "Per indexer"], ["releaseGroup", "Per release group"]].map(([k, t]) => numb("resultLimits." + k, t)))]],
    ["Duplicates", ["deduplicator"], () => [check("deduplicator.enabled", "Remove duplicates"),
      block("What counts as the same release", ...[["filename", "The same file name"], ["infoHash", "The same torrent or NZB"], ["smartDetect", "Alike in the details below (smart detect)"]]
        .map(([v, t]) => h("label", {}, h("input", {type: "checkbox", checked: (at("deduplicator.keys") || []).includes(v), onchange: e => {
          const cur = (at("deduplicator.keys") || []).filter(x => x !== v); put("deduplicator.keys", e.target.checked ? [...cur, v] : cur); }}), " " + t)),
        chips("deduplicator.smartDetectAttributes", O.smartAttributes),
        numb("deduplicator.smartDetectRounding", "Sizes and bitrates this close are the same (%)", {min: 0.01, max: 50, step: "any", blank: 10})),
      block("What to keep", h("div", {className: "limits"}, [["cached", "Cached"], ["uncached", "Uncached"], ["p2p", "P2P"], ["http", "Direct links"],
        ["live", "Live"], ["youtube", "YouTube"], ["external", "External"]].map(([k, t]) => pick("deduplicator." + k, t, DEDUP))),
        pick("deduplicator.multiGroupBehaviour", "When copies are of different kinds", [["aggressive", "drop uncached and P2P if one is cached"],
          ["conservative", "drop uncached of a service that has it cached"], ["keep_all", "keep the best of each kind"]]),
        pick("deduplicator.libraryBehaviour", "Copies already in your debrid account", [["ignore", "no difference"], ["prefer", "go first"], ["exclusive", "replace the others"]])),
      block("Ties", ...[["torrent_seeders", "More seeders win"], ["usenet_age", "Newer usenet posts win"]].map(([type, t]) => {
        const list = () => at("deduplicator.tiebreakers") || [], cur = () => list().find(x => x.type === type);
        return row(h("label", {}, t + " ", h("select", {onchange: e => { const rest = list().filter(x => x.type !== type);
          put("deduplicator.tiebreakers", e.target.value ? [...rest, {type, position: e.target.value}] : rest); }},
          [["", "never"], ["before_addon", "before the order of sources"], ["after_addon", "after the order of sources"]].map(([v, l]) =>
            h("option", {value: v, selected: (cur()?.position || "") === v}, l)))));
      })),
      block("Never touch results of", chips("deduplicator.excludeAddons", sources)),
      block("Merge", check("deduplicator.merge.enabled", "Give the kept copy what the others knew"), chips("deduplicator.merge.fields", O.mergeFields))]],
    ["Miscellaneous", ["excludeSeasonPacks", "enableMediaInfo", "digitalReleaseFilter", "tmdbApiKey"], () => [
      block("Season packs", check("excludeSeasonPacks", "Hide season packs")),
      block("SeaDex", check("enableSeadex", "Look up the best anime releases on SeaDex"), hint("Sort by “seadex” to put them first.")),
      block("Media info", check("enableMediaInfo", "Look up the real languages, HDR and audio of known files"),
        hint("Asks RemuxDB, a free database of files that were examined. Adds up to a few seconds.")),
      block("Digital release", check("digitalReleaseFilter.enabled", "Hide results for titles that aren't out yet"),
        row(numb("digitalReleaseFilter.tolerance", "Days early that are fine", {max: 365, blank: 0}),
          check("digitalReleaseFilter.checkResultAge", "Also compare each result's own age"),
          check("digitalReleaseFilter.showInfoOnFilter", "Say so in the list")), scope("digitalReleaseFilter")),
      block("TMDB key (optional)", hint("Adds titles in other languages and exact digital release dates. ",
          (typeof SERVER_INFO !== "undefined" && SERVER_INFO.tmdbKeyDefault)
            ? "This server already uses its own key for everyone, so leave this empty unless you want your own. " : "",
          "A key is free at ", h("a", {href: "https://www.themoviedb.org/settings/api", target: "_blank", rel: "noopener"}, "themoviedb.org"),
          " (Settings → API); either kind of key works."),
        h("label", {}, "Key ", h("input", {type: "password", autocomplete: "off", value: F.tmdbApiKey || "", onchange: e => put("tmdbApiKey", e.target.value.trim() || null)})))]],
    ["Copy or paste settings", [], () => {
      const area = h("textarea", {rows: 5, spellcheck: false, placeholder: "Paste an AIOStreams export, or filters copied from here"});
      const out = h("div", {role: "status"});
      const say = (cls, t) => out.replaceChildren(h("p", {className: cls}, t));
      return [hint("Works with AIOStreams' exported configuration. Only filters and sorting are taken from it; keys and services are left alone. Lists of AIOStreams addons are not carried over, as the sources differ."), area,
        h("div", {className: "actions"},
          h("button", {type: "button", className: "ghost", onclick: async () => {
            try {
              let d = JSON.parse(area.value);
              d = [d, d.config, d.userData, d.filtering].find(x => x && O.settings.some(k => k in x)) || {};
              const known = Object.fromEntries(O.settings.filter(k => d[k] != null).map(k => [k, d[k]]));
              const n = Object.keys(known).length;
              if (!n) throw new Error("there are no filters in it");
              const names = new Set(sources()), clean = o => { for (const [k, v] of Object.entries(o || {})) {
                if (/addons$/i.test(k) && Array.isArray(v)) o[k] = v.filter(x => names.has(x)); else if (v && typeof v === "object" && !Array.isArray(v)) clean(v); } };
              clean(known);
              if (F.tvPreset && !known.tvPreset) known.tvPreset = F.tvPreset;     // the TV stays
              const key = F.tmdbApiKey, good = (await ask({settings: known})).settings;
              set({...good, ...(key ? {tmdbApiKey: key} : {})});
              document.getElementById("filter-note").textContent = `Took over ${n} settings. Save to keep them.`;
            } catch (e) { say("err", `Could not use it: ${e.message}`); }
          }}, "Use these settings"),
          h("button", {type: "button", className: "ghost", onclick: () => { const {tmdbApiKey, ...rest} = F; area.value = JSON.stringify(rest, null, 1); area.select();
            say("hint", "Copy the text above."); }}, "Show mine"),
          h("button", {type: "button", className: "ghost", onclick: () => { set(structuredClone(O.fresh));
            document.getElementById("filter-note").textContent = "Back to the defaults. Save to keep them."; }}, "Back to defaults")), out];
    }],
  ];

  // ----------------------------------------------------------------- sorting
  const SORT_LISTS = [["global", "Everything"], ["movies", "Movies"], ["series", "Series"], ["anime", "Anime"],
    ["cached", "Cached results"], ["uncached", "Uncached results"], ["cachedMovies", "Cached, movies"], ["uncachedMovies", "Uncached, movies"],
    ["cachedSeries", "Cached, series"], ["uncachedSeries", "Uncached, series"], ["cachedAnime", "Cached, anime"], ["uncachedAnime", "Uncached, anime"]];
  const SORT_NAMES = Object.fromEntries(SORT_LISTS);
  // what a movie, series or anime request will use; the same rules as the server
  function sortFor(kind) {
    const c = F.sortCriteria || {}, K = kind[0].toUpperCase() + kind.slice(1), has = k => (c[k] || []).length;
    const main = has(kind) ? kind : "global";
    const cached = has("cached" + K) ? "cached" + K : has("cached") ? "cached" : null;
    const uncached = has("uncached" + K) ? "uncached" + K : has("uncached") ? "uncached" : null;
    const split = (c[main] || [])[0]?.key === "cached" && cached && uncached;
    return {main, cached, uncached, split};
  }
  function sortSummary() {
    const keys = k => ((F.sortCriteria || {})[k] || []).map(x => sortName(x.key)).join(" → ") || "nothing: results stay in the order they were found";
    return h("div", {className: "sort-sum"}, [["movies", "Movies"], ["series", "Series"], ["anime", "Anime"]].map(([kind, t]) => {
      const r = sortFor(kind);
      const rows = r.split
        ? [h("div", {}, h("b", {}, t), ` first ${(F.sortCriteria[r.main][0].direction === "asc") ? "uncached, then cached" : "cached, then uncached"}, each sorted by its own list`),
           h("div", {className: "sub"}, `Cached · ${SORT_NAMES[r.cached]}: ${keys(r.cached)}`),
           h("div", {className: "sub"}, `Uncached · ${SORT_NAMES[r.uncached]}: ${keys(r.uncached)}`)]
        : [h("div", {}, h("b", {}, t), ` · ${SORT_NAMES[r.main]}: ${keys(r.main)}`)];
      if (!r.split && (r.cached || r.uncached)) rows.push(h("div", {className: "sub warn"},
        r.cached && r.uncached ? `The cached and uncached lists are set but unused: put “Cached” first in “${SORT_NAMES[r.main]}” to use them.`
          : `Only the ${r.cached ? "cached" : "uncached"} list is set; both are needed to sort the two apart.`));
      return h("div", {className: "sort-type"}, rows);
    }));
  }
  function sourceOrder() {
    const box = h("div", {});
    const draw = () => {
      const all = enabledSources(), kept = F.sourceOrder || [];
      const saved = kept.filter(v => all.includes(v)), off = kept.filter(v => !all.includes(v));
      const list = [...saved, ...all.filter(v => !saved.includes(v))];
      // sources that are off keep their places at the end, for later
      const save = l => { put("sourceOrder", l.length ? [...l, ...off] : []); draw(); };
      const items = h("div", {className: "ordered"}, list.map((v, i) => h("div", {className: "pref-item", draggable: true, "data-i": i},
        h("span", {}, v), h("span", {className: "tools"}, mover(list, i, save)))));
      draggable(items, order => save(order.map(i => list[i])));
      box.replaceChildren(items, saved.length ? h("button", {type: "button", className: "ghost small", onclick: () => save([])}, "Back to the usual order") : "");
    };
    drawSources = draw;
    draw();
    return [hint("The sources you have turned on. With a result limit, torrent sources are searched 5 at a time from the top until there are enough. Also used by the “Source” sort key and by duplicates that keep the first source."), box];
  }
  function sorting() {
    const box = h("div", {}), which = h("select", {onchange: () => draw()}), sum = h("div", {});
    function draw() {
      const key = which.value || "global", path = "sortCriteria." + key, list = at(path) || [];
      const save = l => { put(path, l); draw(); };
      which.replaceChildren(...SORT_LISTS.map(([v, t]) => h("option", {value: v, selected: v === key},
        t + (v !== "global" && (at("sortCriteria." + v) || []).length ? " (set)" : ""))));
      const items = h("div", {className: "ordered"}, list.map((k, i) => h("div", {className: "pref-item sk-row", draggable: true, "data-i": i},
        h("span", {className: "sk-name"}, h("b", {}, `${i + 1}. ${sortName(k.key)}`)), h("span", {className: "sk-desc"}, SORT_INFO[k.key]?.[1] || ""),
        h("span", {className: "tools"},
          h("button", {type: "button", className: "mini sk-dir", title: "Turn around", "aria-label": `${sortName(k.key)}: ${sortSays(k.key, k.direction)}. Turn around`, onclick: () =>
            save(list.map((x, j) => j === i ? {...x, direction: x.direction === "asc" ? "desc" : "asc"} : x))}, (k.direction === "asc" ? "▲ " : "▼ ") + sortSays(k.key, k.direction)),
          mover(list, i, save),
          h("button", {type: "button", className: "mini", title: "Remove", "aria-label": `Remove ${sortName(k.key)}`, onclick: () => save(list.filter((_, j) => j !== i))}, "✕")))));
      draggable(items, order => save(order.map(i => list[i])));
      const left = O.sortKeys.filter(k => !list.some(x => x.key === k));
      const inherit = ["global", "cached", "uncached"].includes(key) ? null
        : /^(un)?cached./.test(key) ? (key.startsWith("un") ? "uncached" : "cached") : "global";
      const from = inherit || (key === "global" ? null : "global");
      box.replaceChildren(
        !list.length ? hint(key === "global" ? "Empty: results stay in the order the sources gave them."
          : !inherit ? "Empty. Only used to sort cached and uncached results apart."
          : (at("sortCriteria." + inherit) || []).length ? `Empty, so “${SORT_NAMES[inherit]}” applies here.` : "Empty.") : "", items,
        h("select", {"aria-label": "Add a key", onchange: e => e.target.value && save([...list, {key: e.target.value, direction: "desc"}])},
          h("option", {value: ""}, "Add a key…"), left.map(k => h("option", {value: k}, `${sortName(k)} — ${SORT_INFO[k]?.[1] || ""}`))),
        !list.length && from && (at("sortCriteria." + from) || []).length ? h("button", {type: "button", className: "ghost small",
          onclick: () => save(structuredClone(at("sortCriteria." + from)))}, `Start from “${SORT_NAMES[from]}”`) : "",
        key === "global" ? h("button", {type: "button", className: "ghost small", onclick: () => save(structuredClone(O.fresh.sortCriteria.global))}, "Back to the default order") : "");
      sum.replaceChildren(sortSummary());
    }
    draw();
    return [h("h3", {className: "sort-h"}, "What each request uses"), sum,
      h("h3", {className: "sort-h"}, "Edit a list"), h("label", {}, "List ", which), box,
      hint("The first key decides; the next ones settle ties. Movies, Series and Anime replace “Everything” when filled. " +
        "Keys that follow a Preferred list need that list filled on the Filters tab."),
      hint("To sort cached and uncached results apart: put “Cached” first, and fill both the cached and the uncached list."),
      h("h3", {className: "sort-h"}, "Source order"), ...sourceOrder()];
  }

  // ----------------------------------------------------------------- drawing
  let marks = [], timer = 0;
  function touched() { clearTimeout(timer); timer = setTimeout(() => { mark(); guide.later(); }, 60); }
  function mark() {
    for (const [badge, keys] of marks) badge.hidden = !keys.some(k => {
      const strip = v => JSON.stringify(v ?? null);
      return strip(F[k]) !== strip(O.blank[k]);
    });
  }
  function render() {
    const host = document.getElementById("filters"), open = new Set([...host.querySelectorAll("details[open]")].map(d => d.dataset.name));
    marks = [];
    host.replaceChildren(...SECTIONS.map(([title, keys, body]) => {
      const badge = h("span", {className: "in-use", hidden: true}, "in use"), inner = h("div", {className: "cat-body"});
      marks.push([badge, keys]);
      const d = h("details", {className: "cat", "data-name": title}, h("summary", {}, title, badge), inner);
      d.addEventListener("toggle", () => d.open ? inner.replaceChildren(...[body()].flat().filter(Boolean)) : inner.replaceChildren());
      d.open = open.has(title);
      return d;
    }));
    document.getElementById("sorting").replaceChildren(...sorting());
    mark();
    guide.later(0);
  }
  function set(next) {
    F = {...structuredClone(O.blank), ...structuredClone(next)};
    render();
    tvShow();
    qpShow();
  }

  // ----------------------------------------------------------------- presets
  // what the chosen TV can't play: always in Excluded, never in the other lists
  function tvLock(path) {
    const m = /^(excluded|required|included|preferred)(Encodes|VisualTags|AudioTags)$/.exec(path);
    const blocked = (m && F && O.tvPresets?.[F.tvPreset]?.block[m[2]]) || [];
    return m?.[1] === "excluded" ? {mine: blocked, other: []} : {mine: [], other: blocked};
  }
  const TV_HELP = "Pick your TV. What it can't play goes into Excluded and stays locked there, " +
    "even if another rule says keep it. What it plays best goes first in Preferred.";
  function tvShow() {
    const sel = document.getElementById("tv-preset"), p = O?.tvPresets?.[F?.tvPreset];
    if (sel && F) sel.value = F.tvPreset || "";
    const box = document.getElementById("tv-hint");
    if (!p) { box.textContent = TV_HELP; return; }
    const names = {Encodes: "Encode", VisualTags: "Visual tag", AudioTags: "Audio tag"};
    const rows = Object.entries(p.block).filter(([, v]) => v.length)
      .map(([c, v]) => h("li", {}, h("b", {}, names[c] + ": "), v.join(", ")));
    box.replaceChildren(p.note, rows.length ? h("ul", {className: "tv-locks"}, rows)
      : h("span", {}, " Nothing is locked out for this TV."));
  }
  function tvPick(id) {
    if (!F || !O.tvPresets) return;
    const old = O.tvPresets[F.tvPreset], p = O.tvPresets[id];
    for (const c of ["Encodes", "VisualTags", "AudioTags"]) {
      // leaving a TV gives back what only it had locked out
      let ex = (F["excluded" + c] || []).filter(v => !(old?.block[c] || []).includes(v));
      if (p) {
        const b = p.block[c];
        ex = [...new Set([...ex, ...b])];
        for (const k of ["required", "included"]) F[k + c] = (F[k + c] || []).filter(v => !b.includes(v));
      }
      F["excluded" + c] = ex;
    }
    if (p) Object.assign(F, {preferredEncodes: p.preferEncodes, preferredVisualTags: p.preferVisual, preferredAudioTags: p.preferAudio,
      excludedQualities: [...new Set([...(F.excludedQualities || []), "CAM", "TS", "TC", "SCR"])]});
    if (p) F.tvPreset = id; else delete F.tvPreset;
    render();
    tvShow();
    for (const name of ["Encode", "Visual tag", "Audio tag"]) {
      const d = document.querySelector(`#filters details[data-name="${name}"]`);
      if (d && p) d.open = true;
    }
    document.getElementById("filter-note").textContent = p
      ? `Set for ${p.label}. The Encode, Visual tag and Audio tag sections below show it. Save to keep it.`
      : "No TV preset. What it had locked out is allowed again. Save to keep it.";
  }
  // ------------------------------------------- quality presets (TRaSH Guides)
  // a Radarr/Sonarr quality profile: Resolution and Quality lists, its custom
  // formats as "TRaSH · " ranked patterns (regexScore is the format score) and
  // its minimum score as an Excluded expression. Another pick replaces them.
  const QP_PREFIX = "TRaSH · ", QP_RULE = "/* TRaSH: below the minimum score */ ";
  const QP_HELP = "Ranks and filters results the way Radarr and Sonarr do with TRaSH Guides' quality profiles: " +
    "only the qualities the profile allows, release groups and streaming services scored, and releases TRaSH marks unwanted " +
    "(low-quality groups, 3D, AV1, upscales, x265 below 4K) removed. Your languages, TV preset and the rest of Filters stay.";
  function qpShow() {
    const sel = document.getElementById("quality-preset"), box = document.getElementById("quality-hint");
    const p = O?.qualityPresets?.[F?.qualityPreset];
    if (sel && F) sel.value = F.qualityPreset || "";
    if (!box) return;
    if (!p) { box.textContent = QP_HELP; return; }
    box.replaceChildren(p.note + " ", h("ul", {className: "tv-locks"},
      h("li", {}, h("b", {}, "Allowed: "), p.resolutions.join(", ") + " · " + p.qualities.join(", ") +
        " (and results that don't name their quality)"),
      h("li", {}, h("b", {}, "Scored: "), `${p.formats} TRaSH custom formats, as ranked patterns named “TRaSH · …”`),
      h("li", {}, h("b", {}, "From: "), `Radarr “${p.from.radarr}” for movies, Sonarr “${p.from.sonarr}” for series`),
      ...(p.skipped.length ? [h("li", {}, h("b", {}, "Left out: "), p.skipped.join(", ") +
        " (your Language lists do this)")] : [])));
  }
  async function qpPick(id) {
    const note = document.getElementById("filter-note");
    if (!F) return;
    let got = null;
    if (id) {
      try {
        const r = await fetch(`/api/filters/quality-presets/${encodeURIComponent(id)}`);
        if (!r.ok) throw new Error(r.status);
        got = await r.json();
      } catch (e) {
        note.textContent = "That preset didn't load. Try again in a moment.";
        qpShow();
        return;
      }
    }
    const had = !!F.qualityPreset;
    F.rankedRegexPatterns = (F.rankedRegexPatterns || []).filter(p => !(p.name || "").startsWith(QP_PREFIX));
    F.excludedStreamExpressions = (F.excludedStreamExpressions || []).filter(e => !(e.expression || "").startsWith(QP_RULE));
    if (got) {
      F.rankedRegexPatterns = [...F.rankedRegexPatterns, ...got.rankedRegexPatterns];
      F.excludedStreamExpressions = [...F.excludedStreamExpressions, ...got.excludedStreamExpressions];
      for (const k of ["requiredResolutions", "preferredResolutions", "requiredQualities", "preferredQualities"]) F[k] = got[k];
      // the format score right after quality, as Radarr and Sonarr sort
      const sc = F.sortCriteria ||= {};
      for (const kind of ["global", "movies", "series", "anime"]) {
        const keys = (sc[kind] || []).filter(k => k.key !== "regexScore");
        if (!keys.length && kind !== "global") continue;
        const at = keys.findIndex(k => k.key === "quality");
        keys.splice(at >= 0 ? at + 1 : Math.min(2, keys.length), 0, {key: "regexScore", direction: "desc"});
        sc[kind] = keys;
      }
      F.qualityPreset = id;
    } else {
      if (had) {
        F.requiredResolutions = []; F.requiredQualities = [];
        F.preferredResolutions = O.fresh.preferredResolutions; F.preferredQualities = O.fresh.preferredQualities;
      }
      delete F.qualityPreset;
    }
    render();
    tvShow();
    qpShow();
    for (const name of ["Resolution", "Quality"]) {
      const d = document.querySelector(`#filters details[data-name="${name}"]`);
      if (d && got) d.open = true;
    }
    note.textContent = got
      ? `Set to TRaSH's ${O.qualityPresets[id].label}. The Resolution and Quality sections, the ranked patterns and the sort order show it. Save to keep it.`
      : had ? "No quality preset. Its patterns, rule and Resolution/Quality limits are gone. Save to keep it." : "";
  }
  function qpMenu() {
    const sel = document.getElementById("quality-preset");
    if (!sel) return;
    const groups = {all: "Movies & series", anime: "Anime"}, opts = {};
    for (const [k, p] of Object.entries(O.qualityPresets || {})) (opts[p.audience] ||= []).push(h("option", {value: k}, p.label));
    sel.replaceChildren(h("option", {value: ""}, "— no quality preset —"),
      ...Object.entries(opts).map(([a, o]) => h("optgroup", {label: groups[a] || a}, o)));
  }
  // ---------------------------------------------------------- ready-made builds
  // quiet: no question first (the Simple setup), and says whether it worked
  async function applyBuild(id, {quiet = false} = {}) {
    const note = document.getElementById("build-note"), btn = document.getElementById("build-go");
    if (!F) return false;
    if (!quiet && !confirm("This replaces your Filters, Results, Mode and Formatter settings and turns on every indexer. Your language lists and TMDB key stay. Services aren't changed. Continue?")) return false;
    btn.disabled = true; note.className = "hint"; note.textContent = "Setting it up…";
    try {
      const r = await fetch(`/api/filters/builds/${encodeURIComponent(id)}`);
      if (!r.ok) throw new Error(r.status);
      const b = await r.json(), mine = {};
      for (const k of b.keep) if (F[k] != null && !(Array.isArray(F[k]) && !F[k].length)) mine[k] = F[k];
      F = {...structuredClone(O.blank), ...structuredClone(b.filters), ...mine};
      if (!(F.preferredLanguages || []).length) F.preferredLanguages = b.languages;
      render();
      tvShow();
      qpShow();
      if (typeof modeApplyBuild === "function") modeApplyBuild(b.mode);
      if (typeof buildApplyExtras === "function") await buildApplyExtras();
      note.className = "ok";
      note.textContent = `${b.label} is set. Check Services, then save.` +
        (b.slowSources.length ? ` For faster searches, turn these slow or down sources off on the Sources tab: ${b.slowSources.join(", ")}.` : "");
      return true;
    } catch (e) {
      note.className = "err";
      note.textContent = "The build didn't load. Try again in a moment.";
      return false;
    } finally {
      btn.disabled = false;
    }
  }
  function tvMenu() {
    const sel = document.getElementById("tv-preset"), groups = {};
    for (const [k, p] of Object.entries(O.tvPresets || {})) (groups[p.brand] ||= []).push(h("option", {value: k}, p.label));
    sel.replaceChildren(h("option", {value: ""}, "— no TV preset —"),
      ...Object.entries(groups).map(([b, opts]) => h("optgroup", {label: b}, opts)));
  }
  function families(kind) {
    if (!kind || !F) return;
    const all = {p2p: ["p2p"], debrid: ["debrid"], usenet: ["usenet", "stremio-usenet"]};
    const keep = kind === "all" ? Object.keys(all) : kind.split("+");
    F.excludedStreamTypes = [...(F.excludedStreamTypes || []).filter(v => !Object.values(all).flat().includes(v)),
      ...Object.entries(all).filter(([k]) => !keep.includes(k)).flatMap(([, v]) => v)];
    render();
  }

  const ready = fetch("/api/filters/options").then(r => { if (!r.ok) throw new Error(r.status); return r.json(); })
    .then(o => { O = o; tvMenu(); qpMenu(); set(o.fresh); })
    .catch(() => { document.getElementById("filters").replaceChildren(h("p", {className: "err"}, "The filters didn't load. Reload the page before saving.")); });
  document.getElementById("tv-hint").textContent = TV_HELP;
  // ------------------------------------------------- the floating sort guide
  // made-up results, sorted on the server with these very settings, so a
  // newcomer sees what their order does
  const guide = (() => {
    let kind = "movie", wait = 0, asked = 0, last = null;
    const KINDS = [["movie", "Movie"], ["series", "Episode"], ["anime", "Anime"]];
    const body = h("div", {className: "sg-body", "aria-live": "polite"});
    const tabsEl = h("div", {className: "sg-kinds", role: "group", "aria-label": "Example for"});
    const toggle = h("button", {type: "button", className: "sg-pill", "aria-expanded": "false", "aria-controls": "sort-guide",
      onclick: () => open(!panel.classList.contains("open"))}, "💡 How your results will look");
    const panel = h("aside", {id: "sort-guide", className: "sg", "aria-label": "How your results will look"},
      h("div", {className: "sg-head"}, h("strong", {}, "How your results will look"),
        h("button", {type: "button", className: "mini", title: "Hide", "aria-label": "Hide the guide", onclick: () => open(false)}, "✕")),
      tabsEl, body);
    const shelf = h("div", {className: "sg-shelf", hidden: true}, panel, toggle);
    document.body.append(shelf);
    function open(on) {
      panel.classList.toggle("open", on); toggle.setAttribute("aria-expanded", on);
      toggle.hidden = on;
      try { localStorage.setItem("it-sort-guide", on ? "open" : "closed"); } catch {}
      if (on) later(0);
    }
    function drawKinds() {
      tabsEl.replaceChildren(...KINDS.map(([k, t]) => h("button", {type: "button", className: "mini" + (k === kind ? " on" : ""),
        "aria-pressed": k === kind, onclick: () => { kind = k; drawKinds(); later(0); }}, t)));
    }
    function show() {
      const on = document.getElementById("t-res")?.classList.contains("on") && !!F;
      shelf.hidden = !on;
      if (!on) return;
      let pref = null;
      try { pref = localStorage.getItem("it-sort-guide"); } catch {}
      open(pref ? pref === "open" : innerWidth >= 1640);
    }
    function later(ms = 450) {
      if (shelf.hidden || !panel.classList.contains("open") || !F) return;
      clearTimeout(wait); wait = setTimeout(load, ms);
    }
    const pageServices = () => [...document.querySelectorAll(".dbrid-row:not(.res-row):not(.sk-row)")]
      .filter(r => document.getElementById("dbrid-enable")?.checked && r.querySelector(".key")?.value.trim()).map(r => r.querySelector(".svc").value);
    const pageUsenet = () => document.getElementById("unet-enable")?.checked
      ? [...document.querySelectorAll("#usenet-rows .usvc")].map(e => e.value) : [];
    const pageSources = () => [...document.querySelectorAll("#providers input:checked")].map(i => i.value);
    async function load() {
      const ticket = ++asked;
      try {
        const r = await fetch("/api/filters/sort-example", {method: "POST", headers: {"Content-Type": "application/json"},
          body: JSON.stringify({settings: F, kind, services: pageServices(), usenet: pageUsenet(), sources: pageSources()})});
        const d = await r.json().catch(() => ({}));
        if (ticket !== asked) return;
        if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : `the server answered ${r.status}`);
        last = d; draw(d);
      } catch (e) {
        if (ticket === asked) body.replaceChildren(h("p", {className: "err"}, `The example didn't load: ${e.message}`));
      }
    }
    const gb = b => b >= 1024 ** 3 ? (b / 1024 ** 3).toFixed(b >= 10 * 1024 ** 3 ? 0 : 1) + " GB" : Math.round(b / 1024 ** 2) + " MB";
    const words = (k, dir) => {
      const listed = {resolution: "Resolutions", quality: "Qualities", encode: "Encodes", visualTag: "VisualTags", audioTag: "AudioTags",
        audioChannel: "AudioChannels", language: "Languages", subtitle: "Subtitles", streamType: "StreamTypes", releaseGroup: "ReleaseGroups"}[k];
      const first = listed && (F["preferred" + listed] || [])[0];
      const say = sortSays(k, dir);
      if (!listed) return say;
      if (!first) return `nothing yet: your Preferred list for it on the Filters tab is empty, so it changes nothing`;
      return dir === "asc" ? say : `${label(k === "streamType" ? "stream" : null, first)} first, then the rest of your Preferred list in order`;
    };
    function plain(keys) {
      if (!keys.length) return [h("p", {}, "No sort keys: results stay in the order the sources sent them.")];
      const step = k => h("li", {}, h("b", {}, sortName(k.key)), ": ", words(k.key, k.direction));
      const more = keys.slice(4);
      return [h("ol", {className: "sg-steps"}, keys.slice(0, 4).map(step)),
        more.length ? h("details", {className: "sg-more"}, h("summary", {}, `…then ${more.length} more to settle ties`),
          h("ol", {className: "sg-steps", start: 5}, more.map(step))) : ""];
    }
    function explainText() {
      const r = sortFor(kind === "movie" ? "movies" : kind === "series" ? "series" : "anime");
      const c = F.sortCriteria || {};
      if (r.split) {
        const cachedFirst = c[r.main][0].direction !== "asc";
        return [h("p", {}, `Results are split in two: ${cachedFirst ? "cached ones (ready to play) come first, then uncached ones" : "uncached ones come first, then cached ones"}. Each part has its own order.`),
          h("p", {className: "sg-sub"}, "Cached:"), ...plain(c[r.cached] || []),
          h("p", {className: "sg-sub"}, "Uncached:"), ...plain(c[r.uncached] || [])];
      }
      return [h("p", {}, `The first key decides the order. Only when two results are equal on it does the next key count, and so on (list “${SORT_NAMES[r.main]}”).`), ...plain(c[r.main] || [])];
    }
    const VALUE = {
      resolution: x => x.resolution, quality: x => x.quality || "unknown quality", encode: x => x.encode || "unknown encode",
      visualTag: x => x.visual.join(" ") || "SDR", audioTag: x => x.audio.join(" ") || "unknown audio",
      streamType: x => STREAM_LABELS[x.type] || x.type, service: x => x.service ? (SERVICE_LABELS[x.service] || x.service) : "no service",
      cached: x => x.cached ? "cached" : x.cached === false ? "uncached" : x.service ? "unknown" : "P2P",
      size: x => gb(x.size), seeders: x => x.seeders == null ? "no seeders" : `${x.seeders} seeders`, age: x => `${x.age} days old`,
      addon: x => x.source, seadex: x => x.seadex === true ? "SeaDex best" : x.seadex === false ? "SeaDex alternative" : "not on SeaDex"};
    function row(x, i, next) {
      const svc = x.service ? `${x.cached ? "⚡" : x.cached === false ? "⏳" : "?"} ${SERVICE_LABELS[x.service] || x.service}` : "P2P";
      const tags = [x.quality, x.encode, x.visual.join(" "), x.audio.join(" ")].filter(Boolean).join(" · ");
      const meta = [svc, gb(x.size), x.seeders != null ? `${x.seeders} seeders` : null, x.pack ? "season pack" : null, x.seadex === true ? "SeaDex best" : null].filter(Boolean).join(" · ");
      const why = next && x.why ? (() => {
        const v = VALUE[x.why];
        return h("div", {className: "sg-why"}, "↑ above the next because of ", h("b", {}, sortName(x.why)),
          v ? ` (${v(x)} vs ${v(next)})` : "");
      })() : next ? h("div", {className: "sg-why"}, "= equal on every key; the order they were found decides") : null;
      return h("li", {className: x.hidden ? "hidden-row" : ""}, h("div", {className: "sg-res"}, h("b", {}, x.resolution === "?" ? "No resolution" : x.resolution), " ", tags),
        h("div", {className: "sg-meta"}, meta), why);
    }
    function draw(d) {
      const shown = d.rows.filter(x => !x.hidden), gone = d.rows.filter(x => x.hidden);
      body.replaceChildren(...explainText(),
        h("p", {className: "sg-sub"}, `Example: 8 made-up ${kind === "movie" ? "movie" : kind === "series" ? "episode" : "anime"} results, in your order`),
        shown.length ? h("ol", {className: "sg-list"}, shown.map((x, i) => row(x, i, shown[i + 1]))) : h("p", {}, "Your filters would hide all of them."),
        gone.length ? h("details", {className: "sg-gone"}, h("summary", {}, `${gone.length} hidden by your filters`),
          h("ul", {}, gone.map(x => h("li", {}, `${x.resolution} ${x.quality || ""} · ${x.cached === false ? "uncached" : STREAM_LABELS[x.type] || x.type} · ${gb(x.size)}`)))) : "",
        h("p", {className: "sg-dim"}, (pageServices().length ? "Made-up results on your own services." : "Made-up results; with no service added yet, two example ones are used.") +
          " Result limits and duplicates then trim the real list."));
    }
    drawKinds();
    return {show, later};
  })();

  return {ready, set, families, sourcesChanged: () => F && drawSources(), tvPick, qpPick, applyBuild, guideShow: () => guide.show(), loaded: () => !!F, get: () => F && structuredClone(F), MASKED};
})();
