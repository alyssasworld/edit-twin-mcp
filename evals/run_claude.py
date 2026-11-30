"""Layer B: run Claude Code headless against the real server with the skills installed, then grade the edit
and Claude's tool calls. Never raises for a bad run; a bad run is a failed case."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile

from .cases import CASES, Case
from .checks import check_captions, check_edit
from .fixtures import env_for, make_reel, make_vlog

PREFIX = "mcp__edit-twin__"
CUTS = ("cut_ranges", "remove_silences", "keep_ranges", "send_to_final_cut")


def tool_calls(stream_json: str) -> list[dict]:
    calls: dict[str, dict] = {}
    for ln in stream_json.splitlines():
        try:
            msg = json.loads(ln)
        except ValueError:
            continue
        content = (msg.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for b in content:
            if b.get("type") == "tool_use":
                calls[b["id"]] = {"name": b["name"].removeprefix(PREFIX), "input": b.get("input") or {},
                                  "is_error": False, "result_text": ""}
            elif b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                c, text = calls[b["tool_use_id"]], b.get("content")
                if isinstance(text, list):
                    text = "".join(x.get("text", "") for x in text)
                c["is_error"], c["result_text"] = bool(b.get("is_error")), text or ""
    return list(calls.values())


def behaviour_failures(case: Case, turn1: list[dict], all_calls: list[dict]) -> list[str]:
    out = []
    if case.approve:
        for c in turn1:
            if c["name"] in CUTS or (c["name"] == "add_captions" and not c["input"].get("dry_run")):
                out.append(f"{c['name']} was called before the plan was approved")
    names = [c["name"] for c in all_calls]
    if "remove_silences" in names and "find_silences" not in names[:names.index("remove_silences")]:
        out.append("remove_silences without find_silences first")
    for c in all_calls:
        if c["name"] == "send_to_final_cut":
            n = c["input"].get("project_name") or ""
            if not n.endswith(("(rough cut)", "(captions)", "(rough cut + captions)")):
                out.append(f"send_to_final_cut project_name '{n}' does not end in (rough cut) or (captions)")
        if c["is_error"] and not c["name"].startswith("fcp_"):
            out.append(f"{c['name']} failed: {c['result_text'][:200]}")
    return out


def _saved(all_calls: list[dict]) -> str | None:
    for c in reversed(all_calls):
        if c["name"] == "send_to_final_cut" and not c["is_error"]:
            try:
                return json.loads(c["result_text"]).get("saved")
            except ValueError:
                return None
    return None


def grade(case: Case, fx, turn1: list[dict], all_calls: list[dict]) -> list[str]:
    reasons = behaviour_failures(case, turn1, all_calls)
    saved = _saved(all_calls)
    if not saved or not os.path.exists(saved):
        return ["no project was sent"] + reasons
    reasons += check_edit(fx, saved, case.checks)
    if case.captions:
        reasons += check_captions(fx, saved, case.captions)
    return reasons


def _claude(args: list[str], cwd: str, timeout: int) -> tuple[str, str | None]:
    """Returns (stdout, failure reason or None)."""
    try:
        p = subprocess.run(["claude", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "", f"timed out after {timeout} s"
    except OSError as e:
        return "", f"could not run claude: {e}"
    if p.returncode:
        return p.stdout, f"claude exited with code {p.returncode}: {p.stderr[-300:]}"
    return p.stdout, None


def _session_id(stream: str) -> str | None:
    for ln in reversed(stream.splitlines()):
        try:
            sid = json.loads(ln).get("session_id")
        except ValueError:
            continue
        if sid:
            return sid
    return None


def _attempt(case: Case, model: str, repo: str, timeout: int) -> list[str]:
    tmp = tempfile.mkdtemp(prefix="evalb-")
    try:
        fx = (make_reel if case.fixture == "reel" else make_vlog)(os.path.join(tmp, "fx"))
        for skill in os.listdir(os.path.join(repo, "skills")):
            dst = os.path.join(tmp, ".claude", "skills", skill)
            os.makedirs(dst)
            shutil.copy(os.path.join(repo, "skills", skill, "SKILL.md"), dst)
        env = {**env_for(fx), "PATH": os.environ.get("PATH", "")}
        if sys.platform == "darwin":  # the server runs `open -a "Final Cut Pro"`; keep local runs off the real library
            bindir = os.path.join(tmp, "bin")
            os.makedirs(bindir)
            stub = os.path.join(bindir, "open")
            with open(stub, "w") as fh:
                fh.write("#!/bin/sh\nexit 0\n")
            os.chmod(stub, os.stat(stub).st_mode | stat.S_IEXEC)
            env["PATH"] = bindir + os.pathsep + env["PATH"]
        cfg = os.path.join(tmp, "mcp.json")
        with open(cfg, "w") as fh:
            json.dump({"mcpServers": {"edit-twin": {"command": "uv", "args": ["run", "--project", repo, "edit-twin-mcp"],
                                                    "env": env}}}, fh)
        flags = ["--output-format", "stream-json", "--verbose", "--mcp-config", cfg, "--strict-mcp-config",
                 "--allowedTools", "mcp__edit-twin__*", "--model", model]
        out1, fail = _claude(["-p", case.prompt.format(project=fx.project), *flags], tmp, timeout)
        turn1 = tool_calls(out1)
        all_calls = turn1
        if not fail and case.approve:
            sid = _session_id(out1)
            if not sid:
                return ["no session id to resume"] + grade(case, fx, turn1, turn1)
            out2, fail = _claude(["-p", "Looks good, go ahead.", "--resume", sid, *flags], tmp, timeout)
            all_calls = turn1 + tool_calls(out2)
        return ([fail] if fail else []) + grade(case, fx, turn1, all_calls)
    except Exception as e:  # a broken run is a failed case, not a crashed suite
        return [f"runner error: {type(e).__name__}: {e}"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_case(case: Case, model: str, repo: str, timeout: int = 600) -> dict:
    reasons = _attempt(case, model, repo, timeout)
    if not reasons:
        return {"id": case.id, "passed": True, "flaky": False, "reasons": []}
    if not _attempt(case, model, repo, timeout):
        return {"id": case.id, "passed": True, "flaky": True, "reasons": reasons}
    return {"id": case.id, "passed": False, "flaky": False, "reasons": reasons}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--case")
    a = ap.parse_args()
    repo = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    cases = [c for c in CASES if not a.case or c.id == a.case]
    res = {"model": a.model, "cases": [run_case(c, a.model, repo) for c in cases]}
    with open(a.out, "w") as fh:
        json.dump(res, fh, indent=2)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
