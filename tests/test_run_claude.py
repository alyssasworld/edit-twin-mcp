import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from evals import run_claude  # noqa: E402
from evals.cases import CASES, Case  # noqa: E402


def line(**kw):
    return json.dumps(kw)


def stream(*calls):
    """calls: (name, input, result_text, is_error)"""
    out = [line(type="system", subtype="init", session_id="s1")]
    for i, (name, inp, res, err) in enumerate(calls):
        out.append(line(type="assistant", message={"content": [{"type": "tool_use", "id": f"t{i}", "name": f"mcp__edit-twin__{name}", "input": inp}]}))
        out.append(line(type="user", message={"content": [{"type": "tool_result", "tool_use_id": f"t{i}", "is_error": err, "content": [{"type": "text", "text": res}]}]}))
    out.append(line(type="result", session_id="s1"))
    return "\n".join(out)


def call(name, inp=None, err=False, res="{}"):
    return {"name": name, "input": inp or {}, "is_error": err, "result_text": res}


CASE = next(c for c in CASES if c.id == "reel-rough-cut")


def test_cases_cover_spec():
    assert [c.id for c in CASES] == ["reel-rough-cut", "vlog-rough-cut", "reel-captions", "vlog-subtitles",
                                     "reel-cut-and-captions", "reel-only-ums", "vlog-tighten-pauses", "reel-cut-retake"]
    assert all("{project}" in c.prompt for c in CASES)


def test_tool_calls_parses_stream():
    s = stream(("open_timeline", {"path": "p"}, "{}", False), ("cut_ranges", {"ranges": []}, "boom", True))
    got = run_claude.tool_calls(s)
    assert got == [call("open_timeline", {"path": "p"}), call("cut_ranges", {"ranges": []}, True, "boom")]


def test_cut_before_approval_flagged():
    bad = run_claude.behaviour_failures(CASE, [call("find_silences"), call("remove_silences")], [])
    assert any("remove_silences" in r for r in bad)


def test_fcp_errors_ignored():
    calls = [call("fcp_export_project", err=True), call("send_to_final_cut", {"project_name": "x (rough cut)"})]
    assert run_claude.behaviour_failures(CASE, [], calls) == []
    bad = run_claude.behaviour_failures(CASE, [], [call("get_timeline", err=True)])
    assert any("get_timeline" in r for r in bad)


def test_no_send_reported():
    assert "no project was sent" in run_claude.grade(CASE, None, [], [call("get_timeline")])


def test_claude_failure_is_a_failed_case(monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired("claude", 1)
    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(run_claude, "make_reel", lambda root: type("F", (), {"project": "p", "work_dir": "w", "transcript": "t"})())  # skip ffmpeg
    r = run_claude.run_case(CASE, "m", os.getcwd(), timeout=1)
    assert r["passed"] is False and any("timed out" in x for x in r["reasons"])
