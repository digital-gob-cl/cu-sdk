"""Reusable, credential-free HTTP integration checks. See tests/README.md.

Fixtures own application startup, schema, session policy and fault injection.
This runner knows only the public HTTP/store observations declared below.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from email.message import Message
import http.client
import importlib.util
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
from typing import Callable, ContextManager, Protocol
from urllib.parse import parse_qs, urlencode, urlsplit

from provider import CLIENT_ID, SECRET, Provider, digest


@dataclass(frozen=True)
class Sandbox:
    directory: Path
    provider_origin: str
    client_id: str = CLIENT_ID
    client_secret: str = field(default=SECRET, repr=False)


@dataclass(frozen=True)
class Request:
    path: str = field(repr=False)
    method: str = "GET"
    headers: dict[str, str] = field(default_factory=dict, repr=False)
    body: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Response:
    status: int
    headers: Message = field(repr=False)
    body: str = field(repr=False)


@dataclass(frozen=True)
class Pending:
    record: str = field(repr=False)
    context: str = field(repr=False)
    expires_at: int


class QuickFixture(Protocol):
    origins: tuple[str, ...]
    callback_path: str
    success_path: str
    logout_return_path: str
    state_cookie: str
    session_cookie: str

    def login(self, context: str, *, allow: bool = True) -> Request: ...
    def logout(self, cookie: str, *, valid_csrf: bool = True) -> Request: ...
    def session(self, cookie: str, worker: int = 0) -> tuple[str, str] | None: ...
    def logs(self) -> str: ...


class Fixture(QuickFixture, Protocol):
    def pending(self, key: str) -> Pending | None: ...
    def session_count(self) -> int: ...
    def expire(self, key: str) -> None: ...
    def fail_commit(self, operation: str) -> ContextManager[None]: ...


@dataclass(frozen=True)
class Workers:
    origins: tuple[str, ...]
    log_paths: tuple[Path, ...]

    def logs(self):
        return "\n".join(path.read_text() for path in self.log_paths)


@contextmanager
def workers(sandbox, command, *, environment, count=1, ready_path="/"):
    """Own loopback ports, readiness, logs and cleanup, including partial startup.

    environment(origins) supplies application-specific settings. Each worker gets
    its own PORT; all share the fixture's disposable store and configured origin.
    """
    processes, logs, reservations = [], [], []
    try:
        check(count >= 1, "worker count must be positive")
        for _ in range(count):
            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            reservations.append(sock)
        ports = [sock.getsockname()[1] for sock in reservations]
        origins = tuple(f"http://127.0.0.1:{port}" for port in ports)
        paths = tuple(sandbox.directory / f"worker-{i}.log" for i in range(count))
        env = {**os.environ, **environment(origins)}
        for index, port in enumerate(ports):
            log = paths[index].open("w", encoding="utf-8")
            logs.append(log)
            reservations[index].close()
            process = subprocess.Popen(
                command,
                cwd=sandbox.directory,
                env={**env, "PORT": str(port)},
                stdout=log,
                stderr=log,
            )
            processes.append(process)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                check(process.poll() is None, "consumer exited at startup")
                try:
                    if send(origins[index], Request(ready_path)).status == 200:
                        break
                except OSError:
                    pass
                time.sleep(0.05)
            else:
                raise ContractFailure("consumer did not become ready")
        yield Workers(origins, paths)
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        for log in logs:
            log.close()
        for sock in reservations:
            sock.close()


class ContractFailure(AssertionError):
    """A fixed check label, never application exception text or response content."""


def check(condition, label):
    if not condition:
        raise ContractFailure(label)


def loopback(origin):
    url = urlsplit(origin)
    check(
        url.scheme == "http"
        and url.hostname == "127.0.0.1"
        and url.port is not None
        and not (url.path or url.query or url.fragment or url.username or url.password),
        "fixture must use explicit loopback origins",
    )
    return url


def send(origin: str, request: Request) -> Response:
    """One loopback HTTP request; never follow redirects or log request content."""
    url = loopback(origin)
    path = urlsplit(request.path)
    check(
        request.path.startswith("/")
        and not request.path.startswith("//")
        and not (path.scheme or path.netloc or path.fragment),
        "fixture request must use a local path",
    )
    connection = http.client.HTTPConnection(url.hostname, url.port, timeout=15)
    try:
        connection.request(request.method, request.path, request.body, request.headers)
        response = connection.getresponse()
        body = response.read(1_048_577)
        check(len(body) <= 1_048_576, "host response exceeded smoke limit")
        return Response(response.status, response.headers, body.decode())
    finally:
        connection.close()


def cookie(response, name, *, flow=False):
    values = [
        value
        for value in response.headers.get_all("Set-Cookie", [])
        if value.startswith(name + "=")
    ]
    check(len(values) == 1, "expected exactly one named cookie")
    attributes = {part.strip(" ").lower() for part in values[0].split(";")[1:]}
    check({"secure", "httponly"} <= attributes, "cookie protections missing")
    if flow:
        check(
            {"path=/", "samesite=lax"} <= attributes
            and not any(part.startswith("domain=") for part in attributes),
            "flow cookie scope differs from SDK contract",
        )
    return values[0].split(";", 1)[0]


# Prefixes that browsers keep as part of the next cookie's name.
LOOKALIKES = ("a=1; \xa0", "a=1; \x85", "a=1; \xc2\xa0", "a=1; \xc2\x85")


class Checks:
    def __init__(self, app, provider, *, durable=True):
        self.app = app
        self.provider = provider
        self.durable = durable
        self.states = set()
        self.sensitive = {
            SECRET,
            CLIENT_ID,
            "SYNTHETIC_TOKEN_",
            "12345678-5",
            "10000013-K",
            "María",
            "José",
            "Pérez",
            "Muñoz",
        }

        def consumed(params):
            try:
                pending = app.pending(digest(params["state"]))
            except Exception:
                raise ContractFailure("fixture durable read failed") from None
            check(pending is None, "take not committed before exchange")

        if durable:
            provider.on_token = consumed

    def request(self, request, worker=0):
        if (
            request.body
            and request.headers.get("Content-Type") == "application/x-www-form-urlencoded"
        ):
            for values in parse_qs(request.body).values():
                self.sensitive.update(values)
        response = send(self.app.origins[worker], request)
        check(
            response.headers.get("Cache-Control") == "no-store", "auth response must not be cached"
        )
        check(
            response.headers.get("Referrer-Policy") == "no-referrer",
            "auth response referrer leaked",
        )
        return response

    def flow(self, context="PRIVATE_CONTEXT_A", mode="ok", allow=True):
        response = self.request(self.app.login(context, allow=allow))
        check(response.status == 303, "login must redirect after insertion")
        state_cookie = cookie(response, self.app.state_cookie, flow=True)
        secret = state_cookie.split("=", 1)[1]
        check(re.fullmatch(r"[A-Za-z0-9_-]{43}", secret), "invalid flow cookie encoding")
        state = digest(secret)
        check(state not in self.states, "state reused across login starts")
        self.states.add(state)
        if self.durable:
            pending = self.app.pending(digest(state))
            check(
                pending is not None and pending.context == context, "insert/context not committed"
            )
            lifetime = getattr(self.app, "flow_lifetime_seconds", 600)
            check(
                600 <= lifetime <= 1800 and 0 < pending.expires_at - int(time.time()) <= lifetime,
                "pending expiry outside SDK lifetime",
            )
            check(
                state not in pending.record and secret not in pending.record,
                "raw state or flow cookie persisted",
            )
            self.sensitive.add(pending.record)
        authorization = response.headers.get("Location", "")
        check(
            authorization.startswith(self.provider.origin + "/openid/authorize/?"),
            "host must use the synthetic provider",
        )
        code = self.provider.register(authorization, mode)
        params = self.provider.flows[code]["params"]
        check(params["state"] == state, "authorization state is not the flow cookie's hash")
        check(secret not in authorization, "flow cookie exposed in the authorization URL")
        check(
            params["redirect_uri"] == self.app.origins[0] + self.app.callback_path,
            "fixture callback differs from configured callback",
        )
        self.sensitive.update((secret, state, code, context))
        callback = Request(
            self.app.callback_path + "?" + urlencode({"state": state, "code": code}),
            headers={"Cookie": state_cookie},
        )
        return callback, code, digest(state)

    def success(self, response):
        check(
            response.status == 303 and response.headers.get("Location") == self.app.success_path,
            "callback did not create a session",
        )
        check(
            cookie(response, self.app.state_cookie, flow=True).endswith("="),
            "flow cookie not cleared",
        )
        session = cookie(response, self.app.session_cookie)
        self.sensitive.add(session.split("=", 1)[1])
        return session

    def provider_logout(self, response):
        url = urlsplit(response.headers.get("Location", ""))
        check(
            response.status == 303
            and f"{url.scheme}://{url.netloc}" == self.provider.origin
            and url.path == "/api/v1/accounts/app/logout"
            and parse_qs(url.query)
            == {"redirect": [self.app.origins[0] + self.app.logout_return_path]},
            "missing fixed provider logout navigation",
        )
        check(
            cookie(response, self.app.state_cookie, flow=True).endswith("="),
            "flow cookie not cleared",
        )
        for value in response.headers.get_all("Set-Cookie", []):
            if value.startswith(self.app.session_cookie + "="):
                check(
                    value.split(";", 1)[0].endswith("="), "failure/logout issued a session cookie"
                )

    def failed_commit(self, response):
        check(
            response.status == 503
            and response.headers.get("Location") is None
            and not response.headers.get_all("Set-Cookie"),
            "failed commit reported success or changed cookies",
        )

    def calls(self, code, token, userinfo):
        flow = self.provider.flows[code]
        check(flow["token"] == token, "unexpected token exchange count")
        check(flow["userinfo"] == userinfo, "unexpected UserInfo count")

    def finish(self):
        check(not self.provider.violations and not self.provider.leaks, "provider wire violation")
        output = self.app.logs()
        check(output.strip("\r\n"), "fixture must capture application telemetry")
        for value in self.sensitive | self.provider.verifiers:
            check(
                value not in output and json.dumps(value)[1:-1] not in output,
                "sensitive data in application telemetry",
            )


def quick(c):
    check(c.app.session("") is None, "anonymous request authenticated")
    callback, code, _ = c.flow()
    session = c.success(c.request(callback))
    identity = c.app.session(session)
    check(identity is not None and identity[0] == "12345678-5", "authenticated identity missing")
    c.calls(code, 1, 1)
    for prefix in LOOKALIKES:
        check(c.app.session(prefix + session) is None, "look-alike session cookie accepted")
    c.provider_logout(c.request(c.app.logout(session)))
    check(c.app.session(session) is None, "logout left session usable")


def login_logout(c):
    a, code_a, _ = c.flow()
    b, code_b, _ = c.flow("PRIVATE_CONTEXT_B", "string-k")
    session_b = c.success(c.request(b, 1))
    session_a = c.success(c.request(a))
    check(c.app.session(session_a, 1) == ("12345678-5", "PRIVATE_CONTEXT_A"), "context A lost")
    check(c.app.session(session_b) == ("10000013-K", "PRIVATE_CONTEXT_B"), "context B lost")
    check(c.app.session_count() == 2, "independent sessions not committed")
    c.calls(code_a, 1, 1)
    c.calls(code_b, 1, 1)
    # Successful reauthentication must rotate the existing application's session.
    again, _, _ = c.flow("PRIVATE_CONTEXT_C")
    again = replace(again, headers={"Cookie": again.headers["Cookie"] + "; " + session_a})
    rotated = c.success(c.request(again, 1))
    check(rotated != session_a and c.app.session(session_a) is None, "session was not rotated")
    check(c.app.session_count() == 2, "rotation left an extra session")
    logout = c.app.logout(rotated)
    for request in (
        c.app.logout(rotated, valid_csrf=False),
        replace(
            logout,
            headers={**logout.headers, "Origin": "https://attacker.invalid"},
        ),
    ):
        check(c.request(request).status == 403, "logout accepted invalid CSRF or Origin")
        check(c.app.session(rotated, 1) is not None, "rejected logout destroyed session")
    c.provider_logout(c.request(c.app.logout(rotated)))
    check(c.app.session(rotated, 1) is None and c.app.session_count() == 1, "logout not durable")
    check(c.app.session(session_b) is not None, "logout destroyed unrelated session")
    c.provider_logout(c.request(c.app.logout(session_b), 1))
    check(c.app.session_count() == 0, "sessions remain after logout")


def binding(c):
    established, _, _ = c.flow("PRIVATE_EXISTING_SESSION")
    session = c.success(c.request(established))
    for prefix in LOOKALIKES:
        check(c.app.session(prefix + session) is None, "look-alike session cookie accepted")
    original, code, key = c.flow()
    state = parse_qs(urlsplit(original.path).query)["state"][0]
    newer, _, newer_key = c.flow("PRIVATE_NEWER_CONTEXT")
    for request in (
        replace(original, headers={}),
        replace(original, headers={"Cookie": f"{c.app.state_cookie}={state}"}),
        replace(original, headers=newer.headers),
        replace(
            original,
            headers={"Cookie": original.headers["Cookie"] + "; " + original.headers["Cookie"]},
        ),
        *(
            replace(original, headers={"Cookie": p + original.headers["Cookie"]})
            for p in LOOKALIKES
        ),
        replace(original, path=original.path + "&state=wrong"),
        replace(original, path=original.path + "&code=other"),
    ):
        response = c.request(request)
        check(
            response.status == 403 and not response.headers.get_all("Set-Cookie"),
            "unbound callback accepted or changed cookie",
        )
        check(
            c.app.pending(key) is not None and c.app.pending(newer_key) is not None,
            "unbound callback consumed a flow",
        )
        check(c.app.session(session, 1) is not None, "unbound callback destroyed unrelated session")
        c.calls(code, 0, 0)
    c.success(c.request(newer))
    c.success(c.request(original))


def replay_expiry(c):
    request, code, _ = c.flow()
    session = c.success(c.request(request))
    c.provider_logout(c.request(request, 1))
    c.calls(code, 1, 1)
    check(
        c.app.session_count() == 1 and c.app.session(session) is not None, "replay changed session"
    )
    request, code, key = c.flow("PRIVATE_EXPIRED_CONTEXT")
    c.app.expire(key)
    c.provider_logout(c.request(request))
    c.calls(code, 0, 0)
    check(c.app.session_count() == 1, "expired flow created a session")


def race(c):
    request, code, _ = c.flow(mode="slow")
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda worker: c.request(request, worker), (0, 1)))
    c.calls(code, 1, 1)
    successes = [r for r in responses if r.headers.get("Location") == c.app.success_path]
    check(len(successes) == 1 and c.app.session_count() == 1, "race created multiple sessions")
    c.success(successes[0])
    for response in responses:
        if response not in successes:
            c.provider_logout(response)


def denial(c):
    for mode, allow in (
        ("ok", False),
        ("denial", True),
        ("invalid-grant", True),
        ("wrong-dv", True),
    ):
        request, code, key = c.flow("PRIVATE_DENIED_CONTEXT", mode, allow)
        if mode == "denial":
            request = replace(request, path=request.path + "&error=access_denied")
        c.provider_logout(c.request(request))
        check(
            c.app.pending(key) is None and c.app.session_count() == 0,
            "denial retained flow/session",
        )
        c.calls(code, int(mode != "denial"), int(mode in ("ok", "wrong-dv")))


def commits(c):
    with c.app.fail_commit("insert"):
        c.failed_commit(c.request(c.app.login("PRIVATE_FAILED_INSERT")))
    check(
        not c.provider.flows and c.app.session_count() == 0,
        "insert failure reached provider/session",
    )
    request, code, key = c.flow()
    with c.app.fail_commit("take"):
        c.failed_commit(c.request(request))
    check(c.app.pending(key) is not None, "failed take lost pending flow")
    c.calls(code, 0, 0)
    with c.app.fail_commit("session"):
        c.failed_commit(c.request(request))
    check(
        c.app.pending(key) is None and c.app.session_count() == 0,
        "failed session commit persisted session or restored flow",
    )
    c.provider_logout(c.request(request))
    c.calls(code, 1, 1)
    request, _, _ = c.flow("PRIVATE_RECOVERY_CONTEXT")
    session = c.success(c.request(request))
    with c.app.fail_commit("logout"):
        c.failed_commit(c.request(c.app.logout(session)))
    check(
        c.app.session(session, 1) is not None and c.app.session_count() == 1,
        "failed logout erased session",
    )
    c.provider_logout(c.request(c.app.logout(session)))
    check(
        c.app.session(session, 1) is None and c.app.session_count() == 0, "logout recovery failed"
    )


CASES = {
    case.__name__: case for case in (login_logout, binding, replay_expiry, race, denial, commits)
}


def run(factory: Callable[[Sandbox], ContextManager[QuickFixture]], cases=None, *, profile="full"):
    if profile == "quick":
        check(not cases, "--case requires the full profile")
        selected = {"quick": quick}
        print(
            "COVERAGE quick: HTTP login/session/logout and safe telemetry only; NOT durable commits, races, rollback, browser enforcement or real-provider acceptance",
            flush=True,
        )
    else:
        selected = {name: CASES[name] for name in cases or CASES}
        print(
            "COVERAGE full: HTTP/store contract; NOT browser enforcement or real-provider acceptance",
            flush=True,
        )
    parent = Path(__file__).resolve().parents[1] / "target/proof/smoke"
    parent.mkdir(parents=True, exist_ok=True)
    for name, scenario in selected.items():
        print(f"RUN smoke/{name}", flush=True)
        with tempfile.TemporaryDirectory(prefix="consumer-", dir=parent) as directory:
            provider = Provider().start()
            try:
                with factory(Sandbox(Path(directory), provider.origin)) as app:
                    check(
                        (len(app.origins) >= 1 if profile == "quick" else len(app.origins) == 2)
                        and len(set(app.origins)) == len(app.origins),
                        "full fixture needs two independent workers; quick needs at least one",
                    )
                    for origin in app.origins:
                        loopback(origin)
                    checks = Checks(app, provider, durable=profile == "full")
                    scenario(checks)
                checks.finish()
                print(f"PASS smoke/{name}", flush=True)
            finally:
                provider.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fixture", type=Path, required=True, help="trusted Python file exporting fixture(sandbox)"
    )
    parser.add_argument("--profile", choices=("quick", "full"), default="full")
    parser.add_argument(
        "--case",
        choices=tuple(CASES),
        action="append",
        help="run only the named scenario (repeatable)",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("Python optimization disables provider/fixture assertions; omit -O")
    try:
        # The fixture imports these exact types whether invoked as script or module.
        sys.modules.setdefault("smoke", sys.modules[__name__])
        spec = importlib.util.spec_from_file_location("consumer_fixture", args.fixture.resolve())
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        run(module.fixture, args.case, profile=args.profile)
    except ContractFailure as error:
        print(f"FAIL smoke: {error}", file=sys.stderr)
        return 1
    except Exception:
        # Arbitrary application exceptions may contain credentials or database rows.
        print(
            "FAIL smoke: fixture or contract failed; inspect the selected scenario locally",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
