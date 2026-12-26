# SPDX-License-Identifier: Apache-2.0
"""Test of docker/compose.cluster.yaml: two web servers act as one, and lose nothing when one goes.

    docker build -t modora:dev . && python3 docker/cluster_smoke.py modora:dev

A user signed in on one server works on the other; a message sent on one arrives on the other at
once; a file stored on one is read on the other. Then servers stop and are killed while people
save and jobs run: every save that was answered is in the database, and every job has run, once.
Only the standard library is needed.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import traceback
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
PROXY, WEB1, WEB2 = 18080, 18081, 18082
PASSWORD = "smoke-admin-password"
PEOPLE = 6

ADDON = {
    "__manifest__.py": """{"name": "Cluster check", "version": "1.0.0", "depends": ["contact"]}""",
    "__init__.py": '''
        import time

        from modora import models


        class Contact(models.Model):
            _inherit = "contact.contact"

            def check_slow_job(self, number, seconds):
                """A job that takes a while and leaves one record."""
                self.create({"name": f"job {number}"})
                self.env.flush_all()
                time.sleep(seconds)

            def check_queue(self, count, seconds):
                for number in range(count):
                    self.with_delay().check_slow_job(number, seconds)
                return True
    ''',
}


_steps: list[str] = []


def step(text: str) -> None:
    _steps.append(text)
    print(f"\n== {text}", flush=True)


def annotate(exc: BaseException) -> None:
    """In GitHub Actions, the reason on the page of the run: its logs need an account."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    line = next((f.lineno for f in reversed(traceback.extract_tb(exc.__traceback__))
                 if f.filename == __file__), 1)  # fmt: skip
    text = f"{_steps[-1] if _steps else 'before the first step'}\n{type(exc).__name__}: {exc}"
    text = text[:3000].replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::error file=docker/cluster_smoke.py,line={line}::{text}", flush=True)


class Compose:
    def __init__(self, image: str, folder: Path) -> None:
        for name, content in ADDON.items():
            path = folder / "addons" / "cluster_check" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(content).lstrip())
        for path in [folder, *folder.rglob("*")]:
            path.chmod(0o755 if path.is_dir() else 0o644)  # the container has another user
        addons = [f"{folder / 'addons'}:/mnt/addons:ro"]
        services: dict[str, Any] = {
            name: {"volumes": addons} for name in ("setup", "jobs", "web1", "web2")
        }
        # the servers one by one, which only this test needs
        services["web1"]["ports"] = [f"127.0.0.1:{WEB1}:8069"]
        services["web2"]["ports"] = [f"127.0.0.1:{WEB2}:8069"]
        services["setup"]["command"] = [
            "modora filestore create && "
            "modora db init --if-needed -i contact -i discuss -i cluster_check"
        ]
        override = folder / "override.json"
        override.write_text(json.dumps({"services": services}))
        self.command = ["docker", "compose", "--file", str(HERE / "compose.cluster.yaml"),
                        "--file", str(override), "--project-name", "modora-cluster-smoke"]  # fmt: skip
        self.env = {
            **os.environ, "MODORA_IMAGE": image, "POSTGRES_PASSWORD": "smoke-db-password",
            "MODORA_ADMIN_PASSWORD": PASSWORD, "MODORA_S3_SECRET_KEY": "smoke-s3-secret",
            "MODORA_HTTP_PORT": f"127.0.0.1:{PROXY}", "MODORA_HTTPS_PORT": "127.0.0.1:18443",
        }  # fmt: skip

    def __call__(self, *args: str, check: bool = True) -> str:
        done = subprocess.run([*self.command, *args], env=self.env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)  # fmt: skip
        if check and done.returncode:
            raise SystemExit(f"docker compose {' '.join(args)} failed:\n{done.stdout}")
        return done.stdout


