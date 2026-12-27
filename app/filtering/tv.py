"""What each TV's own player can't play, so the filters can keep it out.

Sources, read 2026-12-20:
- LG: webOS TV developer "AV Format" pages, webostv.developer.lge.com/develop/specifications
  (video-audio-10 ... -260), and LG's note that 2020 models have no DTS. webOS 26 (read
  2026-12-21): MKV lists Dolby Digital, DD+, AAC, PCM, Opus and footnoted DTS ("Some models may
  not support ... DTS, DTS-HD, DTS:X"); no TrueHD or FLAC in any container; 4K HEVC 60 Mbps,
  4K AV1/VP9 50 Mbps. RTINGS' 2026 B6/C6/G6 reviews: no DTS passthrough, no HDR10+.
- Samsung: developer.samsung.com Smart TV media specifications, 2017-2026 video pages
  ("The DTS Audio codec is not supported on 2018 TVs" and every year since; AV1 from 2020;
  "WMV, VC-1 ... no longer supported on ... 2025 and later"; no Dolby Vision in any year).
- Hisense: FlatpanelsHD spec database (U8H 2022, U8K 2023, U7N/U8N 2024: AV1, Dolby Vision,
  HDR10+, DTS and TrueHD supported) and a community test of Stremio on VIDAA (AV1 not
  decoded, Dolby Vision fine in MKV, AAC/AC-3/E-AC-3/Opus/FLAC fine).
- Sony: Sony's supported-formats list for Android TV / Google TV (audio: AC3, DTS, AAC, FLAC,
  PCM ...; no TrueHD) and Sony's statement that 2021 models above X80J decode AV1 in apps.
- TCL: FlatpanelsHD (AV1, Dolby Vision and DTS on the higher series; budget models vary).

A value is blocked when the maker says the TV can't play it, or doesn't list it at all for
video files. Files whose tags don't say are left alone.
"""
from __future__ import annotations

DTS = ["DTS", "DTS-ES", "DTS-HD", "DTS-HD MA", "DTS:X"]
HDR = ["HDR+DV", "DV Only", "HDR Only", "HDR10+", "HDR10", "DV", "HDR", "HLG"]
CATS = ("Encodes", "VisualTags", "AudioTags")

_VISUAL_DV_FIRST = ["HDR+DV", "DV", "HDR10", "HDR10+", "HDR", "HLG", "10bit", "SDR"]
_VISUAL_10PLUS_FIRST = ["HDR10+", "HDR10", "HDR+DV", "HDR", "HLG", "10bit", "SDR"]
_VISUAL_ALL = ["HDR+DV", "DV", "HDR10+", "HDR10", "HDR", "HLG", "10bit", "SDR"]
_VISUAL_SDR = ["10bit", "SDR"]
GOOD_AUDIO = ["Atmos", "TrueHD", "DTS:X", "DTS-HD MA", "DTS-HD", "DD+", "DD", "DTS-ES", "DTS",
              "FLAC", "PCM", "AAC", "OPUS"]
GOOD_ENCODES = ["AV1", "HEVC", "AVC"]


def _p(brand, label, note, encodes=(), visual=(), audio=(), prefer_visual=_VISUAL_ALL):
    return {"brand": brand, "label": label, "note": note,
            "block": {"Encodes": list(encodes), "VisualTags": list(visual), "AudioTags": list(audio)},
            "preferVisual": [v for v in prefer_visual if v not in visual]}


