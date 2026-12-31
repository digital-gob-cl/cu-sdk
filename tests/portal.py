from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import ssl
import subprocess
import tempfile
import threading
from urllib.parse import urlsplit

from browser import browser
from claveunica import Client, _embedded_login, read_cookie
from provider import CLIENT_ID, SECRET, Provider


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body="", **headers):
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Type", "text/html; charset=utf-8")
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        app = self.server
        origin = "https://" + self.headers["Host"]
        url = urlsplit(self.path)
        if origin == app.portal and url.path == "/":
            return self.reply(200, f'<a href="{app.backend}/login">Login</a>')
        if origin == app.portal and url.path == "/return":
            app.returns.append((url.query, self.headers.get("Cookie")))
            return self.reply(200, "Portal")
        if origin == app.other and url.path == "/return":
            return self.reply(200, "Other")
        if origin != app.backend or url.path not in ("/login", "/callback"):
            return self.reply(404)

        metadata = tuple(self.headers.get("Sec-Fetch-" + key) for key in ("Site", "Mode", "Dest"))
        if url.path == "/login":
            app.logins.append(metadata)
            if _embedded_login(*metadata):
                return self.reply(403)
            login = app.client.begin_login()
            app.pending[login.storage_key()] = login.server_record()
            return self.reply(
                303, Location=login.authorization_url(), **{"Set-Cookie": login.set_cookie()}
            )

        cookie = b"; ".join(v.encode("latin-1") for v in self.headers.get_all("Cookie", []))
        has_cookie = read_cookie(cookie, "__Host-cu_state") is not None
        if self.headers.get_all("Origin") != [app.portal]:
            app.denied.append((self.headers.get("Origin"), url.query, has_cookie))
            return self.reply(403)
        app.callbacks.append((url.query, metadata, has_cookie))
        callback = app.client.bind_callback_from_cookies(url.query, cookie)
        record = app.pending.pop(callback.storage_key(), None)
        headers = {
            "Access-Control-Allow-Origin": app.portal,
            "Access-Control-Allow-Credentials": "true",
            "Set-Cookie": app.client.clear_cookie(),
        }
        if record is None:
            return self.reply(410, "Expired", **headers)
        identity = app.client.complete_login_sync(callback, record)
        return self.reply(200, identity.run, **headers)


def exercise(app, provider):
    os.environ["AGENT_BROWSER_ARGS"] = "--host-resolver-rules=MAP *.cu.test 127.0.0.1"
    fetch = f"""fetch('{app.backend}/callback' + location.search,
        {{credentials: 'include', redirect: 'error'}})
        .then(async response => [response.status, await response.text()], () => 'blocked')"""
    browser("--ignore-https-errors", "open", app.portal)
    for missing in (False, True):
        browser("click", "a")
        browser("wait", "--text", "Portal")
        query, cookie = app.returns[-1]
        assert query and cookie is None
        assert len(app.pending) == 1
        if missing:
            app.pending.clear()
        else:
            browser("eval", "location.hostname = 'other.cu.test'")
            browser("wait", "--text", "Other")
            assert browser("eval", fetch)["result"] == "blocked"
            assert app.denied == [(app.other, query, True)] and not app.callbacks
            browser("back")
            browser("wait", "--text", "Portal")
        result = browser("eval", fetch)["result"]
        assert result == ([410, "Expired"] if missing else [200, "12345678-5"]), result
        assert app.callbacks[-1] == (query, ("same-site", "cors", "empty"), True)
        assert not app.pending
        if not missing:
            browser("open", app.portal)
    assert app.logins == [("same-site", "navigate", "document")] * 2
    assert len(app.callbacks) == len(provider.flows) == 2
    success, expired = provider.flows.values()
    assert all(
        flow["params"]["redirect_uri"] == app.portal + "/return" for flow in provider.flows.values()
    )
    assert success["token"] == success["userinfo"] == 1
    assert expired["token"] == expired["userinfo"] == 0
    assert not provider.violations and not provider.leaks
    print(
        "PASS browser/Portal: host-only cookie, credentialed callback, origin and expiry",
        flush=True,
    )


def main():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with tempfile.TemporaryDirectory() as directory:
        cert = Path(directory) / "cert.pem"
        key = Path(directory) / "key.pem"
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=*.cu.test",
                "-keyout",
                key,
                "-out",
                cert,
            ],
            check=True,
            stderr=subprocess.PIPE,
        )
        context.load_cert_chain(cert, key)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as app:
        app.socket = context.wrap_socket(
            app.socket, server_side=True, do_handshake_on_connect=False
        )
        app.portal = f"https://portal.cu.test:{app.server_port}"
        app.backend = f"https://backend.cu.test:{app.server_port}"
        app.other = f"https://other.cu.test:{app.server_port}"
        app.pending = {}
        app.returns, app.logins, app.callbacks, app.denied = [], [], [], []
        provider = Provider().start()
        threading.Thread(target=app.serve_forever, daemon=True).start()
        try:
            app.client = Client.for_testing(
                CLIENT_ID, SECRET, app.portal + "/return", app.portal + "/", provider.origin, None
            )
            exercise(app, provider)
        finally:
            app.shutdown()
            provider.close()
            browser("close")


if __name__ == "__main__":
    main()
