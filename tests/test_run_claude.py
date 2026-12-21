import json
import os
import subprocess
import sys
import time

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
    return {"name": name, "ours": name not in ("Read", "Bash", "Skill"), "input": inp or {}, "is_error": err,
            "result_text": res}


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
    monkeypatch.setattr(run_claude, "_converse", lambda *a: ([], "timed out after 1 s"))
    monkeypatch.setattr(run_claude, "make_reel", lambda root: type("F", (), {"project": "p", "work_dir": "w", "transcript": "t"})())  # skip ffmpeg
    r = run_claude.run_case(CASE, "m", os.getcwd(), timeout=1)
    assert r["passed"] is False and any("timed out" in x for x in r["reasons"])


def test_converse_splits_turns_on_result_events(monkeypatch, tmp_path):
    fake = tmp_path / "claude"
    # echoes one canned turn (ending in a result event) per stdin line
    fake.write_text("#!/bin/sh\nwhile read l; do echo '{\"type\":\"assistant\",\"message\":{\"content\":[]}}'; "
                    "echo '{\"type\":\"result\",\"session_id\":\"s\"}'; done\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    turns, fail = run_claude._converse([], ["a", "b"], str(tmp_path), 20)
    assert fail is None and len(turns) == 2 and all('"result"' in t for t in turns)


def test_usage_sums_every_result_event():
    u = run_claude.collections.Counter()
    t = line(type="result", total_cost_usd=0.1, num_turns=2, duration_ms=1500)
    run_claude._add_usage([t, t + "\n" + line(type="result", total_cost_usd=0.2234), line(type="assistant")], u)
    assert (round(u["cost"], 4), u["turns"], u["ms"]) == (0.4234, 4, 3000)


def _fake_claude(tmp_path, monkeypatch, script):
    fake = tmp_path / "claude"
    fake.write_text("#!/bin/sh\n" + script)
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")


def test_converse_reports_stderr_tail_on_exit(monkeypatch, tmp_path):
    _fake_claude(tmp_path, monkeypatch, "echo 'Invalid API key' >&2; exit 1\n")
    turns, fail = run_claude._converse([], ["a"], str(tmp_path), 20)
    assert "exited with code 1" in fail and "Invalid API key" in fail


def test_converse_reports_error_result(monkeypatch, tmp_path):
    _fake_claude(tmp_path, monkeypatch, "read l; echo '{\"type\":\"result\",\"is_error\":true,"
                 "\"subtype\":\"error_during_execution\",\"result\":\"usage limit reached\"}'\n")
    turns, fail = run_claude._converse([], ["a"], str(tmp_path), 20)
    assert "error_during_execution" in fail and "usage limit reached" in fail


def _fx(monkeypatch):
    monkeypatch.setattr(run_claude, "make_reel", lambda root: type("F", (), {"project": "p", "work_dir": "w", "transcript": "t"})())


def test_infra_failure_exits_nonzero(monkeypatch, tmp_path):
    _fx(monkeypatch)
    monkeypatch.setattr(run_claude, "_converse", lambda *a: ([], "claude returned an error result (x): bad auth"))
    out = tmp_path / "r.json"
    monkeypatch.setattr(sys, "argv", ["run_claude", "--model", "m", "--out", str(out), "--case", "reel-rough-cut"])
    try:
        run_claude.main()
        raise AssertionError("expected SystemExit")
    except SystemExit as e:
        assert "runner error" in str(e.code) and "bad auth" in str(e.code)
    assert json.loads(out.read_text())["cases"][0]["infra"] is True


def test_budget_exhausted_skips_cases_but_writes_results(monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(run_claude, "_converse", lambda *a: called.append(1))
    out = tmp_path / "r.json"
    monkeypatch.setattr(sys, "argv", ["run_claude", "--model", "m", "--out", str(out), "--budget-seconds", "0"])
    run_claude.main()
    cases = json.loads(out.read_text())["cases"]
    assert not called and len(cases) == len(CASES)
    assert all(not c["passed"] and c["reasons"] == ["not run: time budget used up"] for c in cases)


def test_recovered_error_passes_unrecovered_fails_denied_builtin_ignored():
    ok = [call("cut_ranges", err=True), call("cut_ranges")]
    assert run_claude.behaviour_failures(CASE, [], ok) == []
    bad = [call("cut_ranges"), call("cut_ranges", err=True)]
    assert any("cut_ranges failed" in r for r in run_claude.behaviour_failures(CASE, [], bad))
    assert run_claude.behaviour_failures(CASE, [], [call("Read", err=True), call("Skill", err=True)]) == []


def test_narrow_cases_skip_name_check_and_need_no_approval():
    narrow = next(c for c in CASES if c.id == "reel-only-ums")
    assert not narrow.approve and not narrow.named
    sent = [call("send_to_final_cut", {"project_name": "x"})]
    assert run_claude.behaviour_failures(narrow, [], sent) == []
    assert run_claude.behaviour_failures(CASE, [], sent)
    cap = next(c for c in CASES if c.id == "reel-captions")
    assert cap.approve
    assert run_claude.behaviour_failures(cap, [call("add_captions", {"dry_run": True})], []) == []


def test_less_than_a_minute_left_is_not_run():
    r = run_claude.run_case(CASE, "m", os.getcwd(), deadline=time.monotonic() + 30)
    assert r["reasons"] == [run_claude.BUDGET_NOTE]


def test_retry_failure_reports_last_attempt(monkeypatch):
    seq = iter([(["first"], False), (["second"], False)])
    monkeypatch.setattr(run_claude, "_attempt", lambda *a: next(seq))
    assert run_claude.run_case(CASE, "m", os.getcwd())["reasons"] == ["second"]


def test_captions_may_add_before_approval():
    case = next(c for c in CASES if c.id == "reel-captions")
    early = [call("add_captions")]
    assert not any("before the plan" in f for f in run_claude.behaviour_failures(case, early, early))


def test_tool_calls_skips_events_whose_message_is_text():
    denied = line(type="system", subtype="permission_denied", message="not allowed")
    calls = run_claude.tool_calls(denied + "\n" + stream(("get_style", {}, "{}", False)))
    assert [call["name"] for call in calls] == ["get_style"]
