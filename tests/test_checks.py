import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import pytest

from edit_twin_mcp import captions, fcpxml, style
from evals.checks import ALL_CHECKS, check_captions, check_edit, kept_file_ranges
from evals.fixtures import make_reel, make_vlog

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
    # drop the bad take, stutter, fillers, and pauses (keeping 0.15 s margins)
    return [t.retake_drop, t.stutter_drop, *t.fillers, *[(a + 0.05, b - 0.05) for a, b in t.pauses]]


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


def _realistic_edit(fx, tmp_path):
    """Cut fillers, retake and stutter, then pauses the way remove_silences does (saved settings)."""
    t = fx.truth
    tl = fcpxml.Timeline(fx.project)
    for a, b in sorted([t.retake_drop, t.stutter_drop, *t.fillers], reverse=True):
        tl.cut_ranges([[a, b]])
    st = style.load(fx.work_dir)
    args = {k: {**st["silence"], **(st["silence_long"] or {} if fx.fmt == "long" else {})}[k]
            for k in ("threshold_db", "min_silence", "keep_after_speech", "keep_before_speech")}
    ranges, _ = tl.silence_ranges(**args)
    tl.cut_ranges(ranges)
    return tl.save(str(tmp_path / "edit.fcpxml"))


def _caption(fx, edit, tmp_path, name="caps.fcpxml"):
    """Add captions through the same builder the server's add_captions uses."""
    tl = fcpxml.Timeline(edit)
    _, s = captions.resolve_style(style.load(fx.work_dir)["captions"], None, fx.fmt)
    w, h = tl.frame_size()
    s = captions.concrete(s, w, h)
    s["line_height"] = captions.line_height(s)
    words = [w for e in tl.map_transcript(os.path.join(fx.media, "talk.mov"), json.load(open(fx.transcript)),
                                          include_words=True) for w in e["words"]]
    tl.add_captions(captions.build(words, s, captions.title_width(w, h), float(tl.duration())), s)
    return tl.save(str(tmp_path / name))


@pytest.mark.parametrize("maker", MAKERS)
def test_silence_cut_has_no_pause_failures(tmp_path, maker):
    fx = maker(str(tmp_path))
    out = _realistic_edit(fx, tmp_path)
    assert check_edit(fx, out) == []


@pytest.mark.parametrize("maker,mode", [(make_reel, "word"), (make_vlog, "line")])
def test_captions_from_real_builder(tmp_path, maker, mode):
    fx = maker(str(tmp_path))
    ok = _caption(fx, _realistic_edit(fx, tmp_path), tmp_path)
    assert check_captions(fx, ok, mode) == []
    assert check_captions(fx, _realistic_edit(fx, tmp_path), mode) == ["no captions in the edit"]


def test_caption_word_mode_negatives(tmp_path):
    fx = make_reel(str(tmp_path))
    ok = _caption(fx, _realistic_edit(fx, tmp_path), tmp_path)
    tl = fcpxml.Timeline(ok)
    c, p = tl.caption_items()[3]
    p.remove(c)
    assert any("captions for" in f for f in check_captions(fx, tl.save(str(tmp_path / "less.fcpxml")), "word"))
    tl = fcpxml.Timeline(ok)
    tl.caption_items()[3][0].set("duration", "3s")
    assert any("runs past the next word" in f for f in check_captions(fx, tl.save(str(tmp_path / "long.fcpxml")), "word"))


def test_caption_line_mode_negative(tmp_path):
    fx = make_vlog(str(tmp_path))
    ok = _caption(fx, _realistic_edit(fx, tmp_path), tmp_path)
    tl = fcpxml.Timeline(ok)
    tl.caption_items()[2][0].set("duration", "3/2s")
    assert any("ends before" in f for f in check_captions(fx, tl.save(str(tmp_path / "short.fcpxml")), "line"))


def test_check_selection(tmp_path):
    fx = make_reel(str(tmp_path))
    out = _cut(fx, [fx.truth.retake_drop], tmp_path)
    assert check_edit(fx, out, checks=("retake", "kept", "partial", "original")) == []
    fails = check_edit(fx, out, checks=ALL_CHECKS)
    assert any("is still in the edit" in f for f in fails)


def test_deleted_take_reported(tmp_path):
    fx = make_reel(str(tmp_path))
    a, b = fx.truth.retake_keep
    out = _cut(fx, [*_good_ranges(fx), (a - 0.05, b)], tmp_path)
    assert any("was cut" in f for f in check_edit(fx, out))


@pytest.mark.parametrize("maker", MAKERS)
def test_pauses_kept_check(tmp_path, maker):
    fx = maker(str(tmp_path))
    only_fillers = _cut(fx, fx.truth.fillers, tmp_path, "fillers.fcpxml")
    assert check_edit(fx, only_fillers, ("pauses_kept",)) == []
    a, b = fx.truth.pauses[0]
    silence_cut = _cut(fx, [*fx.truth.fillers, (a + 0.05, b - 0.05)], tmp_path, "cut.fcpxml")
    assert any(f.startswith(f"pause at {a:.2f} s was cut") for f in check_edit(fx, silence_cut, ("pauses_kept",)))
