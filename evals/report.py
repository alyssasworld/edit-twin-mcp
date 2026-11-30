"""Turn Claude-eval results.json into a PR comment, a score and a pass/fail gate."""
import argparse
import json
import os
import sys


def _cell(text):
    return str(text).replace("|", "\\|").replace("\n", " ")


def report(results, max_failures=1):
    cases = results["cases"]
    total = len(cases)
    failed = [c for c in cases if not c["passed"]]
    flaky = [c for c in cases if c["passed"] and c.get("flaky")]
    ok = bool(total) and len(failed) <= max_failures  # no cases = runner crashed, never pass
    score = 100 * (total - len(failed)) / total if total else 0.0
    rule = f"at most {max_failures} failed case{'' if max_failures == 1 else 's'}"
    lines = ["<!-- edit-twin-eval -->", f"## Edit Twin eval: {score:.0f}% ({total - len(failed)}/{total} cases)", "",
             f"{'✅' if ok else '❌'} Rule: {rule} ({len(failed)} failed)", ""]
    cost = sum(c.get("cost_usd", 0) for c in cases)
    turns = sum(c.get("turns", 0) for c in cases)
    mins = round(sum(c.get("seconds", 0) for c in cases) / 60)
    lines += [f"Usage: ${cost:.2f} API-equivalent · {turns} turns · {mins} min (estimate; on a Claude Pro token "
              "nothing is charged, it shows how much allowance the run used)", "",
              "<details><summary>Per-case usage</summary>", "", "| Case | Cost | Turns | Time |", "| --- | --- | --- | --- |"]
    lines += [f"| {_cell(c['id'])} | ${c.get('cost_usd', 0):.2f} | {c.get('turns', 0)} | {c.get('seconds', 0)} s |"
              for c in cases]
    lines += ["", "</details>", ""]
    if failed:
        lines += ["| Case | Why it failed |", "| --- | --- |"]
        lines += [f"| {_cell(c['id'])} | {_cell('; '.join(c['reasons']))} |" for c in failed]
        lines.append("")
    if flaky:
        lines += ["Passed on retry (flaky): " + ", ".join(c["id"] for c in flaky), ""]
    lines.append(f"Model: {results['model']} · {total} cases")
    return "\n".join(lines) + "\n", ok, score


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("results")
    p.add_argument("--comment")
    p.add_argument("--max-failures", type=int, default=1)
    a = p.parse_args(argv)
    with open(a.results) as f:
        md, ok, score = report(json.load(f), a.max_failures)
    if a.comment:
        with open(a.comment, "w") as f:
            f.write(md)
    print(md)
    if out := os.environ.get("GITHUB_OUTPUT"):
        with open(out, "a") as f:
            f.write(f"passed={str(ok).lower()}\nscore={round(score)}\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
