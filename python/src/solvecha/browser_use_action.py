# No "from __future__ import annotations" here: Browser Use 0.x reads the real
# annotation objects to inject its browser_session argument.
import json
from pathlib import Path
from typing import Any, Optional

from browser_use import ActionResult, Tools

from .client import AsyncSolvecha
from .core import CHECK_MARK_RULE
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

# Browser Use 1.0 actions get no browser access, so the agent saves the image. A full-page
# screenshot gives wrong tile numbers: the solver needs the challenge window alone.
SAVE_CHALLENGE_HELP = """Solve the reCAPTCHA v2 image challenge that is open in the browser. Send only the challenge \
window, never the whole page: the tile numbers depend on it. Save it with this Python code and pass the printed path:

import base64, os
box = js('const r = document.querySelector("iframe[src*=bframe]").getBoundingClientRect(); return {x: r.x, y: r.y, width: r.width, height: r.height, scale: 1}')
open('challenge.png', 'wb').write(base64.b64decode(cdp('Page.captureScreenshot', format='png', clip=box)['data']))
print(os.path.abspath('challenge.png'))

Also pass the instruction text (e.g. 'Select all images with buses') and the grid ('3x3' or '4x4'). Returns the tile \
numbers to click, counted from 1, left to right, top to bottom, and a job id. Click those tiles. When clicked tiles fade \
and new images appear, or a new challenge opens, save a new image and call this action again before you press Verify.
""" + CHECK_MARK_RULE

RESULT_TEXT = "Click tiles {tiles} ({positions}), then press Verify. job_id={job_id}"


def _result_text(result: Any) -> str:
    if not result.tiles:
        return f"No tile matches. Press Skip (or Verify if there is no Skip button). job_id={result.job_id}"
    return RESULT_TEXT.format(tiles=result.tiles, positions="; ".join(result.positions), job_id=result.job_id)


def register(client: AsyncSolvecha, tools: Optional[Any] = None) -> Any:
    tools = tools or Tools()
    if BrowserSession is None:
        return _register_1x(client, tools)
    return _register_0x(client, tools)


def _register_1x(client: AsyncSolvecha, tools: Any) -> Any:
    """Browser Use 1.0: the agent drives the browser in Python and takes the screenshot itself."""

    @tools.action(SAVE_CHALLENGE_HELP)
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
            "counted from 1, left to right, top to bottom, and a job id. " + CHECK_MARK_RULE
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
