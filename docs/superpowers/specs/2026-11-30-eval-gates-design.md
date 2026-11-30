# Eval gates for edit-twin-mcp

## Why

A safety net for three kinds of change, so the author doesn't have to open Final Cut Pro
and do a test edit by hand after each one:

- **Tool descriptions** (the docstrings in `src/edit_twin_mcp/server.py`) and **skills**
  (`skills/*/SKILL.md`): these change what Claude decides to do.
- **Code changes and dependency upgrades** (`uv.lock`, now that installs follow the lock):
  these can make a tool error or produce a wrong timeline.

A PR that makes edits worse should fail, with a readable reason on the PR.

## Goals

- Every PR: a fast, free check that a scripted rough cut and captioning session still
  produce a good timeline.
- PRs that touch tool descriptions, skills or dependencies: Claude itself runs a small set
  of real requests against the server, the results are scored, the score is posted on the
  PR, and the merge is blocked below a threshold.
- One shared definition of "a good edit" used by both.

## Non-goals

- Speech-engine accuracy on real audio. That stays in the private
  `edit-twin-asr-benchmark` repo, run locally before merging engine bumps.
- Live Final Cut Pro tools (`fcp_*`), visual quality of looks, audio loudness quality.
- Real footage. All fixtures are generated or synthetic.

## Anti-goals (failure even if it "works")

- A gate that fails on noise. If it cries wolf, it gets ignored, which is worse than no gate.
- API spend on every PR, or a fork PR able to spend the API key.
- Private footage, transcripts or the author's style in the public repo.

## Constraints

- Public repo. `pull_request` runs from forks get no secrets; the Claude job must skip
  cleanly (neutral, with a note) when `CLAUDE_CODE_OAUTH_TOKEN` is absent, not fail.
- **Auth: the author's Claude Pro plan, no API credits.** The secret
  `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`) authenticates Claude Code. Runs
  draw from the author's Pro usage limits, so they must stay few and small. This is why
  the runner is Claude Code and not the Agent SDK: Pro has no API credits.
- Only the author has write access, so exposing the token to same-repo PR code is
  accepted. The token is **not** shared with Dependabot.
