#!/usr/bin/env python3
"""Solve a reCAPTCHA v2 image challenge, or report Google's verdict.

Needs SOLVECHA_API_KEY. Uses only the Python standard library.

  solve_recaptcha.py --task "Select all images with buses" --grid 3x3 --image grid.png
  solve_recaptcha.py --report JOB_ID --verdict accepted --grid 3x3
"""
import argparse
import base64
import json
import os
import struct
import sys
import time
import urllib.error
import urllib.request
import zlib

API = os.environ.get("SOLVECHA_API_URL", "https://api.solvecha.com").rstrip("/")
ERRORS = {
    9: "temporary error or unsolvable image: retry once with a fresh screenshot",
    10: "invalid request: check task, grid and image",
    11: "rate limit: wait 30 seconds",
    15: "wrong or missing API key",
    16: "out of credit: ask the user to top up; do not retry",
}

# Printed to stderr after an answer. Agents that solve their own clicks again unselect the right tiles.
CLICK_HINT = (
    "Hint: click each tile once. 4x4: then press Verify (or Next / Skip) and do not solve the same picture again. "
    "A blue check mark means the tile is already selected: never send a picture that shows your own clicks, "
    "and never click a selected tile again, because a second click unselects it."
)

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_CHANNELS = {0: 1, 2: 3, 4: 2, 6: 4}  # PNG colour type: bytes per pixel at 8 bits
MAX_CHECKED_PIXELS = 4_000_000  # a larger picture is no grid; do not spend seconds on it
NEARLY_WHITE = 245  # every colour channel at or above this value
WHITE_TILE_SHARE = 0.97  # a cell with this share of nearly white pixels is not loaded yet


def call(method, path, key, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(API + path, data=data, method=method)
    request.add_header("Authorization", "Bearer " + key)
    request.add_header("User-Agent", "solvecha-skill/1.0")  # the default Python-urllib agent is blocked by Cloudflare
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        try:
            return json.load(error)
        except ValueError:
            return {"error": 9, "message": f"HTTP {error.code}"}


def error_text(answer):
    """For error 10 the API message says which field is wrong. For the other codes our own advice is better."""
    code = answer.get("error")
    message = answer.get("message")
    text = message if code == 10 and message else ERRORS.get(code, message)
    return f"Solvecha error {code}: {text}"


def read_png(data):
    """Return (width, height, channels, rows) of a plain 8-bit PNG, or None for every other form."""
    if data[:8] != PNG_SIGNATURE:
        return None
    header, packed, at = None, b"", 8
    try:
        while at < len(data):
            length, kind = struct.unpack(">I4s", data[at:at + 8])
            chunk = data[at + 8:at + 8 + length]
            if kind == b"IHDR":
                header = struct.unpack(">IIBBBBB", chunk)
            elif kind == b"IDAT":
                packed += chunk
            at += length + 12
        width, height, depth, colour, _, _, interlaced = header
        channels = PNG_CHANNELS.get(colour)
        if depth != 8 or interlaced or not channels or not 0 < width * height <= MAX_CHECKED_PIXELS:
            return None
        stride = width * channels
        raw = zlib.decompressobj().decompress(packed, (stride + 1) * height)
    except (struct.error, TypeError, zlib.error):
        return None
    if len(raw) != (stride + 1) * height:
        return None
    rows, above = [], bytearray(stride)
    for start in range(0, len(raw), stride + 1):
        method, row = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        if method > 4:
            return None
        for i in range(stride if method else 0):  # undo the PNG row filter
            left = row[i - channels] if i >= channels else 0
            up = above[i]
            if method == 1:
                guess = left
            elif method == 2:
                guess = up
            elif method == 3:
                guess = (left + up) >> 1
            else:
                corner = above[i - channels] if i >= channels else 0
                to_left, to_up, to_corner = abs(up - corner), abs(left - corner), abs(left + up - 2 * corner)
                guess = left if to_left <= to_up and to_left <= to_corner else up if to_up <= to_corner else corner
            row[i] = (row[i] + guess) & 255
        rows.append(row)
        above = row
    return width, height, channels, rows


def white_tiles(data, side):
    """Count the cells of a side x side grid that are still white. 0 when the picture cannot be checked."""
    picture = read_png(data)
    if not picture:
        return 0
    width, height, channels, rows = picture
    colours = channels if channels == 1 or channels == 3 else channels - 1  # without alpha
    white = 0
    for line in range(side):
        for column in range(side):
            total = nearly_white = 0
            for row in rows[line * height // side:(line + 1) * height // side]:
                for x in range(column * width // side, (column + 1) * width // side):
                    total += 1
                    nearly_white += min(row[x * channels:x * channels + colours]) >= NEARLY_WHITE
            white += total > 0 and nearly_white >= WHITE_TILE_SHARE * total
    return white


def fail(message):
    print(json.dumps({"error": message}), file=sys.stderr)
    sys.exit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--task")
    parser.add_argument("--grid", choices=["3x3", "4x4", "1x1"])
    parser.add_argument("--image", action="append", help="PNG/JPEG file; repeat for several 1x1 tiles")
    parser.add_argument("--force", action="store_true", help="send the picture even if a tile is still white")
    parser.add_argument("--timeout", type=int, default=45)
    parser.add_argument("--report", metavar="JOB_ID")
    parser.add_argument("--verdict", choices=["accepted", "rejected"])
    args = parser.parse_args()

    key = os.environ.get("SOLVECHA_API_KEY", "")
    if not key:
        fail("SOLVECHA_API_KEY is not set. Create a key at https://solvecha.com/dashboard?utm_source=skill&utm_medium=script&utm_campaign=solvecha-skill")

    if args.report:
        if not (args.verdict and args.grid):
            fail("--report needs --verdict and --grid")
        answer = call("POST", "/v1/feedback", key, {"job_id": args.report, "verdict": args.verdict, "grid": args.grid})
        print(json.dumps(answer))
        return

    if not (args.task and args.grid and args.image):
        fail("--task, --grid and --image are required")
    pictures = []
    for path in args.image:
        with open(path, "rb") as handle:
            pictures.append(handle.read())
    if not args.force:
        side = int(args.grid[0])
        white = sum(white_tiles(picture, side) for picture in pictures)
        if white:
            fail(
                f"{white} of {side * side * len(pictures)} tiles {'is' if white == 1 else 'are'} still white. "
                "Wait 2 to 3 seconds until all pictures are shown, then take a new picture."
            )
    images = [base64.b64encode(picture).decode() for picture in pictures]
    job = call("POST", "/v1/recognition/recaptcha", key, {"task": args.task, "grid": args.grid, "image_data": images})
    if "data" not in job:
        fail(error_text(job))
    deadline = time.time() + args.timeout
    while time.time() < deadline:
        time.sleep(1)
        answer = call("GET", f"/v1/recognition/recaptcha?id={job['data']}", key)
        if answer.get("error") == 14:  # still working
            continue
        if "data" in answer:
            tiles = [i + 1 for i, picked in enumerate(answer["data"]) if picked]
            print(json.dumps({"job_id": job["data"], "selected_tiles": tiles, "answer": answer["data"]}), flush=True)
            print(CLICK_HINT, file=sys.stderr)
            return
        fail(error_text(answer))
    fail(f"no answer in {args.timeout} seconds (job {job['data']})")


if __name__ == "__main__":
    main()
