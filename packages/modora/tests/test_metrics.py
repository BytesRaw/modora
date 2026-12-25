# SPDX-License-Identifier: Apache-2.0
"""P20.2: the numbers behind ``/web/metrics``."""

from __future__ import annotations

import subprocess
import sys

import pytest

from modora.metrics import Metrics, render


def test_numbers_of_processes_are_added_up(tmp_path):
    here = Metrics(tmp_path)
    here.request("GET", "/web/health", 200, 0.004, 0)
    here.request("GET", "/web/health", 200, 0.3, 2)
    here.add("modora_live_connections", value=3)
    code = (
        "import sys; from modora.metrics import Metrics; m = Metrics(sys.argv[1])\n"
        "m.request('GET', '/web/health', 200, 0.02, 5); m.request('GET', '', 404, 0.02, 0)\n"
        "m.add('modora_live_connections', value=7)"
    )  # it ends without close(), as when it is killed
    subprocess.run([sys.executable, "-c", code, str(tmp_path)], check=True)
    text = render(here.collect())
    assert 'modora_http_requests_total{method="GET",route="/web/health",status="200"} 3\n' in text
    assert 'modora_http_requests_total{method="GET",route="",status="404"} 1\n' in text
    assert 'modora_http_queries_total{route="/web/health"} 7\n' in text
    assert 'modora_http_request_seconds_bucket{route="/web/health",le="0.01"} 1\n' in text
    assert 'modora_http_request_seconds_bucket{route="/web/health",le="0.025"} 2\n' in text
    assert 'modora_http_request_seconds_bucket{route="/web/health",le="+Inf"} 3\n' in text
    assert 'modora_http_request_seconds_count{route="/web/health"} 3\n' in text
    if sys.platform != "win32":  # what a process that is gone had open is not open any more
        assert "modora_live_connections 3\n" in text
    here.close()
    here.request("GET", "/web/health", 200, 0.1, 0)  # after the end: nothing happens
    later = Metrics(tmp_path)
    numbers = later.collect()
    assert numbers["modora_live_connections",] == [0.0] or sys.platform == "win32"
    assert numbers["modora_http_queries_total", "route", "/web/health"] == [7.0]
    later.close()


def test_labels_are_escaped_and_a_full_file_is_no_error(monkeypatch, caplog):
    import modora.metrics as module

    monkeypatch.setattr(module, "SIZE", 400)
    metrics = Metrics()
    metrics.add("modora_jobs", "queue", 'a"b\\c\nd')
    for n in range(50):
        metrics.add("modora_jobs", "queue", f"q{n}")
    text = render(metrics.collect())
    assert 'modora_jobs{queue="a\\"b\\\\c\\nd"} 1' in text
    assert caplog.text.count("too many metrics") == 1


@pytest.mark.parametrize("threads", [8])
def test_updates_from_threads_are_not_lost(threads):
    from concurrent.futures import ThreadPoolExecutor

    metrics = Metrics()
    with ThreadPoolExecutor(threads) as pool:
        for _ in range(threads):
            pool.submit(lambda: [metrics.add("modora_live_connections") for _ in range(2000)])
    assert metrics.collect()["modora_live_connections",] == [threads * 2000.0]
