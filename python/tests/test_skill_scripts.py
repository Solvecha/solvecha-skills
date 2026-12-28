"""Run the skill scripts against a local fake API: JSON on stdout, the click hint on stderr."""
import json
import os
import shutil
import struct
import subprocess
import sys
import threading
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parents[2] / "skills" / "solvecha" / "scripts"


RUNNERS = pytest.mark.parametrize("runner, script", [(sys.executable, "solve_recaptcha.py"), ("node", "solve_recaptcha.mjs")])
REASON = "Invalid request: image_data needs exactly one image for grid 3x3. See https://solvecha.com/docs/captcha-types/recaptcha"


class FakeAPI(BaseHTTPRequestHandler):
    def reply(self, body):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.server.posts += 1
        self.reply(self.server.job)

    def do_GET(self):
        self.reply({"data": [False, True] + [False] * 14})

    def log_message(self, *args):
        pass


@pytest.fixture
def api():
    server = HTTPServer(("127.0.0.1", 0), FakeAPI)
    server.job, server.posts = {"data": "job1"}, 0
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def solve(api, runner, script, image, *extra, grid="3x3"):
    if not shutil.which(runner):
        pytest.skip(f"{runner} is not installed")
    images = [part for path in (image if isinstance(image, list) else [image]) for part in ("--image", str(path))]
    return subprocess.run(
        [runner, str(SCRIPTS / script), "--task", "Select all images with buses", "--grid", grid, *images, *extra],
        env={**os.environ, "SOLVECHA_API_URL": f"http://127.0.0.1:{api.server_port}", "SOLVECHA_API_KEY": "test"},
        capture_output=True, text=True, timeout=120,
    )


def filter_row(method, row, above, channels):
    """The five PNG row filters, straight from the PNG specification."""
    out = bytearray()
    for i, value in enumerate(row):
        a = row[i - channels] if i >= channels else 0
        b = above[i]
        c = above[i - channels] if i >= channels else 0
        paeth = min((a, b, c), key=lambda near: abs(a + b - c - near))  # min keeps the order a, b, c on a tie
        out.append((value - [0, a, b, (a + b) // 2, paeth][method]) & 255)
    return bytes([method]) + bytes(out)


def grid_png(path, white=(), side=3, tile=20, channels=3, bit_depth=8):
    """A colourful side x side grid; the tiles in white (counted from 1) are blank. Uses all five row filters."""
    size = side * tile
    data, above = b"", bytes(size * channels)
    for y in range(size):
        row = bytearray()
        for x in range(size):
            blank = y // tile * side + x // tile + 1 in white
            row += bytes([255] * channels if blank else [(x * 7 + y * 13 + i * 50) % 200 for i in range(channels)])
        data += filter_row(y % 5, row, above, channels)
        above = row
    colour = {1: 0, 2: 4, 3: 2, 4: 6}[channels]

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    header = struct.pack(">IIBBBBB", size, size, bit_depth, colour, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(data)) + chunk(b"IEND", b""))
    return path


@RUNNERS
def test_answer_is_json_and_hint_goes_to_stderr(api, tmp_path, runner, script):
    done = solve(api, runner, script, grid_png(tmp_path / "grid.png", side=4), grid="4x4")
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {"job_id": "job1", "selected_tiles": [2], "answer": [False, True] + [False] * 14}
    assert len(done.stderr.splitlines()) == 1
    assert "do not solve the same picture again" in done.stderr
    assert "A blue check mark means the tile is already selected" in done.stderr


@RUNNERS
@pytest.mark.parametrize("channels", [1, 2, 3, 4])
@pytest.mark.parametrize("white, count", [((5,), "1 of 9 tiles is"), ((1, 9), "2 of 9 tiles are")])
def test_white_tile_is_not_sent(api, tmp_path, runner, script, channels, white, count):
    done = solve(api, runner, script, grid_png(tmp_path / "grid.png", white, channels=channels))
    assert done.returncode == 1
    assert done.stdout == ""
    assert json.loads(done.stderr) == {
        "error": f"{count} still white. Wait 2 to 3 seconds until all pictures are shown, then take a new picture."
    }
    assert api.posts == 0


@RUNNERS
def test_white_single_tile_is_not_sent(api, tmp_path, runner, script):
    tiles = [grid_png(tmp_path / f"{i}.png", white, side=1) for i, white in enumerate([(), (1,)])]
    done = solve(api, runner, script, tiles, grid="1x1")
    assert "1 of 2 tiles is still white" in done.stderr
    assert api.posts == 0


@RUNNERS
def test_force_sends_a_white_tile(api, tmp_path, runner, script):
    done = solve(api, runner, script, grid_png(tmp_path / "grid.png", (5,)), "--force")
    assert done.returncode == 0, done.stderr
    assert api.posts == 1


@RUNNERS
@pytest.mark.parametrize("channels", [1, 2, 3, 4])
def test_loaded_grid_is_sent(api, tmp_path, runner, script, channels):
    done = solve(api, runner, script, grid_png(tmp_path / "grid.png", channels=channels))
    assert done.returncode == 0, done.stderr
    assert api.posts == 1


@RUNNERS
@pytest.mark.parametrize("form", ["jpeg", "16-bit", "cut off", "empty"])
def test_other_picture_forms_skip_the_check(api, tmp_path, runner, script, form):
    image = grid_png(tmp_path / "grid.png", range(1, 10), bit_depth=16 if form == "16-bit" else 8)
    if form == "jpeg":
        image.write_bytes(b"\xff\xd8\xff\xe0 jpeg")
    elif form == "cut off":
        image.write_bytes(image.read_bytes()[:60])
    elif form == "empty":
        image.write_bytes(b"")
    done = solve(api, runner, script, image)
    assert done.returncode == 0, done.stderr
    assert api.posts == 1


@RUNNERS
@pytest.mark.parametrize("answer, text", [
    ({"error": 10, "message": REASON}, f"Solvecha error 10: {REASON}"),
    ({"error": 10}, "Solvecha error 10: invalid request: check task, grid and image"),
    ({"error": 16, "message": "Out of credit"}, "Solvecha error 16: out of credit: ask the user to top up; do not retry"),
])
def test_error_10_shows_the_reason_of_the_api(api, tmp_path, runner, script, answer, text):
    api.job = answer
    done = solve(api, runner, script, grid_png(tmp_path / "grid.png"))
    assert done.returncode == 1
    assert json.loads(done.stderr) == {"error": text}
