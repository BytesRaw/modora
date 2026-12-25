# SPDX-License-Identifier: Apache-2.0
"""P20.5: a server told to stop says so to the proxy, and serves on for a moment."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest


def _status(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except OSError:
        return 0


@pytest.mark.slow
@pytest.mark.skipif(sys.platform == "win32", reason="signals")
def test_a_server_that_stops_leaves_the_proxy_first(cli, db_urls, tmp_path):
    url = db_urls("stopping")
    cli("db", "init", "-d", url, "--admin-password", "admin-pw")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process = subprocess.Popen(
        [sys.executable, "-c", "from modora.cli import main; main()", "run", "-d", url,
         "--port", str(port), "--workers", "2", "--no-build"],
        cwd=tmp_path, env={**os.environ, "MODORA_STOP_DELAY": "3"},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 60
        while _status(f"{base}/web/ready") != 200:
            assert process.poll() is None and time.monotonic() < deadline
            time.sleep(0.2)
        process.send_signal(signal.SIGTERM)
        told = time.monotonic()
        while _status(f"{base}/web/ready") != 503:
            assert time.monotonic() < told + 2
            time.sleep(0.05)
        assert _status(f"{base}/web/health") == 200  # it still serves
        process.wait(timeout=30)
        assert time.monotonic() - told >= 3
    finally:
        process.kill()
        process.wait()
