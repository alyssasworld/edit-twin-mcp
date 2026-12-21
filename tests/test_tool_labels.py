"""The safety labels (MCP tool annotations) every tool carries, and a check that the
"read-only" ones really change nothing."""

from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from test_workflow import make_media, make_project, stub_transcript  # noqa: E402

READ_ONLY = """fcp_status fcp_library_overview fcp_screenshot find_fcpxml_files get_timeline list_markers
probe_media find_silences transcribe find_repeats list_fonts get_style measure_loudness validate_timeline
preview_frame""".split()

DESTRUCTIVE = """fcp_export_project fcp_menu fcp_shortcut open_timeline cut_ranges keep_ranges delete_clip
trim_clip remove_markers edit_title copy_effects remove_effects remove_silences apply_look save_look
apply_audio_style save_audio_style save_caption_style update_style learn_from_edit add_captions
remove_captions export_srt render_preview save_timeline send_to_final_cut""".split()

BARE = """fcp_launch fcp_import_xml fcp_go_to split_clip move_clip add_marker add_title set_volume
enable_clip insert_media normalize_audio fit_to_timeline compare_engines undo redo""".split()


def label_of(annotations) -> str:
    if annotations is None:
        return "no label"
    if annotations.read_only_hint:
        return "read-only"
    # a missing destructive_hint isn't "bare": clients then assume the tool is destructive
    return {True: "destructive", False: "bare"}.get(annotations.destructive_hint, "destructive_hint missing")


def test_every_tool_has_the_label_it_should():
    from edit_twin_mcp.server import mcp
    shown = {tool.name: label_of(tool.annotations) for tool in asyncio.run(mcp.list_tools())}
    expected = {**dict.fromkeys(READ_ONLY, "read-only"), **dict.fromkeys(DESTRUCTIVE, "destructive"),
                **dict.fromkeys(BARE, "bare")}
    problems = [f"{name}: label is '{shown.get(name, 'missing tool')}', expected '{label}'"
                for name, label in expected.items() if shown.get(name) != label]
    problems += [f"{name}: new tool with no label here. Decide read-only / destructive / bare "
                 f"(see the tool() docstring in server.py), put it in the matching list in this file"
                 for name in shown if name not in expected]
    assert not problems, "\n" + "\n".join(problems)


def _without_layout_whitespace(root) -> bytes:
    """validate_timeline re-indents the XML in memory (save does); that is layout, not an edit."""
    copy = ET.fromstring(ET.tostring(root))
    for element in copy.iter():
        element.text = element.text if element.text and element.text.strip() else None
        element.tail = element.tail if element.tail and element.tail.strip() else None
    return ET.tostring(copy)


def _fingerprint(server, work: str, project: str) -> dict:
    """Everything a read-only tool must leave alone."""
    timeline = server._state["tl"]
    visible_files = {}
    for folder, subfolders, names in os.walk(work):
        subfolders[:] = [d for d in subfolders if d != ".transcripts"]
        for name in names:
            with open(os.path.join(folder, name), "rb") as fh:
                visible_files[os.path.relpath(os.path.join(folder, name), work)] = hashlib.sha256(fh.read()).hexdigest()
    with open(os.path.join(project, "Info.fcpxml"), "rb") as fh:
        project_file = fh.read()
    return {"timeline": _without_layout_whitespace(timeline.root), "undo": list(timeline.history),
            "redo": list(timeline.redo_stack), "working folder": visible_files, "project file": project_file}


def test_read_only_tools_change_nothing(tmp_path, monkeypatch):
    from edit_twin_mcp import server
    monkeypatch.setenv("EDIT_TWIN_ASR", "whisper")      # so the stub transcript is used, as in test_workflow
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(server, "WORK_DIR", str(work))
    media = make_media(str(tmp_path / "media"))
    stub_transcript(str(work), media["talk"])
    project = make_project(str(tmp_path / "Reel.fcpxmld"), media["talk"], "Reel")

    server.open_timeline(project)
    server.update_style(add_note="a saved style to compare")       # so there is a saved style
    server.cut_ranges([[1.0, 2.0]])                                # so there is an undo history
    extra_arguments = {"probe_media": {"path": media["talk"]}, "find_fcpxml_files": {"folder": str(tmp_path)},
                       "preview_frame": {"time": "0.5"}}
    tools_to_run = [name for name in READ_ONLY if not name.startswith("fcp_")]
    assert set(extra_arguments) <= set(tools_to_run)

    before = _fingerprint(server, str(work), project)
    for name in tools_to_run:
        getattr(server, name)(**extra_arguments.get(name, {}))
        assert _fingerprint(server, str(work), project) == before, f"read-only tool '{name}' changed something"
