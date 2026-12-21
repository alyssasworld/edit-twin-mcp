"""Caption timing and line breaking, without a timeline or speech model.

    pytest -q tests/test_captions.py
"""

from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from edit_twin_mcp import captions  # noqa: E402
from edit_twin_mcp.fcpxml import _fcp_color_to_hex  # noqa: E402


def words(text: str, start: float = 0.0, step: float = 0.3, pause_after: dict | None = None) -> list[list]:
    out, t = [], start
    for i, w in enumerate(text.split()):
        out.append([w, round(t, 3), round(t + step - 0.05, 3)])
        t += step + (pause_after or {}).get(i, 0)
    return out


# A font name that's never installed, so widths use the estimate on any machine
WORD = {**captions.BUILTIN_STYLES["one_word"], "font": "Not Installed Font", "size": 100}
LINE = {**captions.BUILTIN_STYLES["subtitle"], "font": "Not Installed Font", "size": 50}


def no_overlaps(caps):
    return all(a["end"] <= b["start"] for a, b in zip(caps, caps[1:]))


def test_one_word_at_a_time_holds_until_next_word():
    caps = captions.build(words("this is my, um, first look!"), WORD, 1080, 10)
    assert [c["text"] for c in caps] == ["this", "is", "my", "first", "look"]
    assert caps[0]["end"] == caps[1]["start"]          # no flicker between words
    assert caps[2]["end"] == caps[3]["start"]          # held over the skipped "um"
    assert caps[-1]["end"] < 10 and no_overlaps(caps)


def test_word_mode_lets_go_after_a_pause_and_groups_words():
    ws = words("hello there friend", pause_after={0: 2.0})
    caps = captions.build(ws, WORD, 1080, 10)
    assert caps[0]["end"] < ws[1][1] - 1                # doesn't sit on screen through the pause
    caps = captions.build(words("one two three four five"), {**WORD, "max_words": 2}, 1080, 10)
    assert [c["text"] for c in caps] == ["one two", "three four", "five"]


def test_case_and_punctuation():
    caps = captions.build(words("Black cat - Gorg!"), {**WORD, "case": "lower"}, 1080, 10)
    assert [c["text"] for c in caps] == ["black", "cat", "gorg"]
    caps = captions.build(words("Black cat - Gorg!"), {**LINE, "case": "upper"}, 1920, 10)
    assert caps[0]["text"] == "BLACK CAT - GORG!"


def test_lines_fit_the_frame_and_break_at_sentences_and_pauses():
    text = ("so this is my first look at the new phone. and honestly the camera bump is huge "
            "like way bigger than last year and I kind of love it")
    ws = words(text, pause_after={16: 1.5})   # a pause after "huge"
    caps = captions.build(ws, LINE, 1920, 60)
    assert caps[0]["text"] == "so this is my first look at the new phone."
    assert all(len(c["text"]) <= 42 for c in caps)
    m = captions.Measure(LINE)
    assert all(m(c["text"]) <= 0.8 * 1920 for c in caps)
    assert any(c["text"].startswith("and I") for c in caps)   # breaks before "and", not "I kind / of"
    assert no_overlaps(caps)
    narrow = captions.build(ws, LINE, 720, 60)
    assert len(narrow) > len(caps)


def test_two_lines_only_when_one_doesnt_fit():
    ws = words("a short one. then a much longer sentence that will not fit on a single line at all")
    caps = captions.build(ws, {**LINE, "max_lines": 2}, 1920, 60)
    assert "\n" not in caps[0]["text"]
    assert any("\n" in c["text"] for c in caps[1:])


def test_fixes_keep_punctuation():
    fixed = captions.apply_fixes([["Gorge!", 0, 1], ["ok", 1, 2]], {"gorge": "gorg"})
    assert fixed[0][0] == "gorg!" and fixed[1][0] == "ok"


