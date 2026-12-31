"""Browser regression: plain HTML login, session and protected logout in all hosts."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import shutil
import sqlite3
import subprocess
import threading
from urllib.parse import urlsplit

from hosts import Workers
from provider import Provider, SECRET
from verify import OUT, ROOT


def browser(*arguments):
    result = subprocess.run(
        ["agent-browser", "--session", "cu-contract", *arguments, "--json"],
        check=True,
        capture_output=True,
        text=True,
    )
    data = json.loads(result.stdout)
    assert data["success"], data.get("error")
    return data["data"]


class Page(BaseHTTPRequestHandler):
    """A page whose <base> names another origin, with a srcdoc frame. The hosts' CSP blocks both."""

    def do_GET(self):
        base = f"http://localhost:{self.server.server_port}/"
        kind, body = {
            "/claveunica.js": ("text/javascript", (ROOT / "web/claveunica.js").read_bytes()),
            "/auth/session": ("application/json", json.dumps(self.headers["Host"]).encode()),
        }.get(
            self.path,
            ("text/html", f"<base href='{base}'><iframe srcdoc='<p>'></iframe>".encode()),
        )
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def check_helper():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host = f"127.0.0.1:{server.server_port}"
    read = f"import('http://{host}/claveunica.js').then(m=>m.getSession())"
    try:
        browser("open", f"http://{host}/")
        for script in (read, f"frames[0].eval({json.dumps(read)})"):
            assert browser("eval", script)["result"] == host, script
        print("PASS browser helper: own origin with <base> and in a srcdoc frame", flush=True)
    finally:
        browser("close")
        server.shutdown()
        server.server_close()


def main():
    check_helper()
    python = (
        OUT / "test/consumer/venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    )
    subprocess.run([python, ROOT / "tests/portal.py"], check=True)
    for language in ("bun", "node", "python", "rust"):
        directory = OUT / "browser-contract" / language
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir(parents=True)
        database = directory / "host.sqlite"
        provider = Provider().start()
        workers = Workers(language, provider, database)
        try:
            browser("open", workers.origin)
            browser("network", "requests", "--clear")
            result = browser("eval", "document.scripts.length")
            assert result["result"] == 0, "default flow must work without page JavaScript"
            browser("press", "Tab")
            browser("press", "Tab")
            assert (
                browser("eval", "document.activeElement.getAttribute('aria-label')")["result"]
                == "Iniciar sesión con ClaveÚnica"
            )
            browser("press", "Enter")
            browser("wait", "--text", "Hola, María José")
            browser("reload")
            browser("wait", "--text", "Hola, María José")
            assert browser("eval", "document.cookie")["result"] == "", (
                "session cookie must be HttpOnly"
            )
            assert browser("eval", "localStorage.length + sessionStorage.length")["result"] == 0
            person = browser("eval", "import('/assets/cu/claveunica.js').then(m=>m.getSession())")[
                "result"
            ]
            assert person["run"] == "12345678-5"
            browser("click", "button.secondary")
            browser("wait", "a.btn-cu")
            assert (
                browser("eval", "import('/assets/cu/claveunica.js').then(m=>m.getSession())")[
                    "result"
                ]
                is None
            )
            requests = browser("network", "requests")["requests"]
            paths = [(request["method"], urlsplit(request["url"]).path) for request in requests]
            assert ("POST", "/auth/logout") in paths
            assert ("GET", "/api/v1/accounts/app/logout") in paths
            assert not any(path in ("/openid/token/", "/openid/userinfo/") for _, path in paths)
            assert SECRET not in json.dumps(requests) and "SYNTHETIC_TOKEN_" not in json.dumps(
                requests
            )
            assert sum(flow["token"] for flow in provider.flows.values()) == 1
            assert sum(flow["userinfo"] for flow in provider.flows.values()) == 1
            assert not provider.violations and provider.leaks == 0
            with sqlite3.connect(database) as db:
                assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
            print(
                f"PASS browser/{language}: keyboard login, reload, HttpOnly session, helper, POST logout, no browser token calls",
                flush=True,
            )
        finally:
            browser("close")
            workers.close()
            provider.close()


if __name__ == "__main__":
    main()
