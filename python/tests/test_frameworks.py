"""Build the tools with each real framework. Skipped when the framework is not installed."""
import base64
import json

import httpx
import pytest

from solvecha import AsyncSolvecha, Solvecha
from solvecha.core import CHECK_MARK_RULE
from solvecha.tools import (
    TOOL_SPECS,
    browser_use_tools,
    crewai_tools,
    functions,
    langchain_tools,
    llamaindex_tools,
    openai_agents_tools,
)
from test_client import KEY, PNG, FakeAPI


def make():
    return Solvecha(KEY, http=httpx.Client(transport=httpx.MockTransport(FakeAPI())), poll_interval=0)


def test_check_mark_rule_is_in_the_grid_tool():
    spec = next(s for s in TOOL_SPECS if s["name"] == "solve_recaptcha_grid")
    assert CHECK_MARK_RULE in spec["description"]
    assert CHECK_MARK_RULE in functions(make())["solve_recaptcha_grid"].__doc__


def test_langchain():
    pytest.importorskip("langchain_core")
    tools = {t.name: t for t in langchain_tools(make())}
    assert set(tools) == {"solve_recaptcha_grid", "solve_text_captcha", "get_account_status", "report_result"}
    assert CHECK_MARK_RULE in tools["solve_recaptcha_grid"].description
    out = tools["solve_recaptcha_grid"].invoke({"task": "t", "grid": "3x3", "image": PNG})
    assert out["selected_tiles"] == [2, 4, 5]
    assert tools["solve_recaptcha_grid"].args["grid"]["type"] == "string"


def test_llamaindex():
    pytest.importorskip("llama_index.core")
    tools = {t.metadata.name: t for t in llamaindex_tools(make())}
    out = tools["solve_recaptcha_grid"](task="t", grid="3x3", image=PNG)
    assert "[2, 4, 5]" in str(out)


def test_crewai():
    pytest.importorskip("crewai")
    tools = {t.name: t for t in crewai_tools(make())}
    assert any("solve_recaptcha_grid" in n.replace(" ", "_").lower() for n in tools)
    tool = next(t for n, t in tools.items() if "recaptcha" in n.lower())
    assert "[2, 4, 5]" in str(tool.run(task="t", grid="3x3", image=PNG))


def test_openai_agents():
    pytest.importorskip("agents")
    tools = openai_agents_tools(make())
    names = {t.name for t in tools}
    assert "solve_recaptcha_grid" in names
    schema = next(t for t in tools if t.name == "solve_recaptcha_grid").params_json_schema
    assert set(schema["required"]) == {"task", "grid", "image"}


def async_client():
    return AsyncSolvecha(KEY, http=httpx.AsyncClient(transport=httpx.MockTransport(FakeAPI())), poll_interval=0)


async def test_browser_use_empty_answer_says_skip(tmp_path):
    pytest.importorskip("browser_use")
    from solvecha.browser_use_action import _result_text
    from solvecha.results import GridResult

    assert _result_text(GridResult(job_id="j", grid="3x3", answer=[False] * 9)).startswith("No tile matches. Press Skip")


def browser_use_1x():
    pytest.importorskip("browser_use")
    from solvecha.browser_use_action import BrowserSession

    return BrowserSession is None


async def test_browser_use_0x_action_is_registered():
    if browser_use_1x():
        pytest.skip("Browser Use 1.0 is installed")
    tools = browser_use_tools(async_client())
    assert CHECK_MARK_RULE in tools.registry.registry.actions["solve_recaptcha_in_tab"].description


async def test_browser_use_1x_action_solves_a_saved_screenshot(tmp_path):
    if not browser_use_1x():
        pytest.skip("Browser Use 0.x is installed")
    tools = browser_use_tools(async_client())
    tool = next(t for t in tools.functions if t.name == "solve_recaptcha_image")
    assert set(tool.function_schema.json_schema["required"]) == {"task", "grid", "image_path"}
    shot = tmp_path / "shot.png"
    shot.write_bytes(base64.b64decode(PNG))
    out = await tool.function(task="Select all images with buses", grid="3x3", image_path=str(shot))
    assert out.extracted_content.startswith("Click tiles [2, 4, 5]")
    assert "iframe[src*=bframe]" in tool.description
    assert CHECK_MARK_RULE in tool.description
    missing = await tool.function(task="t", grid="3x3", image_path=str(tmp_path / "nope.png"))
    assert "No image file" in missing.error
