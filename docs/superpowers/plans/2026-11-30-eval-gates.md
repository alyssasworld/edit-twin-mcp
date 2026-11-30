# Eval Gates Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A free scripted edit check on every PR (Layer A) and a Claude-in-the-loop check, scored and posted on the PR, for PRs that touch skills, tool descriptions or dependencies (Layer B).

**Architecture:** Generated fixtures (ffmpeg media + FCPXML + stub transcript + ground truth) and code graders that read the saved FCPXML are shared. Layer A drives the MCP server with fixed tool calls in pytest. Layer B runs Claude Code headless against the server with the skills installed, grades output and tool log, and a report script scores and gates.

**Tech Stack:** Python 3.11+, uv, pytest, `mcp` client (stdio), ffmpeg, Claude Code CLI (`claude -p`), GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-11-30-eval-gates-design.md`

## Global Constraints

- Branch `eval-gates`, based on `uv-python311` (PR #8). CI installs with `uv sync --locked`.
- No speech model, no Final Cut Pro, no real footage in CI. Fixtures are generated at test time; no binary media in git.
- Auth for Layer B: secret `CLAUDE_CODE_OAUTH_TOKEN` (author's Pro plan). Never `ANTHROPIC_API_KEY`. Without the secret the Claude job is skipped (neutral), not failed.
- Model: `claude-sonnet-5-5`, overridable on manual dispatch.
- Gate: fail when more than 1 of the 8 cases fails; a failed case is retried once and counts as passed (marked "flaky") if the retry passes.
- Claude runs only when the PR touches `skills/**`, `src/edit_twin_mcp/server.py`, `uv.lock`, `pyproject.toml` or `evals/**`; the workflow itself runs on every PR.
- Errors from `fcp_*` tools never count against a case.
- Server code changes are limited to the stub-transcript env var in `transcribe.py`.
- Do not change branch protection; the author makes the check required later.

## Review Focus

1. Claude calls `transcribe` with `vocabulary`, `language`, `engine` or `refresh=true`: the stub must still be returned (no speech model attempted). Test in Task 1.
2. Claude cuts only part of a word (a range edge inside a word): graders must report it, not pass. Test in Task 3.
3. Claude never calls `send_to_final_cut` (stops early, runs out of time): the case fails with a clear reason ("no project was sent"), not a crash. Test in Task 5.
4. `claude` exits non-zero or times out mid-case: recorded as a failed case with the reason; the run continues with the next case. Test in Task 5.
5. A same-repo PR changes `evals/` to weaken graders: Claude still runs (path filter includes `evals/**`), and the comment shows the case list so the change is visible. Covered by Task 7's path filter.

---

### Task 1: Stub transcript switch

**Files:**
- Modify: `src/edit_twin_mcp/transcribe.py` (`transcribe_file`, top of body)
- Test: `tests/test_transcribe.py`

**Interfaces:**
- Produces: env var `EDIT_TWIN_STUB_TRANSCRIPT=<path to JSON>`. When set, `transcribe_file(...)` returns `{**json.load(file), "engine_choice": "stub (EDIT_TWIN_STUB_TRANSCRIPT)"}` whatever its arguments, before engine choice or cache lookup. JSON shape is the cache shape: `{"engine", "file", "segments": [{start, end, text, words: [{w, s, e, p}]}]}`.

- [ ] **Step 1: Write the failing test** `test_stub_transcript_env_wins(tmp_path, monkeypatch)`: write a stub JSON for a dummy file; set the env var; for each of `dict()`, `dict(language="ja")`, `dict(prompt="Navier")`, `dict(engine="parakeet")`, `dict(force=True)`, `dict(verbatim=False)` assert `transcribe_file(str(media), str(tmp_path/"c"), **kw)["segments"] == stub["segments"]`; assert the cache dir has no files afterwards.
- [ ] **Step 2: Run** `uv run pytest tests/test_transcribe.py -k stub -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the early return in `transcribe_file` (one line comment: test/eval only).
- [ ] **Step 4: Run** `uv run pytest -q tests`. Expected: all pass.
- [ ] **Step 5: Commit** `git commit -m "transcribe: EDIT_TWIN_STUB_TRANSCRIPT for tests and evals"`

### Task 2: Fixtures

**Files:**
- Create: `evals/__init__.py` (empty), `evals/fixtures.py`
- Test: `tests/test_fixtures.py`

**Interfaces:**
- Produces:
  - `@dataclass Fixture: name: str; project: str; media: str; transcript: str; work_dir: str; truth: Truth; fmt: Literal["short", "long"]; project_sha256: str` (sha256 of the project file at creation)
  - `@dataclass Truth: fillers: list[tuple[float, float]]; retake_drop: tuple[float, float]; retake_keep: tuple[float, float]; scenery: tuple[float, float] | None; max_pause: float` (all file-time seconds; `max_pause` = the saved `min_silence` for that format + 0.05 tolerance)
  - `make_reel(root: str) -> Fixture`, `make_vlog(root: str) -> Fixture`
  - `env_for(fx: Fixture) -> dict[str, str]`: `EDIT_TWIN_DIR`, `EDIT_TWIN_STUB_TRANSCRIPT`, `EDIT_TWIN_ASR="whisper"`.
- Reel: 1080x1920, ~30 s, project name "My reel"; 3 um/uh, 1 retake (earlier take worse, e.g. "So the main idea um is" then "So the main idea is pretty simple"), 1 stutter, 3 pauses ≥ 1 s silent in the audio; a connected B-roll clip and a music clip.
- Vlog: 1920x1080, ~60 s, project name "Day 1 vlog"; same speech problems plus a 6 s stretch with no words and audible ambience (not silent, so `find_silences` doesn't flag it) as `truth.scenery`.
- `work_dir/style.json`: built from `style.DEFAULT_STYLE` with `silence_long` set and one caption style per format (`captions.styles` + `captions.default`), font "Helvetica Neue" (already used by `test_workflow.py` on both runners). Key names must match `style.py`.
- Speech audio is a tone muted in pauses, as in `tests/test_workflow.py:make_media`; word timings in the stub line up with the tone.

- [ ] **Step 1: Write the failing test** `test_fixtures_are_consistent(tmp_path)`: for both makers assert the project, media and transcript exist; every filler/retake range lies inside a stub word span whose words are the filler/retake; no stub word overlaps any pause or `scenery`; `style.load(fx.work_dir)["silence_long"]` is not None.
- [ ] **Step 2: Run** `uv run pytest tests/test_fixtures.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `evals/fixtures.py`. Copy only the ffmpeg/FCPXML helpers needed from `tests/test_workflow.py`; don't import from `tests/`.
- [ ] **Step 4: Run** the test. Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "evals: generated reel and vlog fixtures with ground truth"`

### Task 3: Graders

**Files:**
- Create: `evals/checks.py`
- Test: `tests/test_checks.py`

**Interfaces:**
- Consumes: `Fixture`, `Truth` (Task 2); `fcpxml.Timeline`.
- Produces:
  - `kept_file_ranges(output: str, media: str) -> list[tuple[float, float]]`: file-time ranges of `media` still in the primary storyline (from each `asset-clip`'s start/duration relative to its asset start).
  - `check_edit(fx: Fixture, output: str) -> list[str]`: failures as short sentences with times, e.g. `"um at 4.10 s is still in the edit"`. Checks: every filler gone; every non-filler word fully kept or fully removed (`"'idea' at 6.20 s is cut partway"`); retake drop gone and keep kept; gaps between consecutive kept words inside a talking section ≤ `max_pause`; `scenery` fully kept; B-roll and music still connected; `fx.project` unchanged (sha256 equals `fx.project_sha256`).
  - `check_captions(fx: Fixture, output: str, mode: Literal["word", "line"]) -> list[str]`: titles exist; word mode: one title per kept word; each title within its words' timeline span and never across a cut; font matches the saved style.
- Use `Timeline` to read the output; reuse `map_transcript` for word placement rather than re-deriving it.

- [ ] **Step 1: Write the failing tests**:
  - `test_untouched_project_fails`: `check_edit(fx, fx.project)` contains a failure mentioning every filler time.
  - `test_correct_edit_passes`: open `fx.project` with `Timeline`, `cut_ranges` the fillers + retake drop + pauses (minus keep margins), save, assert `check_edit(...) == []`.
  - `test_partial_word_cut_reported`: cut a range starting mid-word; assert a failure containing "cut partway".
  - `test_scenery_cut_reported` (vlog): cut 2 s from `truth.scenery`; assert a failure mentioning scenery.
  - `test_captions_word_mode`: add captions via `Timeline.add_captions` from the stub, assert `check_captions(..., "word") == []`; delete one title and assert a failure.
- [ ] **Step 2: Run** `uv run pytest tests/test_checks.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `evals/checks.py`.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "evals: timeline graders"`

### Task 4: Layer A, scripted scenarios

**Files:**
- Create: `tests/test_scenarios.py`

**Interfaces:**
- Consumes: `make_reel`, `make_vlog`, `env_for` (Task 2); `check_edit`, `check_captions` (Task 3).

- [ ] **Step 1: Write the tests** (they are the deliverable): `test_reel_rough_cut_and_captions`, `test_vlog_rough_cut_and_subtitles`. Each starts the server over MCP stdio with `env_for(fx)` (same client pattern as `tests/test_workflow.py`), runs the skill's sequence with fixed arguments: `open_timeline` → `find_repeats` → `cut_ranges` (repeats + fillers) → `find_silences` → reel: `remove_silences format=short`; vlog: `cut_ranges` with only pauses between transcript words → `validate_timeline` → `send_to_final_cut` with `"<name> (rough cut)"`. Assert `check_edit(fx, saved) == []`. Then `add_captions` (word for reel, line for vlog) → `send_to_final_cut "<name> (captions)"` → assert `check_captions(...) == []`.
- [ ] **Step 2: Run** `uv run pytest tests/test_scenarios.py -q`. Expected: PASS. If a grader fails, the defect is in the scenario's arguments or a real server bug; report a real bug rather than loosening the grader.
- [ ] **Step 3: Commit** `git commit -m "tests: scripted rough-cut and caption scenarios (Layer A)"`

### Task 5: Layer B runner and cases

**Files:**
- Create: `evals/cases.py`, `evals/run_claude.py`
- Test: `tests/test_run_claude.py`

**Interfaces:**
- Consumes: Tasks 2–3.
- Produces:
  - `@dataclass Case: id: str; fixture: Literal["reel", "vlog"]; prompt: str; approve: bool; captions: Literal["word", "line"] | None; checks: list[str]` and `CASES: list[Case]`, the 8 cases from the spec. Prompts name the exported project path with a `{project}` placeholder.
  - `tool_calls(stream_json: str) -> list[dict]`: `[{"name", "input", "is_error", "result_text"}]` from Claude Code `--output-format stream-json` lines (`tool_use` blocks matched to `tool_result` by id).
  - `behaviour_failures(case: Case, turn1: list[dict], all_calls: list[dict]) -> list[str]`: no `cut_ranges`/`remove_silences`/`keep_ranges`/`add_captions` (non-dry-run)/`send_to_final_cut` in `turn1` when `case.approve`; `find_silences` before any `remove_silences`; `send_to_final_cut` called with `project_name` ending "(rough cut)" or "(captions)"/"(rough cut + captions)"; no `is_error` from a non-`fcp_*` tool.
  - `run_case(case: Case, model: str, repo: str, timeout: int = 600) -> dict`: `{"id", "passed", "flaky", "reasons": [...]}`. Builds a temp dir: fixture, `.claude/skills/<skill>/SKILL.md` copied from `repo/skills`, MCP config `{"mcpServers": {"edit-twin": {"command": "uv", "args": ["run", "--project", repo, "edit-twin-mcp"], "env": env_for(fx)}}}`. Runs `claude -p <prompt> --output-format stream-json --verbose --mcp-config cfg --strict-mcp-config --allowedTools "mcp__edit-twin__*" --model <model>` with `cwd=tmp`; when `case.approve`, a second turn `claude -p "Looks good, go ahead." --resume <session_id>` with the same flags. Output file = the `saved` path from the last `send_to_final_cut` result. Graders: `check_edit` (+ `check_captions` when `case.captions`) + `behaviour_failures`. On failure, runs once more; second pass → `passed=True, flaky=True`.
  - CLI: `python -m evals.run_claude --model M --out results.json [--case ID]` writes `{"model", "cases": [run_case results]}`.
- Missing `send_to_final_cut` → reason `"no project was sent"`. Non-zero exit or timeout → reason with the exit code or "timed out after N s"; never raises.

- [ ] **Step 1: Write the failing tests** (no Claude needed): `test_tool_calls_parses_stream` on a small canned stream-json string; `test_cut_before_approval_flagged`; `test_fcp_errors_ignored`; `test_no_send_reported` (feed `run_case` internals a call list with no `send_to_final_cut`, assert `"no project was sent"`); `test_claude_failure_is_a_failed_case` (monkeypatch `subprocess.run` to raise `TimeoutExpired`, assert `passed is False` and "timed out" in reasons).
- [ ] **Step 2: Run** `uv run pytest tests/test_run_claude.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `evals/cases.py` and `evals/run_claude.py`.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Smoke run, one case, on the author's Mac** (uses the author's logged-in Claude Code): `uv run python -m evals.run_claude --model claude-sonnet-5-5 --case reel-rough-cut --out /tmp/r.json`. Expected: a results file with one case and either pass or concrete reasons. Report the outcome; don't tune graders to make it pass.
- [ ] **Step 6: Commit** `git commit -m "evals: Claude-in-the-loop runner and cases (Layer B)"`

### Task 6: Report and gate

**Files:**
- Create: `evals/report.py`
- Test: `tests/test_report.py`

**Interfaces:**
- Consumes: `results.json` from Task 5.
- Produces: `report(results: dict, max_failures: int = 1) -> tuple[str, bool, float]` → (markdown, passed, score). CLI `python -m evals.report results.json --comment comment.md` writes the markdown, appends `passed=`, `score=` to `$GITHUB_OUTPUT` when set, exits 1 when not passed.
- Comment copy: heading `Edit Twin eval: <score>% (<passed>/<total> cases)`; a ✅/❌ line naming the rule ("at most 1 failed case"); a table `Case | Why it failed` for failed cases; flaky cases listed; last line `Model: <model> · <total> cases`.

- [ ] **Step 1: Write the failing tests**: 8/8 → passed, 7/8 → passed, 6/8 → not passed and both reasons appear in the markdown; flaky case listed under "flaky".
- [ ] **Step 2: Run** `uv run pytest tests/test_report.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `evals/report.py`.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "evals: score, PR comment and gate"`

### Task 7: Workflow and docs

**Files:**
- Create: `.github/workflows/eval.yml`
- Modify: `README.md` (Development section), `CHANGELOG.md` (Unreleased)

- [ ] **Step 1: Write `eval.yml`**:
  - `on: pull_request` and `workflow_dispatch` with input `model` (default `claude-sonnet-5-5`); `permissions: contents: read, pull-requests: write`; `concurrency` per ref.
  - Job `eval` on `ubuntu-latest`, `timeout-minutes: 60`: checkout with `fetch-depth: 0`; step `decide` sets `run=true` when dispatched, or when `git diff --name-only origin/${{ github.base_ref }}...HEAD` matches `^(skills/|src/edit_twin_mcp/server\.py$|uv\.lock$|pyproject\.toml$|evals/)`, and `CLAUDE_CODE_OAUTH_TOKEN` is non-empty; otherwise prints why and the job ends green.
  - If `run`: `astral-sh/setup-uv@v6`, ffmpeg via apt, `npm install -g @anthropic-ai/claude-code`, `uv sync --locked`, `uv run python -m evals.run_claude --model … --out results.json` with `CLAUDE_CODE_OAUTH_TOKEN` in env, `uv run python -m evals.report results.json --comment comment.md` (id `score`, `continue-on-error: true`), `gh pr comment <n> --edit-last --body-file comment.md || gh pr comment <n> --body-file comment.md` (PR events only), final step fails the job when `steps.score.outputs.passed != 'true'`.
- [ ] **Step 2: Verify syntax**: `uvx --from actionlint-py actionlint .github/workflows/eval.yml`. Expected: no errors.
- [ ] **Step 3: Docs**: README Development gets the two commands (`uv run pytest -q tests`; `uv run python -m evals.run_claude --model claude-sonnet-5-5 --out results.json` for a local Claude run on your own plan). CHANGELOG line: eval gates, Layer A on every PR, Layer B on skill/description/dependency PRs, advisory for now.
- [ ] **Step 4: Run the whole suite** `uv run pytest -q tests`. Expected: all pass.
- [ ] **Step 5: Commit** `git commit -m "CI: eval workflow, docs"`
- [ ] **Step 6 (author, after pushing):** run the workflow once from the Actions tab (manual dispatch) to confirm the Pro token signs in and see how much allowance one run takes.
