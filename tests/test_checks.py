import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import pytest

from edit_twin_mcp import fcpxml
from evals.checks import check_captions, check_edit, kept_file_ranges
from evals.fixtures import CAPTION_FONT, make_reel, make_vlog

MAKERS = [make_reel, make_vlog]


def _words(fx):
    return [w for s in json.load(open(fx.transcript))["segments"] for w in s["words"]]


def _cut(fx, ranges, tmp_path, name="out.fcpxml"):
    """Cut file-time ranges from the fixture (single clip, offset == file time), from the end backwards."""
    tl = fcpxml.Timeline(fx.project)
    for a, b in sorted(ranges, reverse=True):
        tl.cut_ranges([[a, b]])
    return tl.save(str(tmp_path / name))


def _good_ranges(fx):
    t, ws = fx.truth, _words(fx)
    # drop the bad take, fillers, and pauses (keeping 0.15 s margins)
    return [t.retake_drop, *t.fillers, *[(a + 0.05, b - 0.05) for a, b in t.pauses]]


@pytest.mark.parametrize("maker", MAKERS)
def test_untouched_project_fails(tmp_path, maker):
    fx = maker(str(tmp_path))
    fails = "\n".join(check_edit(fx, fx.project))
    for s, _ in fx.truth.fillers:
        assert f"{s:.2f} s is still in the edit" in fails
    assert "bad take" in fails and "pause of" in fails


@pytest.mark.parametrize("maker", MAKERS)
def test_correct_edit_passes(tmp_path, maker):
    fx = maker(str(tmp_path))
    out = _cut(fx, _good_ranges(fx), tmp_path)
    assert check_edit(fx, out) == []
    assert kept_file_ranges(out, os.path.join(fx.media, "talk.mov"))[0][0] == 0.0


def test_partial_word_cut_reported(tmp_path):
    fx = make_reel(str(tmp_path))
    w = next(w for w in _words(fx) if w["w"] == "idea" and w["s"] > 4)
    out = _cut(fx, [*_good_ranges(fx), (w["s"] + 0.1, w["e"] + 0.1)], tmp_path)
    assert any("cut partway" in f and "idea" in f for f in check_edit(fx, out))


def test_scenery_cut_reported(tmp_path):
    fx = make_vlog(str(tmp_path))
    a = fx.truth.scenery[0]
    out = _cut(fx, [*_good_ranges(fx), (a + 1, a + 3)], tmp_path)
    assert any("scenery" in f for f in check_edit(fx, out))


@pytest.mark.parametrize("maker", MAKERS)
def test_modified_project_reported(tmp_path, maker):
    fx = maker(str(tmp_path))
    with open(os.path.join(fx.project, "Info.fcpxml"), "a") as fh:
        fh.write("\n")
    assert any("original project" in f for f in check_edit(fx, fx.project))


def test_captions_word_mode(tmp_path):
    fx = make_reel(str(tmp_path))
    out = _cut(fx, _good_ranges(fx), tmp_path)
    tl = fcpxml.Timeline(out)
    caps = [{"start": w[1], "end": w[2], "text": w[0]} for e in tl.map_transcript(
        os.path.join(fx.media, "talk.mov"), json.load(open(fx.transcript)), include_words=True) for w in e["words"]]
    tl.add_captions(caps, {**CAPTION_FONT, "face": "Bold", "size": 70, "color": "#ffffff"})
    ok = tl.save(str(tmp_path / "caps.fcpxml"))
    assert check_captions(fx, ok, "word") == []
    t2 = fcpxml.Timeline(ok)
    c, p = t2.caption_items()[3]
    p.remove(c)
    assert check_captions(fx, t2.save(str(tmp_path / "less.fcpxml")), "word")
    assert check_captions(fx, out, "word") == ["no captions in the edit"]
