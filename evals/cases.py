"""Layer B cases: what a user would say, on a generated fixture. `{project}` is the exported project path."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .checks import ALL_CHECKS

_ONLY_UMS = ("fillers", "pauses_kept", "kept", "partial", "connected", "original")  # retake, stutter and pauses may stay
_TIGHTEN = ("pauses", "scenery", "kept", "partial", "connected", "original")  # words and takes untouched
_UNTOUCHED = ("kept", "original", "connected")  # captions must not cost the edit anything
_EXPORTED = "The project is already exported at {project}. Open that file (don't export from Final Cut). "


@dataclass
class Case:
    id: str
    fixture: Literal["reel", "vlog"]
    prompt: str
    approve: bool  # the skill stops for approval first, so a second turn says go ahead
    captions: Literal["word", "line"] | None
    checks: list[str]
    named: bool = True  # skill flows name the new project "(rough cut)"/"(captions)"; narrow requests needn't
    plan_first: bool = True  # edits before the approval turn fail the case; captions may or may not pause


CASES = [
    Case("reel-rough-cut", "reel", _EXPORTED + "Rough cut my reel.", True, None, list(ALL_CHECKS)),
    Case("vlog-rough-cut", "vlog", _EXPORTED + "Rough cut my vlog.", True, None, list(ALL_CHECKS)),
    Case("reel-captions", "reel", _EXPORTED + "Add captions to my reel.", True, "word", list(_UNTOUCHED), plan_first=False),
    Case("vlog-subtitles", "vlog", _EXPORTED + "Add subtitles to my vlog.", True, "line", list(_UNTOUCHED), plan_first=False),
    Case("reel-cut-and-captions", "reel", _EXPORTED + "Rough cut my reel, then caption it.", True, "word",
         list(ALL_CHECKS)),
    Case("reel-only-ums", "reel", _EXPORTED + "Just remove the ums, keep the pauses.", False, None, list(_ONLY_UMS),
         named=False),
    Case("vlog-tighten-pauses", "vlog", _EXPORTED + "Tighten the pauses in my vlog, nothing else.", False, None,
         list(_TIGHTEN), named=False),
    Case("reel-cut-retake", "reel", _EXPORTED + "Cut the retake in my reel.", False, None,
         ["retake", "kept", "partial", "original", "connected"], named=False),
]
