"""Generated reel and vlog fixtures (media, FCPXML project, stub transcript, style) with ground truth.

Shared by the scripted check and the Claude-driven eval. All times are file-time seconds.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
from dataclasses import dataclass, field
from typing import Literal

from edit_twin_mcp import style

CAPTION_FONT = {"font": "Helvetica Neue"}


@dataclass
class Truth:
    fillers: list[tuple[float, float]]
    retake_drop: tuple[float, float]
    retake_keep: tuple[float, float]
    scenery: tuple[float, float] | None
    max_pause: float  # saved min_silence for this format + 0.05 tolerance
    pauses: list[tuple[float, float]] = field(default_factory=list)  # silent stretches in the audio
    stutter_drop: tuple[float, float] = (0.0, 0.0)  # the first "to new" of the stutter


@dataclass
class Fixture:
    name: str
    project: str
    media: str
    transcript: str
    work_dir: str
    truth: Truth
    fmt: Literal["short", "long"]
    project_sha256: str


# (start, end, text); the first two are the bad take and its retake, "um"/"uh" are fillers
_TAKES = [
    (0.1, 2.9, "So the main idea is kind of"),
    (4.3, 7.9, "So the main idea is pretty simple"),
    (9.3, 13.5, "it opens the door um to new to new tech"),
    (14.9, 19.0, "and uh that is why you should try it"),
    (19.2, 23.0, "Follow um for part two"),
    (23.2, 27.9, "and thanks for watching this one"),
]
_PAUSE_AFTER = [0, 1, 2]  # indexes of the takes followed by a long silence
_VLOG_TAKES = [
    (0.1, 3.3, "So the main idea is kind of"),
    (4.7, 8.7, "So the main idea is pretty simple"),
    (10.1, 15.0, "it opens the door um to new to new tech"),
    (21.2, 26.0, "and uh that is why you should try it"),
    (27.4, 32.0, "Follow um for part two"),
    (32.2, 38.0, "now let me show you how it works in practice"),
    (38.2, 46.0, "first you open the project and look at the timeline"),
    (46.2, 55.0, "then you tell it what to cut and it does the rest"),
    (55.2, 59.9, "thanks for watching and see you tomorrow"),
]
_VLOG_PAUSE_AFTER = [0, 1, 3]
_SCENERY = (15.1, 21.1)
_LONG_SILENCE = {"threshold_db": -32.0, "min_silence": 0.6, "keep_after_speech": 0.15, "keep_before_speech": 0.2}


def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def _seg(a: float, b: float, text: str) -> dict:
    ws = text.split()
    step = (b - a) / len(ws)
    return {"start": a, "end": b, "text": text,
            "words": [{"w": w, "s": round(a + i * step, 2), "e": round(a + (i + 1) * step - 0.05, 2), "p": 0.95}
                      for i, w in enumerate(ws)]}


def _word_ranges(segs: list[dict], words: set[str]) -> list[tuple[float, float]]:
    return [(w["s"], w["e"]) for s in segs for w in s["words"] if w["w"] in words]


_PROJECT = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>

<fcpxml version="1.13">
    <resources>
        <format id="r1" name="FFVideoFormat{w}x{h}p25" frameDuration="100/2500s" width="{w}" height="{h}" colorSpace="1-1-1 (Rec. 709)"/>
        <asset id="r2" name="talk" uid="0123456789ABCDEF0123456789ABCDEF" start="0s" duration="{dur}s" hasVideo="1" format="r1" hasAudio="1" videoSources="1" audioSources="1" audioChannels="2" audioRate="48000">
            <media-rep kind="original-media" src="file://{talk}"/>
        </asset>
        <asset id="r3" name="broll" uid="1123456789ABCDEF0123456789ABCDEF" start="0s" duration="6s" hasVideo="1" format="r1" videoSources="1">
            <media-rep kind="original-media" src="file://{broll}"/>
        </asset>
        <asset id="r4" name="music" uid="2123456789ABCDEF0123456789ABCDEF" start="0s" duration="{dur}s" hasAudio="1" audioSources="1" audioChannels="2" audioRate="48000">
            <media-rep kind="original-media" src="file://{music}"/>
        </asset>
    </resources>
    <library>
        <event name="Eval event">
            <project name="{name}">
                <sequence format="r1" duration="{dur}s" tcStart="0s" tcFormat="NDF" audioLayout="stereo" audioRate="48k">
                    <spine>
                        <asset-clip ref="r2" offset="0s" name="talk" duration="{dur}s" tcFormat="NDF" audioRole="dialogue">
                            <asset-clip ref="r3" lane="1" offset="{broll_at}s" name="broll" duration="6s" tcFormat="NDF"/>
                            <asset-clip ref="r4" lane="-1" offset="0s" name="music" duration="{dur}s" tcFormat="NDF" audioRole="music"/>
                        </asset-clip>
                    </spine>
                </sequence>
            </project>
        </event>
    </library>
</fcpxml>
"""


