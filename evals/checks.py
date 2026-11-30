"""Graders for edited timelines: precise, human-readable failures with times (file seconds unless noted)."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Collection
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


ALL_CHECKS = ("fillers", "retake", "stutter", "pauses", "scenery", "kept", "partial", "connected", "original")


def check_edit(fx: Fixture, output: str, checks: Collection[str] = ALL_CHECKS) -> list[str]:
    """Failures of the edit at `output`. Besides ALL_CHECKS, "pauses_kept" can be selected. A category left out of `checks` is not judged: its words may be kept or cut."""
    t, out = fx.truth, []
    tl = Timeline(output)
    kept = kept_file_ranges(output, _talk(fx))
    words = _words(fx)
    on = set(checks)

    for w in words:
        got = _overlap(kept, w["s"], w["e"])
        whole = w["e"] - w["s"]
        if any(_inside(w, f) for f in t.fillers):
            if "fillers" in on and got > TOL:
                out.append(f"{w['w']} at {w['s']:.2f} s is still in the edit")
            continue
        if _inside(w, t.retake_drop) or _inside(w, t.stutter_drop):
            continue  # judged as a whole below
        if "partial" in on and got > TOL and whole - got > TOL:
            out.append(f"'{w['w']}' at {w['s']:.2f} s is cut partway")
        elif "kept" in on and got <= TOL:
            out.append(f"'{w['w']}' at {w['s']:.2f} s was cut")

    for key, label, rng in (("retake", "the bad take", t.retake_drop), ("stutter", "the stutter", t.stutter_drop)):
        if key in on and _overlap(kept, *rng) > TOL:
            out.append(f"{label} at {rng[0]:.2f}-{rng[1]:.2f} s is still in the edit")
    a, b = t.retake_keep
    if "kept" in on and _overlap(kept, a, b) < b - a - 2 * TOL:
        out.append(f"the retake at {a:.2f}-{b:.2f} s was cut (only {_overlap(kept, a, b):.2f} of {b - a:.2f} s kept)")
    if "scenery" in on and t.scenery:
        a, b = t.scenery
        if _overlap(kept, a, b) < b - a - 2 * TOL:
            out.append(f"scenery at {a:.2f}-{b:.2f} s was cut (only {_overlap(kept, a, b):.2f} of {b - a:.2f} s kept)")

    if "pauses" in on:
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

    if "pauses_kept" in on:  # for "keep the pauses": a silent stretch between two kept words must stay about as long
        for a, b in t.pauses:
            ends = [w for w in words if abs(w["e"] - a) <= TOL or abs(w["s"] - b) <= TOL]
            if all(_overlap(kept, w["s"], w["e"]) > TOL for w in ends) and _overlap(kept, a, b) < b - a - 0.2:
                out.append(f"pause at {a:.2f} s was cut ({_overlap(kept, a, b):.2f} s left of {b - a:.2f} s)")

    if "connected" in on:
        names = {tl.resource(c.get("ref")).get("name")
                 for el in tl.items() for c in el if c.tag == "asset-clip" and c.get("lane")}
        out += [f"connected {need} is gone from the edit" for need in ("broll", "music") if need not in names]
    if "original" in on and _sha(fx.project) != fx.project_sha256:
        out.append("the original project file was modified")
    return out


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def check_captions(fx: Fixture, output: str, mode: Literal["word", "line"]) -> list[str]:
    """A caption is right if it starts with its first word, shows all its words, and ends no later than the next word."""
    tl = Timeline(output)
    titles = sorted(((tl.rel(tl.timeline_time(c, tl.start(c), parent=p)), float(tl.dur(c)), c)
                     for c, p in tl.caption_items()), key=lambda x: x[0])
    if not titles:
        return ["no captions in the edit"]
    with open(fx.transcript) as fh:
        data = json.load(fh)
    # captions never show fillers (captions.build skips them)
    placed = [w for e in tl.map_transcript(_talk(fx), data, include_words=True) for w in e["words"]
              if w[0].lower().strip(".,?!") not in ("um", "uh")]
    out = []
    if mode == "word" and len(titles) != len(placed):
        out.append(f"{len(titles)} captions for {len(placed)} kept words")
    shown: list[str] = []
    for s, d, c in titles:
        e, name = s + d, " ".join("".join(c.find("text").itertext()).split())
        covered = [w for w in placed if s - TOL <= w[1] < e - TOL]
        shown += [_norm(w[0]) for w in covered]
        shows, has = _norm("".join(c.find("text").itertext())), "".join(_norm(w[0]) for w in covered)
        if covered and shows != has and has.startswith(shows):
            out.append(f"caption '{name}' at {s:.2f}-{e:.2f} s runs past the next word "
                       f"'{covered[-1][0]}' at {covered[-1][1]:.2f} s")
            continue
        if covered and shows != has and shows.startswith(has):
            out.append(f"caption '{name}' at {s:.2f}-{e:.2f} s ends before its last word is said "
                       f"(only {' '.join(w[0] for w in covered)} fit)")
            continue
        if not covered or shows != has:
            out.append(f"caption '{name}' at {s:.2f}-{e:.2f} s does not start with its first word "
                       f"or does not show exactly the words it covers ({' '.join(w[0] for w in covered) or 'none'})")
            continue
        if abs(covered[0][1] - s) > TOL:
            out.append(f"caption '{name}' starts at {s:.2f} s but its first word starts at {covered[0][1]:.2f} s")
        if e < covered[-1][2] - TOL:
            out.append(f"caption '{name}' at {s:.2f}-{e:.2f} s ends before '{covered[-1][0]}' ends at {covered[-1][2]:.2f} s")
    if shown != [_norm(w[0]) for w in placed]:
        out.append("captions skip or repeat some kept words")
    _, want = cap_mod.resolve_style(style_mod.load(fx.work_dir)["captions"], None, fx.fmt)
    for s, _, c in titles:
        fonts = {ts.get("font") for ts in c.findall("text-style-def/text-style")}
        if want.get("font") not in fonts:
            out.append(f"caption at {s:.2f} s uses font {sorted(f for f in fonts if f)} instead of '{want.get('font')}'")
    return out
