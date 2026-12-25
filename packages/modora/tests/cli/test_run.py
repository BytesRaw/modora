# SPDX-License-Identifier: Apache-2.0
"""P5.1 + P5.4: `modora run` serves a database (Granian), and the ARCHITECTURE §8 RPC call
works against it."""

import json
import os
import socket
import subprocess
import sys
import sysconfig
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from modora.db.manage import database_name, list_databases
from modora.modules import Loader


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _request(url: str, data: bytes | None = None, headers: dict | None = None) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


class _WebSocket:
    """A minimal blocking WebSocket client (wsproto over a socket), for checking the server."""

    def __init__(self, port: int, path: str, headers: dict[str, str]) -> None:
        from wsproto import WSConnection
        from wsproto.connection import ConnectionType
        from wsproto.events import AcceptConnection, Request

        self.sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        self.ws = WSConnection(ConnectionType.CLIENT)
        extra = [(k.encode(), v.encode()) for k, v in headers.items()]
        self.sock.sendall(self.ws.send(Request(host="127.0.0.1", target=path, extra_headers=extra)))
        event = self._next()
        assert isinstance(event, AcceptConnection), event

    def _next(self):
        while True:
            for event in self.ws.events():
                return event
            self.ws.receive_data(self.sock.recv(65536))

    def send_json(self, value) -> None:
        from wsproto.events import TextMessage

        self.sock.sendall(self.ws.send(TextMessage(data=json.dumps(value))))

    def receive_json(self):
        from wsproto.events import TextMessage

        text = ""
        while True:
            event = self._next()
            assert isinstance(event, TextMessage), event
            text += event.data
            if event.message_finished:
                return json.loads(text)

    def close(self) -> None:
        self.sock.close()


def test_list_databases(tmp_path):
    for name in ("b", "a"):
        (tmp_path / f"{name}.db").touch()
    (tmp_path / "notes.txt").touch()
    url = f"sqlite:///{(tmp_path / 'a.db').as_posix()}"
    assert list_databases(url) == ["a", "b"]
    assert database_name(url) == "a"
    assert list_databases("sqlite://") == []
    assert database_name("postgresql://u@h/acme") == "acme"


def test_db_init_sets_the_admin_password(cli, db_urls):
    url = db_urls("pw")
    result = cli("db", "init", "-d", url)
    password = result.output.split("password: ")[1].strip()
    other = db_urls("pw2")
    assert "password" not in cli("db", "init", "-d", other, "--admin-password", "chosen").output
    for target, secret in ((url, password), (other, "chosen")):
        registry = Loader(target).registry()
        with registry.environment() as env:
            assert env["auth.user"]._authenticate("admin", secret) == env.ref("base.user_admin").id
        registry.database.dispose()


def test_run_options(cli, db_urls, monkeypatch):
    import modora.http.serve

    served = []
    monkeypatch.setattr(
        modora.http.serve,
        "serve",
        lambda config, server, replace: served.append((config, server, replace)),
    )
    url = db_urls("fresh")
    result = cli("run", "-d", url, "-i", "base", "--port", "9999", "--workers", "3",
                 "--server", "uvicorn", "--dev", "debug")  # fmt: skip
    assert "admin login: admin, password: " in result.output  # -i created the database
    config, server, replace = served[0]
    assert replace  # no job threads: the process may turn into the supervisor
    assert (config.db_url, config.http_port, config.workers, server) == (url, 9999, 3, "uvicorn")
    assert config.dev == ("debug",)
    loader = Loader(url)
    assert "base" in loader.installed()  # initialized before serving
    loader.database.dispose()
    assert cli("run", "--server", "nginx", ok=False).exit_code == 1


def test_run_takes_the_admin_password_from_the_environment(cli, db_urls, monkeypatch):
    """A container creates its database with `modora run -i …` and MODORA_ADMIN_PASSWORD."""
    import modora.http.serve

    monkeypatch.setattr(modora.http.serve, "serve", lambda config, server, replace: None)
    monkeypatch.setenv("MODORA_ADMIN_PASSWORD", "from-env")
    url = db_urls("envpw")
    assert "password" not in cli("run", "-d", url, "-i", "base").output
    registry = Loader(url).registry()
    with registry.environment() as env:
        assert env["auth.user"]._authenticate("admin", "from-env") == env.ref("base.user_admin").id
    registry.database.dispose()
    assert "password" not in cli("run", "-d", url, "-i", "base").output  # already initialized


