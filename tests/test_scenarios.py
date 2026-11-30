"""Layer A: the skills' tool sequences with fixed arguments, driven over MCP stdio and graded by evals.checks."""

import asyncio
import json
import os
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)

from evals.checks import ALL_CHECKS, check_captions, check_edit  # noqa: E402
from evals.fixtures import env_for, make_reel, make_vlog  # noqa: E402


async def scenario(fx, out_dir, fmt, caption_mode):
    env = {**os.environ, **env_for(fx), "PYTHONPATH": os.path.join(ROOT, "src")}
    params = StdioServerParameters(command=sys.executable, args=["-m", "edit_twin_mcp.server"], env=env)
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()

            async def call(name, args=None):
                res = await s.call_tool(name, args or {})
                text = next((c.text for c in res.content if c.type == "text"), "")
                assert not res.is_error, f"{name}: {text[:500]}"
                return json.loads(text)

            name = fx.project.rsplit("/", 1)[-1].removesuffix(".fcpxmld")
            await call("open_timeline", {"path": fx.project})
            reps = await call("find_repeats")
            cuts = [[x["remove_from"], x["remove_to"]] for x in reps["repeats"] + reps["fillers"]]
            await call("cut_ranges", {"ranges": cuts})
            if fmt == "short":
                await call("remove_silences", {"format": "short"})
            else:
                # pauses are re-found on the cut timeline; the scenery is above the threshold so never listed
                sil = await call("find_silences", {"format": "long"})
                await call("cut_ranges", {"ranges": sil["ranges"]})
            assert (await call("validate_timeline"))["ok"]
            cut = await call("save_timeline", {"project_name": f"{name} (rough cut)",
                                               "output_path": os.path.join(out_dir, "rough.fcpxmld")})
            assert check_edit(fx, cut["saved"], ALL_CHECKS) == []

            await call("add_captions", {"format": fmt})
            capt = await call("save_timeline", {"project_name": f"{name} (captions)",
                                                "output_path": os.path.join(out_dir, "captions.fcpxmld")})
            assert check_captions(fx, capt["saved"], caption_mode) == []


@pytest.mark.parametrize("maker,fmt,mode", [(make_reel, "short", "word"), (make_vlog, "long", "line")])
def test_rough_cut_and_captions(maker, fmt, mode, tmp_path):
    fx = maker(str(tmp_path))
    out = tmp_path / "out"
    out.mkdir()
    asyncio.run(scenario(fx, str(out), fmt, mode))
