#!/usr/bin/env node
// Solve a reCAPTCHA v2 image challenge, or report Google's verdict. Needs Node.js 18+
// and SOLVECHA_API_KEY.
//
//   node solve_recaptcha.mjs --task "Select all images with buses" --grid 3x3 --image grid.png
//   node solve_recaptcha.mjs --report JOB_ID --verdict accepted --grid 3x3
import { readFile } from "node:fs/promises";
import { parseArgs } from "node:util";
import { inflateSync } from "node:zlib";

const API = (process.env.SOLVECHA_API_URL ?? "https://api.solvecha.com").replace(/\/$/, "");
const ERRORS = {
  9: "temporary error or unsolvable image: retry once with a fresh screenshot",
  10: "invalid request: check task, grid and image",
  11: "rate limit: wait 30 seconds",
  15: "wrong or missing API key",
  16: "out of credit: ask the user to top up; do not retry",
};
// Printed to stderr after an answer. Agents that solve their own clicks again unselect the right tiles.
const CLICK_HINT =
  "Hint: click each tile once. 4x4: then press Verify (or Next / Skip) and do not solve the same picture again. " +
  "A blue check mark means the tile is already selected: never send a picture that shows your own clicks, " +
  "and never click a selected tile again, because a second click unselects it.";

const PNG_SIGNATURE = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
const PNG_CHANNELS = { 0: 1, 2: 3, 4: 2, 6: 4 }; // PNG colour type: bytes per pixel at 8 bits
const MAX_CHECKED_PIXELS = 4_000_000; // a larger picture is no grid; do not spend seconds on it
const NEARLY_WHITE = 245; // every colour channel at or above this value
const WHITE_TILE_SHARE = 0.97; // a cell with this share of nearly white pixels is not loaded yet

const { values } = parseArgs({
  options: {
    task: { type: "string" }, grid: { type: "string" }, image: { type: "string", multiple: true },
    force: { type: "boolean", default: false }, // send the picture even if a tile is still white
    timeout: { type: "string", default: "45" }, report: { type: "string" }, verdict: { type: "string" },
  },
});
const key = process.env.SOLVECHA_API_KEY;
const fail = (message) => { console.error(JSON.stringify({ error: message })); process.exit(1); };
if (!key) fail("SOLVECHA_API_KEY is not set. Create a key at https://solvecha.com/dashboard?utm_source=skill&utm_medium=script&utm_campaign=solvecha-skill");

