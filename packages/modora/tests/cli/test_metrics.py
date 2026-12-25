# SPDX-License-Identifier: Apache-2.0
"""P20.2: ``/web/metrics`` adds up the numbers of real worker processes."""

from __future__ import annotations

import os
import re
import signal
import socket
import subprocess
import sys
import sysconfig
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

TOKEN = "scrape-me"
REQUESTS = 40


def _get(url: str, token: str = "") -> tuple[int, str]:
    # each request on a connection of its own, so that they spread over the processes
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def _number(text: str, line: str) -> float:
    found = re.search(rf"^{re.escape(line)} (\S+)$", text, re.MULTILINE)
    assert found, f"no {line} in:\n{text}"
    return float(found[1])


@pytest.mark.slow
@pytest.mark.skipif(sys.platform == "win32", reason="signals and /proc")
def test_two_worker_processes_are_added_up(cli, db_urls, tmp_path: Path):
    url = db_urls("metered")
    cli("db", "init", "-d", url, "--admin-password", "admin-pw")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    shared = tmp_path / "tmp"
    shared.mkdir()
    process = subprocess.Popen(
        [sys.executable, "-c", "from modora.cli import main; main()", "run", "-d", url,
         "--port", str(port), "--workers", "2", "--no-build"],
        cwd=tmp_path, env={**os.environ, "MODORA_METRICS_TOKEN": TOKEN, "TMPDIR": str(shared)},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                if _get(f"{base}/web/ready")[0] == 200:
                    break
            except OSError:
                pass
            assert time.monotonic() < deadline and process.poll() is None, "it did not start"
            time.sleep(0.2)
        folder = next(shared.glob("modora-metrics-*"))
        assert folder.stat().st_mode & 0o077 == 0  # nobody else reads it
        for _ in range(REQUESTS):
            assert _get(f"{base}/web/database/list")[0] == 200
        assert _get(f"{base}/web/metrics", "wrong")[0] == 401
        status, text = _get(f"{base}/web/metrics", TOKEN)
        assert status == 200
        route = "/web/database/list"
        line = f'modora_http_requests_total{{method="GET",route="{route}",status="200"}}'
        assert _number(text, line) == REQUESTS
        assert _number(text, f'modora_http_request_seconds_count{{route="{route}"}}') == REQUESTS
        # both workers had a share of them, unless they are threads of one process
        files = {path.stem.split("-")[0]: path.read_bytes() for path in folder.glob("*.metrics")}
        assert all(route.encode() in data for data in files.values())
        threads = bool(sysconfig.get_config_var("Py_GIL_DISABLED"))
        assert len(files) == (1 if threads else 2)
        assert text.count("modora_process_memory_bytes{") == len(files)
        if threads or sys.platform != "linux":
            return
        # a worker that dies is replaced; what it had counted still counts
        os.kill(int(next(iter(files))), signal.SIGKILL)
        deadline = time.monotonic() + 20
        while len(list(folder.glob("*.metrics"))) < 3:
            assert time.monotonic() < deadline, "the worker was not replaced"
            time.sleep(0.2)
        assert _get(f"{base}{route}")[0] == 200
        status, text = _get(f"{base}/web/metrics", TOKEN)
        assert _number(text, line) == REQUESTS + 1
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    assert not list(shared.glob("modora-metrics-*"))
