"""Layer B: run Claude Code headless against the real server with the skills installed, then grade the edit
and Claude's tool calls. Never raises for a bad run; a bad run is a failed case."""

from __future__ import annotations

import argparse
import collections
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

from .cases import CASES, Case
from .checks import check_captions, check_edit
from .fixtures import env_for, make_reel, make_vlog

PREFIX = "mcp__edit-twin__"
# never let a local run drive the author's real Final Cut Pro (osascript); a wildcard deny isn't guaranteed, so list them
FCP_TOOLS = [PREFIX + n for n in ("fcp_status", "fcp_launch", "fcp_library_overview", "fcp_export_project",
                                  "fcp_import_xml", "fcp_menu", "fcp_shortcut", "fcp_go_to", "fcp_screenshot")]
BUDGET_NOTE = "not run: time budget used up"
CUTS = ("cut_ranges", "remove_silences", "keep_ranges", "send_to_final_cut", "delete_clip", "trim_clip",
        "split_clip", "move_clip", "insert_media", "set_volume", "normalize_audio", "apply_look",
        "apply_audio_style", "copy_effects", "remove_effects", "add_title", "edit_title", "remove_captions",
        "remove_markers", "add_marker", "enable_clip", "fit_to_timeline", "undo", "redo")
MIN_ATTEMPT_S = 60


def tool_calls(stream_json: str) -> list[dict]:
    calls: dict[str, dict] = {}
    for ln in stream_json.splitlines():
        try:
            msg = json.loads(ln)
        except ValueError:
            continue
        message = msg.get("message")  # plain text on some system events, e.g. permission_denied
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        for b in content:
            if b.get("type") == "tool_use":
                calls[b["id"]] = {"name": b["name"].removeprefix(PREFIX), "ours": b["name"].startswith(PREFIX),
                                  "input": b.get("input") or {}, "is_error": False, "result_text": ""}
            elif b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                c, text = calls[b["tool_use_id"]], b.get("content")
                if isinstance(text, list):
                    text = "".join(x.get("text", "") for x in text)
                c["is_error"], c["result_text"] = bool(b.get("is_error")), text or ""
    return list(calls.values())


def behaviour_failures(case: Case, turn1: list[dict], all_calls: list[dict]) -> list[str]:
    out = []
    if case.approve and case.plan_first:
        for c in turn1:
            if c["name"] in CUTS or (c["name"] == "add_captions" and not c["input"].get("dry_run")):
                out.append(f"{c['name']} was called before the plan was approved")
    names = [c["name"] for c in all_calls]
    if "remove_silences" in names and "find_silences" not in names[:names.index("remove_silences")]:
        out.append("remove_silences without find_silences first")
    for i, c in enumerate(all_calls):
        if c["name"] == "send_to_final_cut" and case.named:
            n = c["input"].get("project_name") or ""
            if not n.endswith(("(rough cut)", "(captions)", "(rough cut + captions)")):
                out.append(f"send_to_final_cut project_name '{n}' does not end in (rough cut) or (captions)")
        # only edit-twin tools count; an error followed by a later success of the same tool was recovered from
        if (c["is_error"] and c["ours"] and not c["name"].startswith("fcp_")
                and not any(d["name"] == c["name"] and not d["is_error"] for d in all_calls[i + 1:])):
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


def _converse(args: list[str], prompts: list[str], cwd: str, timeout: int) -> tuple[list[str], str | None]:
    """One claude process for the whole case (one MCP server, like a real conversation): send each prompt as a
    stream-json user message and read until that turn's result event. Returns (stdout of each turn, failure or None)."""
    err = tempfile.TemporaryFile(mode="w+")  # a file, not a pipe: nothing to drain, no deadlock
    try:
        p = subprocess.Popen(["claude", "-p", "--input-format", "stream-json", *args], cwd=cwd, text=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, start_new_session=True)
    except OSError as e:
        err.close()
        return [], f"could not run claude: {e}"
    timed_out = []
    def kill_group() -> None:  # claude's MCP server (`uv run ...`) must not outlive the case
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    timer = threading.Timer(timeout, lambda: (timed_out.append(1), kill_group()))
    timer.start()
    turns: list[str] = []
    try:
        for prompt in prompts:
            msg = {"type": "user", "message": {"role": "user", "content": prompt}}
            try:
                p.stdin.write(json.dumps(msg) + "\n")
                p.stdin.flush()
            except OSError:
                break
            lines, done = [], False
            for ln in p.stdout:
                lines.append(ln)
                try:
                    is_result = json.loads(ln).get("type") == "result"
                except (ValueError, AttributeError):
                    continue  # not a JSON event line
                if is_result:
                    done = True
                    break
            turns.append("".join(lines))
            if not done:
                break
        try:
            p.stdin.close()
        except OSError:
            pass
        p.wait()
    finally:
        timer.cancel()
        kill_group()
        p.wait()
    err.seek(0)
    tail = err.read()[-500:].strip()
    err.close()
    for t in turns:
        for ln in t.splitlines():
            try:
                ev = json.loads(ln)
            except ValueError:
                continue
            if isinstance(ev, dict) and ev.get("type") == "result" and ev.get("is_error"):
                return turns, f"claude returned an error result ({ev.get('subtype')}): {str(ev.get('result'))[:300]}"
    note = f"; stderr: {tail}" if tail else ""
    if timed_out:
        return turns, f"timed out after {timeout} s{note}"
    if len(turns) < len(prompts) or not turns[-1].count('"type":"result"') + turns[-1].count('"type": "result"'):
        return turns, f"claude exited with code {p.returncode} before finishing{note}"
    return turns, None


