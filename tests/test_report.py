import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from evals.report import main, report  # noqa: E402


def results(n_fail, flaky=()):
    cases = [{"id": f"c{i}", "passed": i >= n_fail, "flaky": False,
              "reasons": [f"reason {i} | with\npipe"] if i < n_fail else []} for i in range(8)]
    for i in flaky:
        cases[i]["flaky"] = True
    return {"model": "m1", "cases": cases}


def test_all_pass():
    md, passed, score = report(results(0))
    assert passed and score == 100
    assert md.splitlines()[0] == "<!-- edit-twin-eval -->"
    assert md.splitlines()[1] == "## Edit Twin eval: 100% (8/8 cases)"
    assert md.splitlines()[-1] == "Model: m1 · 8 cases"


def test_one_failure_still_passes():
    md, passed, score = report(results(1))
    assert passed and score == 87.5
    assert "reason 0 \\| with pipe" in md


def test_two_failures_fail_and_list_reasons():
    md, passed, _ = report(results(2))
    assert not passed
    assert "❌" in md and "reason 0" in md and "reason 1" in md


def test_zero_cases_does_not_pass():
    md, passed, score = report({"model": "m1", "cases": []})
    assert not passed and score == 0


def test_flaky_listed():
    md, passed, _ = report(results(0, flaky=[3]))
    assert passed and "flaky" in md.lower() and "c3" in md


def test_cli_writes_comment_and_output(tmp_path, monkeypatch):
    import json
    r, c, o = tmp_path / "r.json", tmp_path / "c.md", tmp_path / "out"
    r.write_text(json.dumps(results(2)))
    monkeypatch.setenv("GITHUB_OUTPUT", str(o))
    assert main([str(r), "--comment", str(c)]) == 1
    assert "Edit Twin eval" in c.read_text()
    assert o.read_text() == "passed=false\nscore=75\n"


def test_usage_line_totals_and_old_results_render():
    r = results(0)
    r["cases"][0].update(cost_usd=1.234, turns=5, seconds=90)
    r["cases"][1].update(cost_usd=0.5, turns=3, seconds=60)
    md, _, _ = report(r)
    assert "Usage: $1.73 API-equivalent · 8 turns · 2 min (estimate;" in md
    assert "| c0 | $1.23 | 5 | 90 s |" in md
    md, _, _ = report(results(1))  # no usage fields at all
    assert "Usage: $0.00 API-equivalent · 0 turns · 0 min" in md