def test_styles_resolve_and_scale():
    saved = {"styles": {"reel words": {**WORD}}, "default": {"short": "reel words", "long": None}}
    assert captions.resolve_style(saved, None, "short")[0] == "reel words"
    assert captions.resolve_style(saved, None, "long")[0] == "subtitle"
    assert captions.resolve_style(saved, "reel", "long")[0] == "reel words"
    s = captions.concrete(captions.BUILTIN_STYLES["subtitle"], 3840, 2160)
    assert s["size"] == round(0.045 * 1080, 1) and s["y"] < 0


def test_reel_default_size_and_position():
    # matches a one-word caption placed by hand on a 2160x3840 reel in Final Cut
    s = captions.concrete(captions.BUILTIN_STYLES["one_word"], 2160, 3840)
    assert s["size"] == 69.2 and s["y"] == 335
    assert captions.title_width(2160, 3840) == 607.5


def test_srt_and_colour():
    srt = captions.to_srt([{"start": 61.5, "end": 3725.25, "text": "hi"}])
    assert srt == "1\n00:01:01,500 --> 01:02:05,250\nhi\n"
    assert _fcp_color_to_hex("1 0.913725 0.780392 1") == "#ffe9c7"


def test_lowercase_keeps_acronyms_and_names():
    style = {**WORD, "case": "lower", "keep_caps": ["YouTube", "Wi-Fi", "London"]}
    caps = captions.build(words("So AI and youtube need Wi-Fi, the London office for us"), style, 1080, 10)
    assert [c["text"] for c in caps] == ["so", "AI", "and", "YouTube", "need", "Wi-Fi",
                                         "the", "London", "office", "for", "us"]


def test_hyphenated_names_join_up():
    style = {**WORD, "case": "lower", "keep_caps": ["Wi-Fi"]}
    caps = captions.build(words("the wi fi password"), style, 1080, 10)
    assert [c["text"] for c in caps] == ["the", "Wi-Fi", "password"]


def test_numbers_and_question_marks():
    caps = captions.build(words("around 10,000 agents, right?"), {**WORD, "case": "lower"}, 1080, 10)
    assert [c["text"] for c in caps] == ["around", "10,000", "agents", "right"]
    caps = captions.build(words("around 10,000 agents, right?"),
                          {**WORD, "case": "lower", "punctuation": "questions"}, 1080, 10)
    assert [c["text"] for c in caps] == ["around", "10,000", "agents", "right?"]
    caps = captions.build(words("around 10 000 ai agents"), {**WORD, "case": "lower", "keep_caps": ["AI"]}, 1080, 10)
    assert [c["text"] for c in caps] == ["around", "10,000", "AI", "agents"]


def test_words_at_tight_cuts_stay_with_their_clip():
    from edit_twin_mcp.fcpxml import _word_in
    # Whisper starts "put" 1.5s early, soaking up the pause that was cut; it ends 0.18s
    # into the clip, so it belongs to that clip, not the cut-away pause.
    assert _word_in({"s": -1.5, "e": 0.18}, 0, 2)
    assert _word_in({"s": -0.6, "e": 0.08}, 0, 2)       # "and", 0.08s into the clip
    # "it" runs a frame past the end of its clip: it stays there and isn't repeated next clip
    assert _word_in({"s": 1.76, "e": 2.02}, 0, 2)
    assert not _word_in({"s": 1.76, "e": 2.02}, 2, 4)
    assert not _word_in({"s": -0.5, "e": -0.1}, 0, 2)  # a word that was cut out


def test_fixes_can_span_several_words():
    ws = words("is it's my ex -flatmate with 1 .5 metres")
    fixed = captions.apply_fixes(ws, {"is it's": "is. It's", "ex -flatmate": "ex-flatmate", "1 .5": "1.5"})
    assert [w[0] for w in fixed] == ["is.", "It's", "my", "ex-flatmate", "with", "1.5", "metres"]
    assert fixed[1][1:] == ws[1][1:]                  # same word count: timings kept
    assert fixed[3][1:] == [ws[3][1], ws[4][2]]       # merged: spans both words


def test_split_words_join_back_up():
    caps = captions.build(words("my ex -flatmate paid 1 .5 grand - nice"), {**LINE, "max_lines": 2}, 1920, 10)
    assert " ".join(c["text"] for c in caps) == "my ex-flatmate paid 1.5 grand - nice"