@pytest.mark.slow
def test_run_serves_rpc(cli, db_urls, tmp_path: Path):
    url = db_urls("served")
    cli("db", "init", "-d", url, "--with-demo", "--admin-password", "admin-pw")
    registry = Loader(url, data_dir=tmp_path / "data").registry()
    with registry.environment() as env:
        key = env["sys.api_key"]._generate(env.ref("base.user_admin").id, "curl")
    registry.database.dispose()

    port = _free_port()
    env_vars = {
        **os.environ,
        "MODORA_DATA_DIR": str(tmp_path / "data"),
        "MODORA_LOG_LEVEL": "warning",
    }
    command = [sys.executable, "-c", "from modora.cli import main; main()",
               "run", "-d", url, "--port", str(port), "--no-build"]  # fmt: skip
    process = subprocess.Popen(
        command, cwd=tmp_path, env=env_vars, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                status, body = _request(f"{base}/web/health")
                if status == 200:
                    break
            except OSError:
                pass
            if time.monotonic() > deadline or process.poll() is not None:
                finished = process.poll() is not None and process.stdout is not None
                output = process.stdout.read().decode() if finished else ""  # type: ignore[union-attr]
                pytest.fail(f"the server did not start: {output}")
            time.sleep(0.2)
        if sys.platform == "linux":
            # the process that was started watches the workers now, without the framework
            command_line = Path(f"/proc/{process.pid}/cmdline").read_bytes().split(b"\0")
            assert any(part.endswith(b"supervisor.py") for part in command_line)
            assert b"--port" in command_line
            if not sysconfig.get_config_var("Py_GIL_DISABLED"):  # there the workers are threads
                maps = Path(f"/proc/{process.pid}/maps").read_text()
                loaded = [name for name in ("granian", "sqlalchemy", "psycopg") if name in maps]
                assert loaded == ["granian"]
        # ARCHITECTURE §8: curl -s …/rpc/<model>/search_read -H "Authorization: Bearer …"
        status, body = _request(
            f"{base}/rpc/auth.user/search_read",
            data=b'{"kwargs": {"domain": [["login","in",["admin","demo"]]],'
            b' "fields": ["name","login","company_id"], "limit": 5}}',
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
        assert status == 200, body
        rows = json.loads(body)
        assert [row["login"] for row in rows] == ["admin", "demo"]
        assert set(rows[0]) == {"id", "name", "login", "company_id"}
        status, body = _request(f"{base}/api/v1/auth.user?fields=login&limit=1",
                                headers={"Authorization": f"Bearer {key}"})  # fmt: skip
        assert status == 200 and json.loads(body)["count"] >= 2
        status, body = _request(f"{base}/rpc/auth.user/search_read", data=b"{}",
                                headers={"Content-Type": "application/json"})  # fmt: skip
        assert status == 401
        # P7.1: bus messages reach a WebSocket client of the real server
        ws = _WebSocket(port, "/websocket", {"Authorization": f"Bearer {key}"})
        try:
            ws.send_json({"subscribe": ["broadcast"]})
            assert ws.receive_json()["event"] == "subscribed"
            with registry.environment() as env:
                env["sys.bus"]._send("broadcast", "hello", {"from": "test"})
            frame = ws.receive_json()
            assert [(m["type"], m["payload"]) for m in frame["messages"]] == [
                ("hello", {"from": "test"})
            ]
        finally:
            ws.close()
            registry.database.dispose()
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        if process.stdout:
            process.stdout.close()


def test_granian_replaces_workers_that_die(monkeypatch):
    """One worker killed (out of memory, a native crash) must not stop the whole server."""
    import granian

    from modora.config import Config
    from modora.http.serve import serve
    from modora.http.server import CONFIG_ENV

    options = {}

    class FakeGranian:
        def __init__(self, target, **kwargs):
            options.update(kwargs)

        def serve(self):
            pass

    monkeypatch.setattr(granian, "Granian", FakeGranian)
    monkeypatch.setenv(CONFIG_ENV, "")  # serve() sets it: restored after the test
    serve(Config.load({"workers": 4}, environ={}), server="granian")
    assert options["respawn_failed_workers"] is True
    assert options["workers"] == 4