- CI is uv-based (PR #8, `uv sync --locked`); this builds on it.
- No speech model in CI. Transcripts are stubbed in the server's transcript cache, as
  `tests/test_workflow.py` already does (`stub_transcript`, `EDIT_TWIN_ASR=whisper`).
- Off-Mac, `send_to_final_cut` saves the new project and skips the import
  (`imported: false`). Graders read that saved file.
- `fcp_export_project` fails off-Mac. Case prompts give the exported project path, which
  the skills already support (`find_fcpxml_files` / `open_timeline`).
- The rough-cut skill stops for approval before cutting (step 2.4). The Claude run is
  two turns: the request, then an approval message.

## Approaches considered

- **A. Scripted edits, no model.** Replay a fixed tool-call sequence on fixtures; grade the
  output. Free and fast, catches code and upgrade breakage; blind to description and
  skill changes.
- **B. Claude in the loop.** Claude runs real requests against the server with the skills
  installed; grade the output and the tool calls. Catches all three kinds of change;
  costs money per run and varies run to run.
- **C. Both, layered.** A on every PR, B only when descriptions, skills or dependencies
  change. **Chosen by the author.** A is built first; B reuses its fixtures and graders.
- **`claude plugin eval` for B** (considered, left out by the author): would replace the
  runner and report, but needs edit-twin packaged as a Claude Code plugin, has no
  code-based graders or scripted second message, and Pro-token auth in CI is undocumented.

## Design

### Fixtures (shared)

Generated at test time with ffmpeg, like `tests/test_workflow.py` (no binary media in git).
Each fixture is: media, an FCPXML project, a stub transcript with known word timings, and
a `style.json` for the work dir. Ground truth lives next to it (which words are fillers,
which take is the retake, where the pauses are, which stretch is scenery).

- **reel**: vertical, ~30 s, talking head; 3 um/uh, 1 retake (earlier take worse), 1
  stutter, 3 pauses; connected B-roll and music.
- **vlog**: landscape, ~60 s; same speech problems plus a ~6 s stretch with no words
  (scenery) that must not be cut.
- The fixture `style.json` has saved pause settings for short and long, and one caption
  style per format, using a font present on the CI runner.

### Graders (shared): `evals/checks.py`

Plain functions: `check(fixture_truth, output_fcpxml, original_path, ...) -> list[Failure]`,
each failure a short human-readable reason ("um at 4.1 s still in the edit"). Checks:

- every filler word is gone; every non-filler word is either fully kept or fully removed
  (no word cut partway);
- the retake's worse take is gone and the better one kept;
- no pause inside a talking section longer than the saved setting allows;
- the scenery stretch (vlog) is untouched; B-roll and music are still connected;
- the output validates (`validate_timeline` rules) and the original project file is
  byte-for-byte unchanged;
- captions (when the case asks for them): one per kept word (word mode) or lines within
  the style's limits (line mode), each inside its words' time range, never across a cut,
  in the saved style's font.

### Stub transcripts (builder's call, from the reviewer's check)

The transcript cache key includes the prompt and language, which Claude chooses, so
pre-filling the cache can miss and the server would try a real speech model. Instead, a
test-only env var (e.g. `EDIT_TWIN_STUB_TRANSCRIPT=<json>`) makes `transcribe` return the
fixture transcript whatever the arguments. A few lines in `transcribe.py`, unset in normal
use.

### Layer A: `tests/test_scenarios.py` (every PR)

Drives the server over MCP stdio, like `test_workflow.py`, with the call sequence the
skills prescribe and fixed parameters: rough cut of reel and vlog, then captions on each.
Asserts the graders return no failures. Runs in the existing `tests.yml` job.

### Layer B: Claude in the loop (`.github/workflows/eval.yml`)

**Runner (`evals/run_claude.py`)**: for each case, a fresh temp dir with the fixture, the
work dir and the two skills installed, then Claude Code headless (`claude -p`) with an MCP
config pointing at `uv run edit-twin-mcp`, only `edit-twin` tools allowed, and a turn cap. Skills are copied into
`<tmp>/.claude/skills/`; the MCP config sets `EDIT_TWIN_DIR=<tmp>/work` and runs
`uv run --project <repo checkout> edit-twin-mcp`.
Turn 1 is the case prompt; turn 2 (resumed session) is "Looks good, go ahead." Tool calls
are captured from the JSON output. Writes `results.json`: per case, pass/fail and reasons.

Claude Code is used rather than the bare API because users run edit-twin in Claude Code,
and the skills only exist there.

**Cases (`evals/cases.py`)**, about 8:

1. "Rough-cut my reel" (reel)
2. "Rough-cut this vlog" (vlog, scenery must survive)
3. "Caption my reel" (word mode, saved style)
4. "Add subtitles to the vlog" (line mode)
5. "Rough-cut and caption the reel" (captions after the cut)
6. "Just remove the ums, keep the pauses" (no pause cuts)
7. "Tighten the pauses in the vlog but leave the B-roll alone"
8. "Cut the retake" (only the retake goes)

On top of the shared graders, behaviour checks from the tool-call log:

- no editing tool before the approval turn (rough-cut cases);
- `find_silences` before `remove_silences`;
- sent as a new project named "<original> (rough cut)" / "(captions)";
- no error from an editing tool. Errors from `fcp_*` tools are ignored: they always fail
  off-Mac, and the skills recover from them by design.

**Scoring and gate (`evals/report.py`)**: a case passes when all its checks pass. Score =
passed / total. A failed case is retried once and counts as passed if the retry passes
(marked "flaky" in the comment). The job writes `comment.md` (score, threshold, a table of failed cases with
reasons, model used) and posts or updates one comment on the PR. It fails when more than
1 of the 8 cases fails.

**Rollout**: advisory for about two weeks. Run it on main a few times to see the real
chance-failure rate, set the threshold from that, then the author makes it a required
check in branch protection (the author changes repo settings, not the builder).

**When it runs**: the workflow runs on every PR (so a required check never goes
missing) and decides inside the job: Claude runs only when the PR touches `skills/**`,
`src/edit_twin_mcp/server.py`, `uv.lock`, `pyproject.toml` or `evals/**`; otherwise it
passes at once. Manual dispatch runs it on any branch. Skips (neutral) without the
secret, which covers fork and Dependabot PRs; the author runs Dependabot bumps by hand
when they touch speech engines or `mcp`.

**Model**: Claude Sonnet 5.5 (uses less Pro allowance than Opus), overridable on manual
dispatch.

### Growing the cases

From the "evals in production" lesson: turn real failures into cases. When a real edit
goes wrong (often noticed while fixing a rough cut by hand before `learn_from_edit`), add
a case built from word timings and the correction only, never the footage or words. A
process note; nothing to build now.

## Left to the builder

- Style key names in the fixture `style.json`: match what `style.py` reads.
- Exact fixture timings and words, as long as the ground truth above is covered.
- How graders map transcript words to the output timeline (reuse `fcpxml.py` /
  `captions.py` mapping where possible rather than re-implementing it).
- Turn cap and per-case timeout values.
- Comment formatting, and whether to update the existing comment or post a new one each run.
