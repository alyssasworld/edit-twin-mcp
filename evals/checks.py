"""Graders for edited timelines: precise, human-readable failures with times (file seconds unless noted)."""

from __future__ import annotations

import hashlib
import json
import os
from typing import Literal

from edit_twin_mcp import captions as cap_mod
from edit_twin_mcp import style as style_mod
from edit_twin_mcp.fcpxml import Timeline
from edit_twin_mcp.learn import kept_source

from .fixtures import Fixture

TOL = 0.05  # about one frame


def _real(p: str) -> str:
    return os.path.realpath(p)


def kept_file_ranges(output: str, media: str) -> list[tuple[float, float]]:
    """File-time ranges of the `media` file still in the primary storyline."""
    return next((v for k, v in kept_source(Timeline(output)).items() if _real(k) == _real(media)), [])


def _overlap(ranges: list[tuple[float, float]], a: float, b: float) -> float:
    return sum(max(0.0, min(b, y) - max(a, x)) for x, y in ranges)


def _talk(fx: Fixture) -> str:
    return os.path.join(fx.media, "talk.mov")


def _words(fx: Fixture) -> list[dict]:
    with open(fx.transcript) as fh:
        return [w for s in json.load(fh)["segments"] for w in s["words"]]


def _sha(project: str) -> str:
    p = os.path.join(project, "Info.fcpxml") if os.path.isdir(project) else project
    with open(p, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _inside(w: dict, rng: tuple[float, float]) -> bool:
    return rng[0] - TOL <= w["s"] and w["e"] <= rng[1] + TOL


def check_edit(fx: Fixture, output: str) -> list[str]:
    t, out = fx.truth, []
    tl = Timeline(output)
    kept = kept_file_ranges(output, _talk(fx))
    words = _words(fx)

    for w in words:
        got = _overlap(kept, w["s"], w["e"])
        if any(_inside(w, f) for f in t.fillers):
            if got > TOL:
                out.append(f"{w['w']} at {w['s']:.2f} s is still in the edit")
        elif not _inside(w, t.retake_drop):  # retake words are judged as a whole below
            if got > TOL and (w["e"] - w["s"]) - got > TOL:
                out.append(f"'{w['w']}' at {w['s']:.2f} s is cut partway")

    a, b = t.retake_drop
    if _overlap(kept, a, b) > TOL:
        out.append(f"the bad take at {a:.2f}-{b:.2f} s is still in the edit")
    a, b = t.retake_keep
    if _overlap(kept, a, b) < b - a - 2 * TOL:
        out.append(f"the retake at {a:.2f}-{b:.2f} s was cut (only {_overlap(kept, a, b):.2f} of {b - a:.2f} s kept)")
    if t.scenery:
        a, b = t.scenery
        if _overlap(kept, a, b) < b - a - 2 * TOL:
            out.append(f"scenery at {a:.2f}-{b:.2f} s was cut (only {_overlap(kept, a, b):.2f} of {b - a:.2f} s kept)")

    # tag each word with its index so a placed word can be traced back to file time
    tagged = [{**w, "w": str(i)} for i, w in enumerate(words)]
    placed = [w for e in tl.map_transcript(_talk(fx), {"segments": [{"start": 0, "end": 0, "text": "", "words": tagged}]},
                                           include_words=True) for w in e["words"]]
    for p, n in zip(placed, placed[1:]):
        wp, wn = words[int(p[0])], words[int(n[0])]
        gap = n[1] - p[2]
        over_scenery = t.scenery and wp["e"] <= t.scenery[0] + TOL and wn["s"] >= t.scenery[1] - TOL
        if gap > t.max_pause + 1e-6 and not over_scenery:
            out.append(f"pause of {gap:.2f} s at {p[2]:.2f} s on the timeline (between '{wp['w']}' at {wp['s']:.2f} s "
                       f"and '{wn['w']}' at {wn['s']:.2f} s) is longer than {t.max_pause:.2f} s")

    names = {tl.resource(c.get("ref")).get("name")
             for el in tl.items() for c in el if c.tag == "asset-clip" and c.get("lane")}
    for need in ("broll", "music"):
        if need not in names:
            out.append(f"connected {need} is gone from the edit")
    if _sha(fx.project) != fx.project_sha256:
        out.append("the original project file was modified")
    return out


def check_captions(fx: Fixture, output: str, mode: Literal["word", "line"]) -> list[str]:
    tl = Timeline(output)
    titles = [(tl.rel(tl.timeline_time(c, tl.start(c), parent=p)), float(tl.dur(c)), c) for c, p in tl.caption_items()]
    if not titles:
        return ["no captions in the edit"]
    titles.sort(key=lambda x: x[0])
    out = []
    with open(fx.transcript) as fh:
        data = json.load(fh)
    placed = [w for e in tl.map_transcript(_talk(fx), data, include_words=True) for w in e["words"]]

    runs = _runs(tl)

    if mode == "word" and len(titles) != len(placed):
        out.append(f"{len(titles)} captions for {len(placed)} kept words")
    for i, (s, d, c) in enumerate(titles):
        e = s + d
        if not any(r0 - TOL <= s and e <= r1 + TOL for r0, r1 in runs):
            out.append(f"caption '{c.get('name')}' at {s:.2f}-{e:.2f} s runs across a cut")
        spans = [w for w in placed if s - TOL <= w[1] and w[2] <= e + TOL]
        if not spans:
            out.append(f"caption '{c.get('name')}' at {s:.2f}-{e:.2f} s covers none of its words")
        elif mode == "word" and i < len(placed) and abs(placed[i][1] - s) > TOL:
            out.append(f"caption '{c.get('name')}' starts at {s:.2f} s but the word starts at {placed[i][1]:.2f} s")
    _, want = cap_mod.resolve_style(style_mod.load(fx.work_dir)["captions"], None, fx.fmt)
    for s, _, c in titles:
        fonts = {ts.get("font") for ts in c.findall("text-style-def/text-style")}
        if want.get("font") not in fonts:
            out.append(f"caption at {s:.2f} s uses font {sorted(f for f in fonts if f)} instead of '{want.get('font')}'")
    return out


def _runs(tl: Timeline) -> list[tuple[float, float]]:
    """Timeline stretches with no cut inside (clips contiguous in file time are joined)."""
    runs: list[list[float]] = []
    prev = None
    for el in tl.items():
        if el.tag != "asset-clip":
            continue
        a, b = float(tl.off(el) - tl.origin), float(tl.off(el) + tl.dur(el) - tl.origin)
        f = float(tl.start(el) + tl.dur(el))
        if runs and prev is not None and abs(float(tl.start(el)) - prev) < 1e-3:
            runs[-1][1] = b
        else:
            runs.append([a, b])
        prev = f
    return [(a, b) for a, b in runs]