async function call(method, path, body) {
  const response = await fetch(API + path, {
    method,
    headers: { Authorization: `Bearer ${key}`, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  return response.json().catch(() => ({ error: 9, message: `HTTP ${response.status}` }));
}

// For error 10 the API message says which field is wrong. For the other codes our own advice is better.
function errorText({ error, message }) {
  return `Solvecha error ${error}: ${error === 10 && message ? message : (ERRORS[error] ?? message)}`;
}

// Returns the pixels of a plain 8-bit PNG, or null for every other form.
function readPng(data) {
  if (!data.subarray(0, 8).equals(PNG_SIGNATURE)) return null;
  let header, raw;
  const packed = [];
  try {
    for (let at = 8; at < data.length; at += data.readUInt32BE(at) + 12) {
      const kind = data.toString("latin1", at + 4, at + 8);
      const chunk = data.subarray(at + 8, at + 8 + data.readUInt32BE(at));
      if (kind === "IHDR") {
        header = { width: chunk.readUInt32BE(0), height: chunk.readUInt32BE(4), depth: chunk[8], colour: chunk[9], interlaced: chunk[12] };
      } else if (kind === "IDAT") packed.push(chunk);
    }
    const pixels = header.width * header.height;
    if (header.depth !== 8 || header.interlaced || !PNG_CHANNELS[header.colour] || !pixels || pixels > MAX_CHECKED_PIXELS) return null;
    raw = inflateSync(Buffer.concat(packed), { maxOutputLength: (header.width * PNG_CHANNELS[header.colour] + 1) * header.height });
  } catch {
    return null;
  }
  const { width, height } = header;
  const channels = PNG_CHANNELS[header.colour];
  const stride = width * channels;
  if (raw.length !== (stride + 1) * height) return null;
  const pixels = Buffer.alloc(stride * height);
  for (let y = 0; y < height; y++) {
    const method = raw[y * (stride + 1)];
    if (method > 4) return null;
    for (let i = 0; i < stride; i++) { // undo the PNG row filter
      const at = y * stride + i;
      const left = i >= channels ? pixels[at - channels] : 0;
      const up = y ? pixels[at - stride] : 0;
      const corner = y && i >= channels ? pixels[at - stride - channels] : 0;
      let guess = 0;
      if (method === 1) guess = left;
      else if (method === 2) guess = up;
      else if (method === 3) guess = (left + up) >> 1;
      else if (method === 4) {
        const [toLeft, toUp, toCorner] = [Math.abs(up - corner), Math.abs(left - corner), Math.abs(left + up - 2 * corner)];
        guess = toLeft <= toUp && toLeft <= toCorner ? left : toUp <= toCorner ? up : corner;
      }
      pixels[at] = raw[y * (stride + 1) + 1 + i] + guess;
    }
  }
  return { width, height, channels, pixels };
}

// Counts the cells of a side x side grid that are still white. 0 when the picture cannot be checked.
function whiteTiles(data, side) {
  const picture = readPng(data);
  if (!picture) return 0;
  const { width, height, channels, pixels } = picture;
  const colours = channels % 2 ? channels : channels - 1; // without alpha
  const edge = (index, size) => Math.floor((index * size) / side);
  let white = 0;
  for (let cell = 0; cell < side * side; cell++) {
    const [line, column] = [Math.floor(cell / side), cell % side];
    let total = 0, nearlyWhite = 0;
    for (let y = edge(line, height); y < edge(line + 1, height); y++) {
      for (let x = edge(column, width); x < edge(column + 1, width); x++) {
        const at = (y * width + x) * channels;
        total++;
        if (pixels.subarray(at, at + colours).every((value) => value >= NEARLY_WHITE)) nearlyWhite++;
      }
    }
    if (total && nearlyWhite >= WHITE_TILE_SHARE * total) white++;
  }
  return white;
}

if (values.report) {
  if (!values.verdict || !values.grid) fail("--report needs --verdict and --grid");
  console.log(JSON.stringify(await call("POST", "/v1/feedback", { job_id: values.report, verdict: values.verdict, grid: values.grid })));
  process.exit(0);
}
if (!values.task || !values.grid || !values.image?.length) fail("--task, --grid and --image are required");
const pictures = await Promise.all(values.image.map((file) => readFile(file)));
if (!values.force) {
  const side = parseInt(values.grid, 10);
  const white = pictures.reduce((sum, picture) => sum + whiteTiles(picture, side), 0);
  if (white) {
    fail(`${white} of ${side * side * pictures.length} tiles ${white === 1 ? "is" : "are"} still white. ` +
      "Wait 2 to 3 seconds until all pictures are shown, then take a new picture.");
  }
}
const images = pictures.map((picture) => picture.toString("base64"));
const job = await call("POST", "/v1/recognition/recaptcha", { task: values.task, grid: values.grid, image_data: images });
if (!("data" in job)) fail(errorText(job));
const deadline = Date.now() + Number(values.timeout) * 1000;
while (Date.now() < deadline) {
  await new Promise((resolve) => setTimeout(resolve, 1000));
  const answer = await call("GET", `/v1/recognition/recaptcha?id=${encodeURIComponent(job.data)}`);
  if (answer.error === 14) continue; // still working
  if ("data" in answer) {
    const tiles = answer.data.flatMap((picked, i) => (picked ? [i + 1] : []));
    console.log(JSON.stringify({ job_id: job.data, selected_tiles: tiles, answer: answer.data }));
    console.error(CLICK_HINT);
    process.exit(0);
  }
  fail(errorText(answer));
}
fail(`no answer in ${values.timeout} seconds (job ${job.data})`);
