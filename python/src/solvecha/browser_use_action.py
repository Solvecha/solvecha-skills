# No "from __future__ import annotations" here: Browser Use 0.x reads the real
# annotation objects to inject its browser_session argument.
import json
from pathlib import Path
from typing import Any, Optional

from browser_use import ActionResult, Tools

from .client import AsyncSolvecha
from .errors import SolvechaError

try:  # Browser Use 0.x passes the browser session to actions; 1.0 removed it (the import raises).
    from browser_use import BrowserSession
except ImportError:
    BrowserSession = None

FIND_CHALLENGE = """(() => {
    const f = document.querySelector('iframe[src*="recaptcha/api2/bframe"], iframe[src*="recaptcha/enterprise/bframe"]');
    if (!f) return null;
    const r = f.getBoundingClientRect();
    return r.width > 50 && r.height > 50 ? JSON.stringify({x: r.x, y: r.y, width: r.width, height: r.height}) : null;
})()"""

RESULT_TEXT = "Click tiles {tiles} ({positions}), then press Verify. job_id={job_id}"


def _result_text(result: Any) -> str:
    return RESULT_TEXT.format(tiles=result.tiles, positions="; ".join(result.positions), job_id=result.job_id)


def register(client: AsyncSolvecha, tools: Optional[Any] = None) -> Any:
    tools = tools or Tools()
    if BrowserSession is None:
        return _register_1x(client, tools)
    return _register_0x(client, tools)


def _register_1x(client: AsyncSolvecha, tools: Any) -> Any:
    """Browser Use 1.0: the agent drives the browser in Python and takes the screenshot itself."""

    @tools.action(
        "Solve the reCAPTCHA v2 image challenge that is open in the browser. First save a screenshot: "
        "screenshot() returns its file path; a screenshot cropped to the challenge iframe "
        "(iframe[src*='recaptcha'][src*='bframe']) works best. Pass that absolute path, the instruction text "
        "(e.g. 'Select all images with buses') and the grid ('3x3' or '4x4'). Returns the tile numbers to click, "
        "counted from 1, left to right, top to bottom, and a job id."
    )
    async def solve_recaptcha_image(task: str, grid: str, image_path: str) -> ActionResult:
        path = Path(image_path).expanduser()
        if not path.is_file():
            return ActionResult(error=f"No image file at {image_path}. Save a screenshot first and pass its path.")
        try:
            result = await client.solve_recaptcha(task, grid, path.read_bytes())
        except (SolvechaError, ValueError) as error:
            return ActionResult(error=str(error))
        return ActionResult(extracted_content=_result_text(result))

    return tools


def _register_0x(client: AsyncSolvecha, tools: Any) -> Any:
    """Browser Use 0.x: the action gets the browser session and screenshots the tab itself."""

    @tools.action(
        description=(
            "Solve the reCAPTCHA v2 image challenge that is open in the current tab. Pass the instruction text "
            "(e.g. 'Select all images with buses') and the grid ('3x3' or '4x4'). Returns the tile numbers to click, "
            "counted from 1, left to right, top to bottom, and a job id."
        )
    )
    async def solve_recaptcha_in_tab(task: str, grid: str, browser_session: BrowserSession) -> ActionResult:
        clip = None
        try:
            page = await browser_session.must_get_current_page()
            raw = await page.evaluate(FIND_CHALLENGE)
            if isinstance(raw, str) and raw not in ("", "null"):
                box = json.loads(raw)
                clip = {"x": box["x"], "y": box["y"], "width": box["width"], "height": box["height"], "scale": 1}
        except Exception:  # noqa: BLE001 - cropping is optional
            clip = None
        png = await browser_session.take_screenshot(clip=clip) if clip else await browser_session.take_screenshot()
        try:
            result = await client.solve_recaptcha(task, grid, png)
        except (SolvechaError, ValueError) as error:
            return ActionResult(error=str(error))
        return ActionResult(extracted_content=_result_text(result))

    return tools
