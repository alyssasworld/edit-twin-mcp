# Changelog

## 0.2.0 (beta)
- Safety labels on all 56 tools (read-only, destructive, or neither), so Claude and other MCP clients can tell which tools only look, which could remove or overwrite something, and which just make changes. A test keeps every tool labelled and checks the read-only ones change nothing.
- Fix: outlined captions came out hollow in Final Cut Pro (outline only, no fill). The outline width is now always written so the fill stays, and a width of 0 means no outline.
- Fix: after a small edit ("only the pauses", "cut the retake"), Claude sometimes saved the project as a file instead of sending it to Final Cut Pro. The server's instructions now tell it to always finish by sending.
- Security: `filelock` 4.3.0, used by the speech packages, fixes 30 published advisories (25 low, 5 medium).

## 0.1.0 (beta)
- Eval gates: scripted scenarios (Layer A) run on every PR; a Claude-in-the-loop eval (Layer B) runs on PRs that touch skills, tool descriptions or dependencies, comments a score and fails below the threshold. Advisory for now.
- Install with uv: `install.sh` and CI now use `uv sync --locked`, so everyone gets the exact package versions in `uv.lock`. The installer gets uv with Homebrew if it's missing, and uv fetches Python if needed. Python 3.11 or newer is now required (3.10 couldn't get the filelock security fixes). The lock moves to opentelemetry-api 1.45.2 and av 18.1.1 (18.1.0 was yanked).
- Parakeet speech-to-text (NVIDIA Parakeet TDT 0.6B v3 via `parakeet-mlx`). On Apple Silicon it's the new default (`auto`), for the 25 European languages it knows; Whisper is used on Intel Macs and for other languages. On the author's footage it caught 16 of 20 um/uh (Whisper: 7), made 46 word errors in 1,196 (Whisper: 79) and ran ~3.6x faster. Existing Whisper transcripts stay cached.
- Choosing the engine: `update_style` `engine` (`auto`/`whisper`/`parakeet`) and `language`; `./install.sh --engine whisper|parakeet|auto`, which saves `EDIT_TWIN_ASR` as a lock over the saved choice and skips installing Parakeet for `whisper`. The installer, `get_style` and the server log say which engine runs and why.
- `compare_engines`: transcribes the timeline with both engines and lists (or marks) the fillers only one of them found.
- Names: a saved vocabulary (`update_style` `add_vocabulary`) corrects close misspellings and spacing of your names in every transcript, with guards against changing real words; exact fixes can be saved too (`add_fixes`, `add_captions` `remember_fixes`). `transcribe` lists the corrections it made.
- Captions: fixes that match nothing are reported in `warnings`; the captions skill now checks punctuation and capitals in the dry run.
- Transcript-to-timeline mapping is engine-aware. Parakeet's word times scatter both ways at a cut, so the Whisper rule (judge a word by its last 0.3 s) dropped ~1 in 5 words after tight cuts, e.g. 51 of 264 on a polished reel. Parakeet words now go to the one clip they overlap most (padded 0.1 s), never two. Scored against what the kept audio actually says on four real edits: 31 words missing instead of 183, level with Whisper; Whisper's rule and results are unchanged.
- Fix: a one-word caption fix dropped punctuation before the word (`"cloud,"` -> `Claude,"`).
- Captions: `add_captions` places word-timed captions from the transcript as Final Cut Pro titles. Short form shows one word (or a few) at a time; long form shows subtitle lines measured in the chosen font to fit the frame (42 characters per line by default). Misheard words can be fixed first (`fixes`, `dry_run`).
- Caption styles: `save_caption_style` saves your styles, copied from a title you styled by hand (font, size, colour, position, animation) or described in words, with a default for short and long videos. Stored in `style.json`; no fonts are built in.
- Fonts: `list_fonts` finds installed fonts by loose name and reads their real family and face names from the font files. Fonts in your caption styles and in your hand-edited titles (`learn_from_edit`) are remembered as your fonts.
- Fix: words right after a tight cut were often left out of captions and transcripts, because Whisper starts a word that follows a pause too early and its midpoint fell in the cut pause. Words are now placed by the last part of the word.
- Lowercase caption styles keep acronyms ("AI") and the names in the style's `keep_caps` ("YouTube", "Wi-Fi") capitalised; split numbers ("10 000") join back up as "10,000"; `punctuation: "questions"` keeps only question marks.
- Vlogs get their own pause settings (`silence_long` in `style.json`), separate from reels. `learn_from_edit` saves calibrated pauses for the video's format, `find_silences` / `remove_silences` / `update_style` take a `format`, so learning from a hand-edited vlog no longer has to be kept out of the reel defaults (and the rough-cut skill no longer forces loose vlog pauses once yours are learned).
- `update_style` can remove notes that are out of date (`remove_note`).
- Rough-cut skill: check the transcript word by word for false starts and for ums and breaths the transcript missed, which `find_repeats` doesn't catch.
- `export_srt` writes an .srt of the edit for YouTube closed captions; `remove_captions` removes them again.
- New `/edit-twin-captions` skill, installed by `install.sh`.
- Fix: Apple's DTD check failed whenever Final Cut Pro's path contained spaces (always, in a normal install), so rough cuts were never imported.
- Installer: finds Homebrew's Python on Intel Macs; re-running it updates the rough-cut skill.
- README: full list of prerequisites, downloads, files written, settings, privacy and uninstall.
- Rough cuts in Final Cut Pro through FCPXML round trips: cut ranges, split, trim, move, delete.
- Local Whisper transcription with word timings that follow your edits; retake, stutter and filler finder.
- Pause removal with separate breathing room before and after speech.
- Style learning: compare Claude's cut with your hand-finished version, calibrate pause settings, save your audio chain and look.
- Saved looks applied as a full-length Adjustment Clip; audio chain (gain + Loudness) applied to dialogue.
- Loudness metering (LUFS), previews, markers, titles, B-roll and music, copying effects.
- Live app control: export/import XML, menus, shortcuts, playhead, screenshots.