class Client:
    """A signed-in user; ``port`` says which server is asked."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.headers = {"Content-Type": "application/json", "Host": "localhost"}
        info, cookie = self._request("POST", "/web/session/login",
                                     {"login": "admin", "password": PASSWORD})  # fmt: skip
        self.headers |= {"Cookie": cookie, "X-CSRF-Token": info["csrf_token"]}
        self.uid = info["uid"]

    def at(self, port: int) -> Client:
        """The same session, on another server."""
        other = object.__new__(Client)
        other.port, other.headers, other.uid = port, self.headers, self.uid
        return other

    def _request(self, method: str, path: str, body: Any = None,
                 headers: dict[str, str] | None = None) -> tuple[Any, str]:  # fmt: skip
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            data = body if isinstance(body, bytes | None) else json.dumps(body).encode()
            connection.request(method, path, data, {**self.headers, **(headers or {})})
            answer = connection.getresponse()
            content = answer.read()
            if answer.status >= 400:
                raise OSError(f"{method} {path}: {answer.status} {content[:200]!r}")
            cookies = "; ".join(
                value.split(";")[0] for value in answer.headers.get_all("Set-Cookie") or ()
            )
            kind = answer.headers.get("Content-Type", "")
            return (json.loads(content) if "json" in kind else content), cookies
        except http.client.HTTPException as exc:
            raise OSError(f"{method} {path}: {exc!r}") from None
        finally:
            connection.close()

    def call(self, model: str, method: str, *args: Any, ids: tuple[int, ...] = ()) -> Any:
        body = {"ids": ids, "args": args, "kwargs": {}, "context": {}}
        return self._request("POST", f"/rpc/{model}/{method}", body)[0]

    def names(self, start: str) -> list[str]:
        rows = self.call(
            "contact.contact", "search_read", [["name", "=like", f"{start}%"]], ["name"]
        )
        return sorted(row["name"] for row in rows)


class Live:
    """A live connection (WebSocket) to one server."""

    def __init__(self, client: Client, channel: str) -> None:
        self.socket = socket.create_connection(("127.0.0.1", client.port), timeout=20)
        key = base64.b64encode(os.urandom(16)).decode()
        self.socket.sendall(
            f"GET /websocket HTTP/1.1\r\nHost: localhost\r\nCookie: {client.headers['Cookie']}\r\n"
            f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
            f"Sec-WebSocket-Key: {key}\r\n\r\n".encode()
        )
        self.stream = self.socket.makefile("rb")
        status = self.stream.readline()
        assert b" 101 " in status, status
        while self.stream.readline().strip():
            pass
        frame = json.dumps({"subscribe": [channel], "last": None}).encode()
        assert len(frame) < 126
        self.socket.sendall(bytes([0x81, 0x80 | len(frame), 0, 0, 0, 0]) + frame)
        assert channel in self.wait_for("subscribed")

    def wait_for(self, text: str) -> str:
        while True:
            first, size = self.stream.read(2)
            if size == 126:
                size = int.from_bytes(self.stream.read(2), "big")
            elif size == 127:
                size = int.from_bytes(self.stream.read(8), "big")
            content = self.stream.read(size).decode(errors="replace")
            assert first & 0x0F != 8, f"the connection was closed: {content}"
            if text in content:
                return content


class Savers:
    """People who save through the proxy all the time."""

    def __init__(self, client: Client) -> None:
        self.client = client
        self.saved: list[str] = []
        self.failed: list[str] = []
        self._stop = threading.Event()
        self._threads = [threading.Thread(target=self._work, args=(n,)) for n in range(PEOPLE)]

    def _work(self, person: int) -> None:
        number = 0
        while not self._stop.is_set():
            number += 1
            name = f"saved {person}-{number}"
            try:
                self.client.call("contact.contact", "create", {"name": name})
                self.saved.append(name)
            except OSError as exc:
                self.failed.append(str(exc))
            time.sleep(0.05)

    def __enter__(self) -> Savers:
        for thread in self._threads:
            thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join()

    def count(self) -> tuple[int, int]:
        return len(self.saved), len(self.failed)


def wait_until(what: str, true: Any, seconds: float) -> float:
    start = time.monotonic()
    while True:
        try:
            if true():
                return time.monotonic() - start
        except OSError:
            pass
        if time.monotonic() - start > seconds:
            raise SystemExit(f"not after {seconds:.0f} s: {what}")
        time.sleep(0.25)


def check(compose: Compose) -> None:
    step("start the proxy, two web servers, a job server, PostgreSQL and the bucket")
    compose("up", "--detach", "--wait", "--wait-timeout", "300", "db", "s3")
    compose("up", "--detach", "web1", "web2", "jobs", "proxy")

    def ready(port: int) -> bool:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            connection.request("GET", "/web/ready")
            return connection.getresponse().status == 200
        except http.client.HTTPException:
            return False
        finally:
            connection.close()

    for port in (WEB1, WEB2, PROXY):
        wait_until(f"port {port} is ready", lambda port=port: ready(port), 120)

    step("a user signed in on one server works on the other")
    first = Client(WEB1)
    second = first.at(WEB2)
    contact = first.call("contact.contact", "create", {"name": "Ann"})
    assert second.names("Ann") == ["Ann"], contact
    print("ok")

    step("a message sent on one server arrives on the other")
    room = first.call("discuss.room", "create_room", "Smoke")
    live = Live(second, f"discuss.room:{room}")
    start = time.monotonic()
    first.call("discuss.room", "post", "hello from the first server", ids=(room,))
    live.wait_for("hello from the first server")
    print(f"after {(time.monotonic() - start) * 1000:.0f} ms")

    step("a file stored on one server is read on the other")
    content = os.urandom(300_000)
    body = (b'--cut\r\nContent-Disposition: form-data; name="file"; filename="a.bin"\r\n\r\n'
            + content + b"\r\n--cut--\r\n")  # fmt: skip
    stored, _ = first._request(
        "POST", "/web/upload", body, {"Content-Type": "multipart/form-data; boundary=cut"}
    )
    assert second._request("GET", f"/web/content/{stored[0]['id']}")[0] == content
    print("ok")

    step("the job server is killed while jobs run: every job runs, once")
    second.call("contact.contact", "check_queue", 12, 1.5)
    wait_until("the first jobs are done", lambda: len(first.names("job ")) >= 4, 60)
    time.sleep(0.5)
    compose("kill", "jobs")
    before = len(first.names("job "))
    compose("up", "--detach", "jobs")
    took = wait_until("all jobs are done", lambda: len(first.names("job ")) >= 12, 90)
    time.sleep(3)  # a job that ran twice would show now
    names = first.names("job ")
    assert names == sorted(f"job {n}" for n in range(12)), names
    print(f"{before} before, the others within {took:.0f} s")

    step("servers stop, start and are killed while people save")
    with Savers(first.at(PROXY)) as savers:
        time.sleep(3)
        for doing in (["stop", "web1"], ["start", "web1"], ["kill", "web2"], ["start", "web2"]):
            done = savers.count()
            compose(*doing)
            if doing[0] == "start":
                port = WEB1 if doing[1] == "web1" else WEB2
                wait_until(f"{doing[1]} is back", lambda port=port: ready(port), 90)
            time.sleep(4)
            saved, failed = (a - b for a, b in zip(savers.count(), done, strict=True))
            print(f"{' '.join(doing)}: {saved} saved, {failed} failed")
            assert saved > 0, "nobody could save"
            # one that was killed takes the requests it was working on with it
            assert failed <= (PEOPLE if doing[0] == "kill" else 0), savers.failed[-5:]
    kept = set(first.names("saved "))
    lost = [name for name in savers.saved if name not in kept]
    assert not lost, f"{len(lost)} answered saves are gone: {lost[:5]}"
    print(f"all {len(savers.saved)} answered saves are there")

    step("the bucket and PostgreSQL go away and come back; no server is restarted")

    def refused(client: Client, *request: Any) -> bool:
        try:
            client._request(*request)
        except OSError as exc:
            if ": 503 " in str(exc):
                return True
            raise SystemExit(f"not a 503: {exc}") from None
        return False

    compose("stop", "s3")
    assert refused(first, "GET", f"/web/content/{stored[0]['id']}"), "a file without the bucket"
    first.call("contact.contact", "create", {"name": "without the bucket"})
    compose("start", "s3")
    wait_until(
        "files are read again",
        lambda: first._request("GET", f"/web/content/{stored[0]['id']}")[0] == content, 60,
    )  # fmt: skip
    ask = json.dumps({"ids": [], "args": [[]], "kwargs": {}, "context": {}}).encode()
    compose("stop", "db")
    assert refused(first, "POST", "/rpc/contact.contact/search_count", ask), "without PostgreSQL"
    compose("start", "db")
    for client in (first, second):
        wait_until("the servers work again", lambda c=client: c.names("Ann") == ["Ann"], 60)
    first.call("contact.contact", "check_queue", 1, 0)
    wait_until("jobs run again", lambda: first.names("job ").count("job 0") == 2, 60)
    print("ok")

    step("the servers finish what they do when they stop")
    start = time.monotonic()
    compose("stop", "web1", "web2", "jobs")
    print(f"stopped in {time.monotonic() - start:.0f} s")


def main() -> int:
    image = sys.argv[1] if len(sys.argv) > 1 else "modora:dev"
    with tempfile.TemporaryDirectory(prefix="modora-cluster-") as folder:
        compose = Compose(image, Path(folder))
        try:
            check(compose)
        except BaseException as exc:
            annotate(exc)
            services = ("setup", "web1", "web2", "jobs", "proxy")
            print(compose("logs", "--no-color", "--tail", "60", *services, check=False))
            raise
        finally:
            compose("down", "--volumes", "--timeout", "10", check=False)
    print("\ncluster test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
