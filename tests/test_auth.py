"""Testes do login (HTTP Basic) do app. Sem socket: chama a pilha ASGI direto."""

import asyncio
import base64
import os
import subprocess
import sys
from pathlib import Path

os.environ["ADMIN_PASSWORD"] = "test-secret"

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import app_v2_ui_en_v6 as appmod  # noqa: E402


def _basic(user, pwd):
    token = base64.b64encode(f"{user}:{pwd}".encode()).decode()
    return [(b"authorization", f"Basic {token}".encode())]


async def _get_status(headers):
    code = {}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        if msg["type"] == "http.response.start":
            code["status"] = msg["status"]

    scope = {
        "type": "http", "http_version": "1.1", "method": "GET", "scheme": "http",
        "path": "/", "raw_path": b"/", "query_string": b"", "headers": headers,
        "server": ("test", 80), "client": ("test", 0),
    }
    await appmod.app(scope, receive, send)
    return code["status"]


def test_no_auth_returns_401():
    assert asyncio.run(_get_status([])) == 401


def test_wrong_password_returns_401():
    assert asyncio.run(_get_status(_basic("admin", "errada"))) == 401


def test_login_end_to_end_subprocess():
    # Sobe o app de verdade num subprocesso e bate com urllib sem proxy.
    import socket
    import time
    import urllib.error
    import urllib.request

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    base = f"http://127.0.0.1:{port}/"
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONHOME", "PYTHONPATH") and not k.startswith("PYTEST_")}
    env["ADMIN_PASSWORD"] = "e2e-secret"
    env["PORT"] = str(port)
    env["HOST"] = "127.0.0.1"
    p = subprocess.Popen([sys.executable, "app_v2_ui_en_v6.py"], cwd=BASE_DIR,
                         env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        deadline = time.time() + 60
        while True:
            if p.poll() is not None:
                raise AssertionError(f"servidor morreu: {p.stdout.read().decode()[-2000:]}")
            try:
                opener.open(base, timeout=2)
                raise AssertionError("sem auth deveria dar 401")
            except urllib.error.HTTPError as e:
                assert e.code == 401
                break
            except Exception:
                if time.time() > deadline:
                    raise TimeoutError("servidor nao subiu")
                time.sleep(0.3)
        token = base64.b64encode(b"admin:e2e-secret").decode()
        req = urllib.request.Request(base, headers={"Authorization": f"Basic {token}"})
        assert opener.open(req, timeout=10).status == 200
    finally:
        p.terminate()
        p.wait(timeout=15)


def test_app_refuses_to_start_without_password(tmp_path):
    code = f"import sys; sys.path.insert(0, r'{BASE_DIR}'); import app_v2_ui_en_v6"
    env = {k: v for k, v in os.environ.items()
           if k not in ("ADMIN_PASSWORD", "PYTHONHOME", "PYTHONPATH")}
    # cwd fora do projeto para o load_dotenv nao ler o .env real
    p = subprocess.run([sys.executable, "-c", code], capture_output=True,
                       text=True, cwd=tmp_path, env=env)
    assert p.returncode != 0
    assert "ADMIN_PASSWORD" in (p.stderr + p.stdout)