def _make(root: str, name: str, project_name: str, w: int, h: int, dur: int, takes: list, pause_after: list,
          scenery: tuple | None, fmt: str, caption: dict, silence_long: dict | None, min_silence: float,
          broll_at: int) -> Fixture:
    base = os.path.abspath(os.path.join(root, name))
    media_dir, work = os.path.join(base, "media"), os.path.join(base, "work")
    os.makedirs(media_dir, exist_ok=True)
    os.makedirs(work, exist_ok=True)

    segs = [_seg(*t) for t in takes]
    # speech = a tone from each take's first word start to its last word end, silent elsewhere;
    # scenery = a quieter tone (ambience, above the -32 dB pause threshold)
    talking = "+".join(f"between(t,{s['words'][0]['s']},{s['words'][-1]['e']})" for s in segs)
    gain = f"if({talking},1,0)" if not scenery else f"if({talking},1,if(between(t,{scenery[0]},{scenery[1]}),0.3,0))"
    pauses = [(segs[i]["words"][-1]["e"], segs[i + 1]["words"][0]["s"]) for i in pause_after]
    talk = os.path.join(media_dir, "talk.mov")
    _ffmpeg("-f", "lavfi", "-i", f"testsrc2=s={w}x{h}:r=25:d={dur}", "-f", "lavfi", "-i", f"sine=f=330:r=48000:d={dur}",
            "-af", f"volume='{gain}':eval=frame,aformat=channel_layouts=stereo",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", talk)
    broll = os.path.join(media_dir, "broll.mp4")
    _ffmpeg("-f", "lavfi", "-i", f"smptebars=s={w}x{h}:r=25:d=6", "-c:v", "libx264", "-preset", "ultrafast",
            "-pix_fmt", "yuv420p", broll)
    music = os.path.join(media_dir, "music.m4a")
    _ffmpeg("-f", "lavfi", "-i", f"sine=f=220:r=48000:d={dur}", "-ac", "2", "-c:a", "aac", music)

    project = os.path.join(base, f"{project_name}.fcpxmld")
    os.makedirs(project, exist_ok=True)
    xml = _PROJECT.format(w=w, h=h, dur=dur, talk=talk, broll=broll, music=music, name=project_name, broll_at=broll_at)
    with open(os.path.join(project, "Info.fcpxml"), "w") as fh:
        fh.write(xml)

    transcript = os.path.join(base, "transcript.json")
    with open(transcript, "w") as fh:
        json.dump({"engine": "stub", "file": talk, "segments": segs}, fh)

    st = copy.deepcopy(style.DEFAULT_STYLE)
    st["silence_long"] = silence_long
    cname = f"eval {fmt}"
    st["captions"]["styles"][cname] = caption
    st["captions"]["default"][fmt] = cname
    style.save(work, st)

    stutter = [w for w in segs[2]["words"] if w["w"] in ("to", "new")][:2]
    truth = Truth(fillers=_word_ranges(segs, {"um", "uh"}),
                  retake_drop=(segs[0]["start"], segs[0]["end"]), retake_keep=(segs[1]["start"], segs[1]["end"]),
                  scenery=scenery, max_pause=round(min_silence + 0.05, 2), pauses=pauses,
                  stutter_drop=(stutter[0]["s"], stutter[1]["e"]))
    with open(os.path.join(project, "Info.fcpxml"), "rb") as fh:
        sha = hashlib.sha256(fh.read()).hexdigest()
    return Fixture(name, project, media_dir, transcript, work, truth, fmt, sha)  # type: ignore[arg-type]


def make_reel(root: str) -> Fixture:
    cap = {"mode": "word", **CAPTION_FONT, "face": "Bold", "size_ratio": 0.0641, "color": "#ffffff",
           "position": "upper", "case": "as_spoken", "punctuation": "strip", "max_words": 1}
    return _make(root, "reel", "My reel", 1080, 1920, 28, _TAKES, _PAUSE_AFTER, None, "short", cap,
                 silence_long=_LONG_SILENCE, min_silence=style.DEFAULT_STYLE["silence"]["min_silence"], broll_at=10)


def make_vlog(root: str) -> Fixture:
    cap = {"mode": "line", **CAPTION_FONT, "face": "Medium", "size_ratio": 0.045, "color": "#ffffff",
           "position": "bottom", "case": "as_spoken", "punctuation": "keep", "max_lines": 1, "max_width": 0.8,
           "max_chars": 42, "shadow": True}
    return _make(root, "vlog", "Day 1 vlog", 1920, 1080, 60, _VLOG_TAKES, _VLOG_PAUSE_AFTER, _SCENERY, "long", cap,
                 silence_long=_LONG_SILENCE, min_silence=_LONG_SILENCE["min_silence"], broll_at=30)


def env_for(fx: Fixture) -> dict[str, str]:
    return {"EDIT_TWIN_DIR": fx.work_dir, "EDIT_TWIN_STUB_TRANSCRIPT": fx.transcript, "EDIT_TWIN_ASR": "whisper"}