def test_multi_line_captions_lift_so_the_last_line_stays_in_frame():
    from types import SimpleNamespace

    from edit_twin_mcp.fcpxml import Timeline
    stub = SimpleNamespace(_basic_title_effect=lambda: "r9", _color=lambda c: "1 1 1 1")
    ids = iter(range(100))
    style = {**LINE, "y": -469.24, "line_height": 69.08}

    def y_of(lines):
        title = Timeline._caption_title(stub, style, {}, lambda: f"ts{next(ids)}", lines)
        return float(next(p for p in title.findall("param") if p.get("name") == "Position").get("value").split()[1])

    assert y_of(1) == -469.24
    assert round(y_of(2), 2) == round(-469.24 + 69.08, 2)
    assert captions.line_height(LINE) == 60.0           # no font installed: 1.2 x size


def test_caption_outline_width_is_always_negative_so_the_fill_stays():
    from types import SimpleNamespace

    from edit_twin_mcp.fcpxml import Timeline
    stub = SimpleNamespace(_basic_title_effect=lambda: "r9", _color=lambda c: "1 1 1 1")
    ids = iter(range(100))

    def stroke_width(stroke_width_in_style):
        style = {**LINE, "stroke_color": "#000000"}
        if stroke_width_in_style is not None:
            style["stroke_width"] = stroke_width_in_style
        title = Timeline._caption_title(stub, style, {}, lambda: f"ts{next(ids)}", 1)
        return title.find("text-style-def/text-style").get("strokeWidth")

    assert stroke_width(3) == "-3"
    assert stroke_width(-3) == "-3"
    assert stroke_width(None) == "-2"
    assert stroke_width(0) is None                      # 0 means no outline


def test_duplicate_fonts_are_found(monkeypatch):
    from edit_twin_mcp import fonts
    faces = ({"family": "Marjorie", "face": "Regular", "path": "/f/Marjorie-Regular.otf", "variable": False},
             {"family": "Marjorie", "face": "Regular", "path": "/f/Marjorie-VariableVF.ttf", "variable": True},
             {"family": "Marjorie", "face": "Bold", "path": "/f/Marjorie-Bold.otf", "variable": False})
    monkeypatch.setattr(fonts, "_all_faces", lambda: faces)
    assert len(fonts.duplicates("Marjorie", "Regular")) == 2
    assert fonts.duplicates("Marjorie", "Bold") == []


def test_one_word_fix_keeps_punctuation_on_both_sides():
    out = captions.apply_fixes([['"cloud,"', 0.0, 0.3]], {"cloud": "Claude"})
    assert out[0][0] == '"Claude,"'


def test_parakeet_words_go_to_one_clip_through_tight_cuts():
    """Real Parakeet word times and real kept clips (file seconds) from a hand-polished
    reel cut with no air after words; the truth is what the kept audio says."""
    from edit_twin_mcp.fcpxml import _best_clip, _word_in
    clips = [(8, 52.28, 53.68), (9, 54.92, 57.56), (14, 82.08, 83.28), (15, 84.48, 86.48)]
    # "...solving each one." ends clip 8, though Parakeet starts "one." at the cut
    one = {"s": 53.64, "e": 54.60}
    assert _best_clip(one, clips) == 8
    assert not _word_in(one, 52.28, 53.68)  # the Whisper rule dropped it
    assert _best_clip({"s": 54.72, "e": 55.04}, clips) == 9  # "And" starts 0.2 s early
    assert _best_clip({"s": 84.20, "e": 84.84}, clips) == 15  # "air" starts 0.28 s early
    assert _word_in({"s": 84.20, "e": 84.84}, 84.48, 86.48)  # (the Whisper rule keeps this one too)
    # a word in a removed stretch, clear of every clip, is left out
    assert _best_clip({"s": 60.00, "e": 60.40}, clips) is None
    # a word touching two clips goes to one of them only
    assert _best_clip({"s": 53.60, "e": 54.95}, [(0, 52.0, 53.68), (1, 54.92, 56.0)]) in (0, 1)