PRESETS: dict[str, dict] = {
    "webos1": _p("LG webOS", "webOS 1–2 (2014–2015)",
                 "No HDR or Dolby Vision, no AV1. No TrueHD, VC-1, Opus or FLAC in video files.",
                 ["AV1", "VC-1"], HDR, ["TrueHD", "OPUS", "FLAC"], _VISUAL_SDR),
    "webos3": _p("LG webOS", "webOS 3–4.5 (2016–2019)",
                 "No AV1. No TrueHD, VC-1, Opus or FLAC in video files. Plays DTS. "
                 "HDR10+ plays as HDR10. Dolby Vision is on most 4K models, not all 2016–2017 LCDs.",
                 ["AV1", "VC-1"], (), ["TrueHD", "OPUS", "FLAC"], _VISUAL_DV_FIRST),
    "webos5": _p("LG webOS", "webOS 5–6 (2020–2021)",
                 "LG removed DTS from 2020 and 2021 models. No TrueHD, VC-1, Opus or FLAC in video files. "
                 "Plays AV1 and Dolby Vision; HDR10+ plays as HDR10.",
                 ["VC-1"], (), [*DTS, "TrueHD", "OPUS", "FLAC"], _VISUAL_DV_FIRST),
    "webos22": _p("LG webOS", "webOS 22–23 (2022–2023)",
                  "DTS is back on most models; if yours has none, pick “without DTS”. "
                  "No TrueHD, VC-1, Opus or FLAC in video files. Plays AV1 and Dolby Vision.",
                  ["VC-1"], (), ["TrueHD", "OPUS", "FLAC"], _VISUAL_DV_FIRST),
    "webos24": _p("LG webOS", "webOS 24–25 (2024–2025)",
                  "Adds Opus. DTS is on most models; if yours has none, pick “without DTS”. "
                  "No TrueHD, VC-1 or FLAC in video files.",
                  ["VC-1"], (), ["TrueHD", "FLAC"], _VISUAL_DV_FIRST),
    "webos26": _p("LG webOS", "webOS 26 (2026: B6, C6, G6 and newer)",
                  "LG's webOS 26 spec lists no TrueHD and no FLAC in video files, and marks DTS as "
                  "missing on some models; the 2026 OLEDs don't pass DTS through at all, so it is "
                  "locked out. Plays AV1, HEVC up to 4K 60 Mbps, Opus and Dolby Vision. HDR10+ plays as HDR10.",
                  ["VC-1"], (), [*DTS, "TrueHD", "FLAC"], _VISUAL_DV_FIRST),
    # the Gunnz Preferred Build's baseline (user's call, 2026-12-22: remuxes with
    # TrueHD or DTS play on LG TVs in practice, likely through a second track)
    "webos26_all": _p("LG webOS", "webOS 26, TrueHD and DTS allowed",
                      "Like webOS 26, but TrueHD and DTS stay in: remuxes carrying them often play "
                      "anyway. If one plays silent or won't start, pick plain webOS 26 instead.",
                      ["VC-1"], (), ["FLAC"], _VISUAL_DV_FIRST),
    "webos_nodts": _p("LG webOS", "webOS 23 and newer, models without DTS",
                      "For the LG models that LG lists without DTS. No TrueHD, VC-1, Opus or FLAC.",
                      ["VC-1"], (), [*DTS, "TrueHD", "OPUS", "FLAC"], _VISUAL_DV_FIRST),
    "tizen3": _p("Samsung Tizen", "Tizen 2.3–3.0 (2015–2017)",
                 "Plays DTS. No Dolby Vision, AV1, TrueHD, Opus or FLAC. A file with Dolby Vision "
                 "and HDR10 plays as HDR10.",
                 ["AV1"], ["DV Only"], ["TrueHD", "OPUS", "FLAC"], _VISUAL_10PLUS_FIRST),
    "tizen4": _p("Samsung Tizen", "Tizen 4.0–5.0 (2018–2019)",
                 "No DTS (Samsung removed it in 2018), no Dolby Vision, AV1, TrueHD or FLAC.",
                 ["AV1"], ["DV Only"], [*DTS, "TrueHD", "FLAC"], _VISUAL_10PLUS_FIRST),
    "tizen55": _p("Samsung Tizen", "Tizen 5.5–8.0 (2020–2024)",
                  "Plays AV1. No DTS, Dolby Vision, TrueHD or FLAC. HDR10+ first.",
                  (), ["DV Only"], [*DTS, "TrueHD", "FLAC"], _VISUAL_10PLUS_FIRST),
    "tizen9": _p("Samsung Tizen", "Tizen 9.0 and newer (2025–)",
                 "Samsung dropped VC-1 in 2025. No DTS, Dolby Vision, TrueHD or FLAC. HDR10+ first.",
                 ["VC-1"], ["DV Only"], [*DTS, "TrueHD", "FLAC"], _VISUAL_10PLUS_FIRST),
    "hisense_vidaa": _p("Hisense", "Hisense VIDAA (Stremio for VIDAA)",
                        "The VIDAA app plays through the TV's browser: no AV1, DTS or TrueHD. "
                        "Dolby Vision, HDR10+, Opus and FLAC are fine.",
                        ["AV1"], (), [*DTS, "TrueHD"]),
    "hisense_gtv": _p("Hisense", "Hisense Google TV, U7/U8 and up (2022–)",
                      "Plays every format here: AV1, Dolby Vision, HDR10+, DTS:X and TrueHD."),
    "hisense_gtv_basic": _p("Hisense", "Hisense Google / Android TV, A-series and older",
                            "AV1 isn't listed for these models. TrueHD isn't either.",
                            ["AV1"], (), ["TrueHD"]),
    "sony_gtv": _p("Sony", "Sony Bravia Google TV, X85J and up (2021–)",
                   "Plays AV1 and Dolby Vision; HDR10+ plays as HDR10. Sony doesn't list TrueHD.",
                   (), (), ["TrueHD"], _VISUAL_DV_FIRST),
    "sony_atv": _p("Sony", "Sony Bravia Android TV (2015–2020) and X80J or lower",
                   "No AV1. Sony doesn't list TrueHD. Dolby Vision only from 2018 models up.",
                   ["AV1"], (), ["TrueHD"], _VISUAL_DV_FIRST),
    "tcl_gtv": _p("TCL", "TCL Google TV, QM7/QM8/C8 and up (2023–)",
                  "Plays AV1, Dolby Vision, HDR10+ and DTS. TrueHD isn't listed for these models.",
                  (), (), ["TrueHD"]),
    "tcl_gtv_basic": _p("TCL", "TCL Google / Android TV, 4-, 5-, 6-series and S/Q-class",
                        "AV1 isn't listed for these models. TrueHD isn't either. Most play Dolby Vision.",
                        ["AV1"], (), ["TrueHD"]),
}


def blocked(preset: str | None) -> dict[str, list[str]]:
    p = PRESETS.get(preset or "")
    return {c: v for c, v in p["block"].items() if v} if p else {}


def public() -> dict:
    """The list the page draws, with what each one sets."""
    return {k: {**p, "preferEncodes": [e for e in GOOD_ENCODES if e not in p["block"]["Encodes"]],
                "preferAudio": [a for a in GOOD_AUDIO if a not in p["block"]["AudioTags"]]}
            for k, p in PRESETS.items()}