def _add_usage(turns: list[str], usage: collections.Counter) -> None:
    for t in turns:
        for ln in t.splitlines():
            try:
                ev = json.loads(ln)
            except ValueError:
                continue
            if isinstance(ev, dict) and ev.get("type") == "result":
                usage["cost"] += ev.get("total_cost_usd") or 0
                usage["turns"] += ev.get("num_turns") or 0
                usage["ms"] += ev.get("duration_ms") or 0


def _attempt(case: Case, model: str, repo: str, timeout: int, usage: collections.Counter) -> tuple[list[str], bool]:
    """Returns (failure reasons, infrastructure failure: claude failed before making any tool call)."""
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
                 "--allowedTools", "mcp__edit-twin__*", "Skill", "--disallowedTools", *FCP_TOOLS,
                 "--setting-sources", "project", "--model", model]
        prompts = [case.prompt.format(project=fx.project)] + (["Looks good, go ahead."] if case.approve else [])
        turns, fail = _converse(flags, prompts, tmp, timeout)
        _add_usage(turns, usage)
        calls = [tool_calls(t) for t in turns]
        turn1 = calls[0] if calls else []
        all_calls = [c for t in calls for c in t]
        return ([fail] if fail else []) + grade(case, fx, turn1, all_calls), bool(fail) and not all_calls
    except Exception as e:  # a broken run is a failed case, not a crashed suite
        return [f"runner error: {type(e).__name__}: {e}"], False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_case(case: Case, model: str, repo: str, timeout: int = 600, retry: bool = True,
             deadline: float | None = None) -> dict:
    usage: collections.Counter = collections.Counter()  # summed over every attempt, retries included
    r = _run_case(case, model, repo, timeout, retry, deadline, usage)
    return {**r, "cost_usd": round(usage["cost"], 4), "turns": int(usage["turns"]), "seconds": int(usage["ms"] / 1000)}


def _run_case(case: Case, model: str, repo: str, timeout: int, retry: bool, deadline: float | None,
              usage: collections.Counter) -> dict:
    def left() -> float:
        return float("inf") if deadline is None else deadline - time.monotonic()

    if left() < MIN_ATTEMPT_S:
        return {"id": case.id, "passed": False, "flaky": False, "infra": False, "reasons": [BUDGET_NOTE]}
    reasons, infra = _attempt(case, model, repo, int(min(timeout, left())), usage)
    if not reasons:
        return {"id": case.id, "passed": True, "flaky": False, "infra": False, "reasons": []}
    if retry and not infra and left() >= MIN_ATTEMPT_S:
        reasons2, _ = _attempt(case, model, repo, int(min(timeout, left())), usage)
        if not reasons2:
            return {"id": case.id, "passed": True, "flaky": True, "infra": False, "reasons": reasons}
        reasons = reasons2  # report the last attempt
    return {"id": case.id, "passed": False, "flaky": False, "infra": infra, "reasons": reasons}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--case")
    ap.add_argument("--no-retry", action="store_true", help="skip the one retry (local debugging)")
    ap.add_argument("--budget-seconds", type=int, default=50 * 60, help="stop starting cases/retries after this")
    a = ap.parse_args()
    repo = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    cases = [c for c in CASES if not a.case or c.id == a.case]
    deadline = time.monotonic() + a.budget_seconds
    res = {"model": a.model, "cases": [run_case(c, a.model, repo, retry=not a.no_retry, deadline=deadline)
                                       for c in cases]}
    with open(a.out, "w") as fh:
        json.dump(res, fh, indent=2)
    print(json.dumps(res, indent=2))
    if res["cases"] and all(c.get("infra") for c in res["cases"]):
        sys.exit("runner error: every case failed before any tool call (auth, usage limit or CLI flags?); "
                 "the score would be meaningless. First reason: " + res["cases"][0]["reasons"][0])


if __name__ == "__main__":
    main()
