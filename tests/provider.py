"""Synthetic, instrumented provider grounded in the official manual and pinned source.

Only this external boundary is fake. SDK HTTP clients, FFI and stores remain real.
Never use it with actual credentials or identities.
"""

import base64
import copy
import hashlib
import http.server
import json
from pathlib import Path
import secrets
import threading
import time
import urllib.parse

FIXTURES = json.loads((Path(__file__).parent / "fixtures/provider.json").read_text())
CLIENT_ID = "synthetic-client"
SECRET = "SYNTHETIC_SECRET_SENTINEL_DO_NOT_LOG"
# Sec-Fetch-Site, -Mode and -Dest of a login request, and the status every adapter gives it.
SITES = (
    ("same-site", "no-cors", "image", 403),
    ("cross-site", "no-cors", "script", 403),
    ("same-site", "navigate", "iframe", 403),
    ("cross-site", "navigate", "document", 303),
    ("cross-site", "navigate", "empty", 303),  # Through a service worker.
    ("same-origin", "same-origin", "empty", 303),  # A service worker that rebuilds the request.
    ("none", "navigate", "document", 303),
)


def digest(value):
    return base64.urlsafe_b64encode(hashlib.sha256(value.encode()).digest()).decode().rstrip("=")


class Provider(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self.server_port}"
        self.lock = threading.Lock()
        self.flows = {}
        self.tokens = {}
        self.verifiers = set()
        self.leaks = 0
        self.violations = []
        self.on_token = None

    def start(self):
        self.thread = threading.Thread(target=self.serve_forever, daemon=True)
        self.thread.start()
        return self

    def close(self):
        self.shutdown()
        self.server_close()
        self.thread.join()

    def register(self, authorization_url, mode="ok"):
        url = urllib.parse.urlsplit(authorization_url)
        params = urllib.parse.parse_qs(url.query, strict_parsing=True)
        assert url.path == "/openid/authorize/"
        assert set(params) == {
            "client_id",
            "response_type",
            "scope",
            "redirect_uri",
            "state",
            "code_challenge",
            "code_challenge_method",
        }
        assert all(len(values) == 1 for values in params.values())
        assert params["scope"] == ["openid run name"]
        assert params["response_type"] == ["code"]
        assert params["code_challenge_method"] == ["S256"]
        code = secrets.token_urlsafe(24)
        with self.lock:
            self.flows[code] = {
                "params": {k: v[0] for k, v in params.items()},
                "mode": mode,
                "token": 0,
                "userinfo": 0,
            }
        return code


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass  # Never log callback queries, token forms or headers.

    def reply(self, status, value, headers=None, reason=None):
        body = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_response(status, reason)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # Expected when the client enforces its deadline or byte limit.

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path == "/openid/authorize/":
            code = self.server.register(self.server.origin + self.path)
            params = self.server.flows[code]["params"]
            query = urllib.parse.urlencode({"code": code, "state": params["state"]})
            return self.reply(303, {}, {"Location": params["redirect_uri"] + "?" + query})
        if url.path == "/api/v1/accounts/app/logout":
            destination = urllib.parse.parse_qs(url.query)["redirect"][0]
            return self.reply(303, {}, {"Location": destination})
        with self.server.lock:
            self.server.leaks += 1
        self.reply(404, {})

    def do_POST(self):
        try:
            self.post()
        except AssertionError as error:
            with self.server.lock:
                self.server.violations.append(str(error) or "wire contract violation")
            self.reply(400, {"error": "invalid_request"})

    def post(self):
        length = int(self.headers.get("Content-Length", "0"))
        assert length <= 16384, "unbounded request"
        body = self.rfile.read(length)
        if self.path == "/openid/token/":
            assert self.headers.get("Authorization") is None, "credentials sent in HTTP auth"
            assert self.headers.get_content_type() == "application/x-www-form-urlencoded", (
                "wrong form encoding"
            )
            form = urllib.parse.parse_qs(body.decode(), keep_blank_values=True)
            assert set(form) == {
                "client_id",
                "client_secret",
                "redirect_uri",
                "grant_type",
                "code",
                "state",
                "code_verifier",
            }, "wrong token fields"
            assert all(len(values) == 1 for values in form.values()), "duplicate token fields"
            form = {k: v[0] for k, v in form.items()}
            with self.server.lock:
                flow = self.server.flows.get(form["code"])
                assert flow, "unknown code"
                self.server.verifiers.add(form["code_verifier"])
                flow["token"] += 1
                assert flow["token"] == 1, "code retried"
            params = flow["params"]
            if self.server.on_token:
                self.server.on_token(params)
            assert form["client_id"] == CLIENT_ID, "wrong client"
            assert form["client_secret"] == SECRET, "wrong credential"
            assert form["redirect_uri"] == params["redirect_uri"], (
                "redirect encoded twice or changed"
            )
            assert form["state"] == params["state"], "wrong state"
            assert form["grant_type"] == "authorization_code", "wrong grant"
            assert digest(form["code_verifier"]) == params["code_challenge"], "wrong PKCE"
            mode = flow["mode"]
            if mode == "timeout":
                time.sleep(11)
            if mode in {"invalid-grant", "invalid-client"}:
                return self.reply(
                    400, {"error": mode.replace("-", "_"), "error_description": SECRET}
                )
            if mode == "token-400":
                return self.reply(400, {"error": "unknown", "error_description": SECRET})
            if mode == "token-401":
                return self.reply(401, b"not-json:" + SECRET.encode(), reason=SECRET)
            if mode == "token-503":
                return self.reply(503, {"error_description": SECRET})
            if mode == "token-503-invalid-grant":
                return self.reply(503, {"error": "invalid_grant", "error_description": SECRET})
            if mode == "token-307":
                return self.reply(307, {}, {"Location": self.server.origin + "/leak"})
            if mode == "token-503-large":
                return self.reply(503, b"x" * 65537)
            if mode == "token-large":
                return self.reply(200, b"x" * 65537)
            if mode == "token-json":
                return self.reply(200, b"{broken:" + SECRET.encode())
            token = "SYNTHETIC_TOKEN_" + secrets.token_urlsafe(20)
            if mode == "token-space":
                token += " x"
            with self.server.lock:
                self.server.tokens[token] = flow
            return self.reply(
                200,
                {
                    "access_token": "" if mode == "empty-token" else token,
                    "token_type": "Basic" if mode == "non-bearer" else "Bearer",
                    "id_token": "not-a-verified-jwt",
                },
            )
        if self.path == "/openid/userinfo/":
            assert body == b"", "userinfo has unexpected body"
            auth = self.headers.get("Authorization", "")
            assert auth.startswith("Bearer "), "missing bearer"
            with self.server.lock:
                flow = self.server.tokens.get(auth[7:])
                assert flow, "unknown token"
                flow["userinfo"] += 1
            mode = flow["mode"]
            if mode == "slow":
                time.sleep(0.25)
            if mode == "userinfo-timeout":
                time.sleep(3)
            if mode in {"userinfo-401", "userinfo-499", "userinfo-500"}:
                return self.reply(
                    int(mode.rsplit("-", 1)[1]),
                    {"error": "invalid_client", "access_token": auth[7:], "description": SECRET},
                    reason=SECRET,
                )
            if mode == "userinfo-503":
                return self.reply(503, {})
            if mode == "userinfo-308":
                return self.reply(308, {}, {"Location": self.server.origin + "/leak"})
            if mode == "userinfo-json":
                return self.reply(200, b"not-json")
            if mode == "userinfo-chunked":
                self.send_response(200)
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                try:
                    for chunk in (b"x" * 32768, b"y" * 32769):
                        self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                        self.wfile.flush()
                    self.wfile.write(b"0\r\n\r\n")
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
            identity = copy.deepcopy(FIXTURES["identity"])
            if mode.startswith("password-"):
                case = next(case for case in FIXTURES["cases"] if case["name"] == mode)
                identity["password_update_required"] = case["password_update_required"]
            rol = identity["RolUnico"]
            if mode == "string-k":
                rol.update(numero="10000013", DV="k", tipo="run")
            if mode == "no-names":
                del identity["name"]
            if mode == "wrong-dv":
                rol["DV"] = "4"
            if mode == "numeric-dv":
                rol["DV"] = 5
            if mode == "float-run":
                rol["numero"] = 12345678.5
            if mode == "leading-zero":
                rol["numero"] = "012345678"
            if mode == "wrong-kind":
                rol["tipo"] = "DNI"
            if mode == "only-id-token":
                identity = {"sub": "12345678-5", "id_token": "not-verified"}
            return self.reply(200, identity)
        with self.server.lock:
            self.server.leaks += 1
        self.reply(404, {})


if __name__ == "__main__":
    provider = Provider()
    print(provider.origin, flush=True)
    provider.serve_forever()
