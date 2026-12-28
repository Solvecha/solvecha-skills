---
name: solvecha
description: "Captcha solving API: reCAPTCHA v2 image grids, text captchas, GeeTest slider and FunCAPTCHA. Free tier of 100 solves per day. Use when a browser task is blocked by a captcha."
license: MIT
compatibility: Needs a Solvecha API key in SOLVECHA_API_KEY and network access to api.solvecha.com. Works in Claude Code, Claude Desktop, OpenClaw and Hermes Agent.
metadata:
  author: solvecha
  version: "1.3"
  homepage: https://solvecha.com/docs/ai-agents
---

# Solvecha captcha solver

Solvecha answers image captchas. It returns an answer for the pictures you send. It does not return finished reCAPTCHA tokens, so the agent (or the browser extension) must click the tiles.

## 1. Check what is available

Work through this list and use the first way that applies.

1. **The Solvecha browser extension is loaded in the browser you control.** Do nothing. It reads reCAPTCHA image challenges, asks the API and clicks the tiles. Wait a few seconds and check whether the page moved on. See `references/extension-cdp.md` to set it up.
2. **An MCP server called `solvecha` is connected.** Use its tools:
   - `solve_recaptcha_grid` (`task`, `grid`, `images`) returns `selected_tiles`.
   - `solve_text_captcha`, `solve_geetest_slider`, `solve_funcaptcha` for the other types.
   - `get_account_status` shows the credit. `report_result` sends Google's verdict.
3. **Neither.** Run the scripts in `scripts/` (Python or Node.js) or call the REST API. They need `SOLVECHA_API_KEY`.

If no key exists, tell the user to create one at https://solvecha.com/dashboard?utm_source=skill&utm_medium=agent&utm_campaign=solvecha-skill (free tier: 100 successful solves a day). Never print the key.

## 2. Solve a reCAPTCHA image challenge

If a browser you control can load extensions, prefer the extension (`references/extension-cdp.md`). It handles all these rounds itself.

**Check-mark rule:** a blue round check mark on a tile means the tile is already selected. Never send a picture that shows your own clicks. Never click a selected tile again: a second click unselects it.

1. Read the instruction from `.rc-imageselect-instructions` inside the challenge iframe and pass it in full, for example "Select all images with buses Click verify once there are none left". Note the layout: `3x3` or `4x4`.
2. Take one picture of the tile table **before you click anything**. Take an element screenshot of the table, never a cut-out of the page.

   Playwright (Python):
   ```python
   challenge = page.frame_locator('iframe[src*="/bframe"]')
   table = challenge.locator("table.rc-imageselect-table-33, table.rc-imageselect-table-44, table.rc-imageselect-table-42").first
   table.wait_for()
   table.locator("td.rc-imageselect-tile img").evaluate_all(
       "imgs => Promise.all(imgs.map(img => img.complete || new Promise(done => { img.onload = img.onerror = done })))")
   page.wait_for_timeout(1500)  # the pictures fade in
   table.screenshot(path="grid.png")
   task = " ".join(challenge.locator(".rc-imageselect-instructions").inner_text().split())
   ```
   Playwright (Node.js):
   ```js
   const challenge = page.frameLocator('iframe[src*="/bframe"]');
   const table = challenge.locator("table.rc-imageselect-table-33, table.rc-imageselect-table-44, table.rc-imageselect-table-42").first();
   await table.waitFor();
   await table.locator("td.rc-imageselect-tile img").evaluateAll((imgs) =>
     Promise.all(imgs.map((img) => img.complete || new Promise((done) => { img.onload = img.onerror = done; }))));
   await page.waitForTimeout(1500); // the pictures fade in
   await table.screenshot({ path: "grid.png" });
   const task = (await challenge.locator(".rc-imageselect-instructions").innerText()).split(/\s+/).join(" ").trim();
   ```
   Browser tools without Playwright: scroll the challenge into view first. Then read the position of the iframe on the page and the position of the table inside the iframe (`getBoundingClientRect()`). Add both positions and use that box for the screenshot. If the tool counts in device pixels, multiply the box by `devicePixelRatio`.

   **Look at the picture before you send it.** It must show only the 3x3 or 4x4 tiles: no form, no blue header, no white tile. If it shows anything else, do not send it. Take a new picture.
