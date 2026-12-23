"""Run the skill scripts against a local fake API: JSON on stdout, the click hint on stderr."""
import json
import os
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parents[2] / "skills" / "solvecha" / "scripts"


class FakeAPI(BaseHTTPRequestHandler):
    def reply(self, body):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.reply({"data": "job1"})

    def do_GET(self):
        self.reply({"data": [False, True] + [False] * 14})

    def log_message(self, *args):
        pass


@pytest.fixture
def api_url():
    server = HTTPServer(("127.0.0.1", 0), FakeAPI)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("runner, script", [(sys.executable, "solve_recaptcha.py"), ("node", "solve_recaptcha.mjs")])
def test_answer_is_json_and_hint_goes_to_stderr(api_url, tmp_path, runner, script):
    if not shutil.which(runner):
        pytest.skip(f"{runner} is not installed")
    image = tmp_path / "grid.png"
    image.write_bytes(b"png")
    done = subprocess.run(
        [runner, str(SCRIPTS / script), "--task", "Select all images with buses", "--grid", "4x4", "--image", str(image)],
        env={**os.environ, "SOLVECHA_API_URL": api_url, "SOLVECHA_API_KEY": "test"},
        capture_output=True, text=True, timeout=30,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {"job_id": "job1", "selected_tiles": [2], "answer": [False, True] + [False] * 14}
    assert len(done.stderr.splitlines()) == 1
    assert "do not solve the same picture again" in done.stderr
    assert "A blue check mark means the tile is already selected" in done.stderr
