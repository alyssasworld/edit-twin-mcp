import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import pytest

from edit_twin_mcp import fcpxml, style
from evals.fixtures import env_for, make_reel, make_vlog


def _inside(rng, words):
    return [w for w in words if w["s"] <= rng[0] + 0.01 and rng[1] <= w["e"] + 0.01]


@pytest.mark.parametrize("maker", [make_reel, make_vlog])
def test_fixtures_are_consistent(tmp_path, maker):
    fx = maker(str(tmp_path))
    for p in (fx.project, fx.media, fx.transcript, fx.work_dir):
        assert os.path.exists(p)
    t = fx.truth
    segs = json.load(open(fx.transcript))["segments"]
    words = [w for s in segs for w in s["words"]]
    assert len(t.fillers) == 3
    for f in t.fillers:
        assert [w["w"] for w in _inside(f, words)] and _inside(f, words)[0]["w"] in ("um", "uh")
    for rng, text in ((t.retake_drop, "So the main idea is kind of"), (t.retake_keep, "So the main idea is pretty simple")):
        seg = [s for s in segs if (s["start"], s["end"]) == tuple(rng)]
        assert seg and seg[0]["text"] == text
    assert len(t.pauses) == 3 and all(b - a >= 1 for a, b in t.pauses)
    for a, b in t.pauses + ([t.scenery] if t.scenery else []):
        assert not [w for w in words if w["s"] < b and w["e"] > a]
    assert (t.scenery is not None) == (fx.fmt == "long")
    assert style.load(fx.work_dir)["silence_long"] is not None
    assert env_for(fx)["EDIT_TWIN_ASR"] == "whisper"
    # the project opens and the stub's file path matches its clips
    tl = fcpxml.Timeline(fx.project)
    assert tl.map_transcript(json.load(open(fx.transcript))["file"], json.load(open(fx.transcript)))


@pytest.mark.parametrize("maker", [make_reel, make_vlog])
def test_audio_truth(tmp_path, maker):
    from edit_twin_mcp import media

    fx = maker(str(tmp_path))
    found = media.detect_silence(os.path.join(fx.media, "talk.mov"), -32, 0.4)
    for a, b in fx.truth.pauses:
        assert any(s <= a + 0.1 and e >= b - 0.1 for s, e in found), (a, b, found)
    if fx.truth.scenery:
        a, b = fx.truth.scenery
        assert not [1 for s, e in found if s < b and e > a], found