3. Solve that picture once:
   ```bash
   python3 scripts/solve_recaptcha.py --task "Select all images with buses" --grid 3x3 --image grid.png
   # or: node scripts/solve_recaptcha.mjs --task "..." --grid 3x3 --image grid.png
   ```
   The script does not send a PNG with a tile that is still white. Wait 2 to 3 seconds, then take a new picture. Use `--force` only if you looked at the picture and the white tile is a real, loaded picture.

   The output is a JSON object with `selected_tiles` (counted from 1, left to right, top to bottom) and a `job_id`.
4. Click each tile in `selected_tiles` once. What comes next depends on the challenge:
   - **4x4, or 3x3 where clicked tiles keep their picture:** press Verify (or Next / Skip) now. Do not solve the same picture again.
   - **3x3 with "Click verify once there are none left":** clicked tiles fade out and new pictures fade in. Wait until the new pictures are fully shown (about 2 to 3 seconds). Then send only the new tiles, one `--image` per tile, with `--grid 1x1`. Here `selected_tiles` counts the pictures you sent, not the grid positions. Click the matches and repeat for the tiles that change. When `selected_tiles` is empty, press Verify.
5. After every round, send the verdict for each `job_id` (expected, free): `python3 scripts/solve_recaptcha.py --report JOB_ID --verdict accepted --grid 3x3`. Use the `--grid` value of that solve. `accepted` means the challenge was passed and closed. `rejected` means it was not: a new round appeared, or Google shows an error such as "Please try again". Pictures that fade in where you clicked are not a new round: report all jobs of that round after you press Verify.
6. If a new round with new pictures appears, start again at step 1. Google often asks for another round even after a correct answer; that is normal. If Google shows an error and the old picture with your check marks stays, do not solve it again: press the reload button to get a new challenge, then start again at step 1.

## 3. Other captcha types

| Type | API path | Send | Answer |
|---|---|---|---|
| Text captcha | `/v1/recognition/textcaptcha` | `image_data: [base64]` | `["K7m2Q"]` |
| GeeTest slider | `/v1/recognition/geetest` | `task: "slide"`, `image_data: [background, piece]` | `{"x": 42.5}` percent of the background width |
| FunCAPTCHA tiles | `/v1/recognition/funcaptcha` | `task`, `image_data: [grid]` | list of booleans |
| FunCAPTCHA match | `/v1/recognition/funcaptcha_match` | `task`, `image_data: [image]` | list of booleans |

Details: https://solvecha.com/docs/captcha-types/recaptcha and `references/api.md`.

## 4. Cost and errors

- A successful solve costs one credit: free tier first, then the prepaid balance ($0.10 per 1,000) or the plan quota. Failed solves cost nothing.
- Error `15`: wrong or missing key. Ask the user.
- Error `16`: out of credit. Tell the user to top up. Do not retry.
- Error `10`: the request is wrong. The message names the field and the expected form. Correct that, then send again.
- Error `11`: rate limit. Wait 30 seconds.
- Error `9`, or no answer in 45 seconds: retry once with a fresh screenshot that shows none of your own clicks.
- If Google shows an error twice in a row, stop and tell the user. Do not loop. A new round without an error is not a reason to stop.

## 5. Rules

- Use this only on sites where automation is allowed (https://solvecha.com/legal/acceptable-use).
- Never write the API key into files, logs or messages.
- Fewer captchas appear in a stealth browser such as CloakBrowser. Solvecha is not affiliated with CloakHQ.
