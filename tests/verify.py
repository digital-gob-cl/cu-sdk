"""Build, install and exercise all server SDKs. Run with: python tests/verify.py.

The test builds use a compile-time-only loopback seam. Production packages are
built separately and must not export it. Neither build is published.
"""

import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse

from provider import CLIENT_ID, FIXTURES, SECRET, Provider, digest

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "target/proof"
REDIRECT = "https://example.gob.cl/auth/%63allback"
LOGOUT = "https://example.gob.cl/"
sys.path.insert(0, str(ROOT))


def run(command, cwd=ROOT, env=None):
    print("+", " ".join(map(str, command)), flush=True)
    command = list(map(str, command))
    command[0] = shutil.which(command[0]) or command[0]
    subprocess.run(command, cwd=cwd, env=env, check=True)


def build(kind, release=False):
    from tools.package import pack_npm

    env = os.environ.copy()
    env.pop("CARGO_ENCODED_RUSTFLAGS", None)
    if kind == "test":
        env["RUSTFLAGS"] = env.get("RUSTFLAGS", "") + " --cfg cu_test"
    else:
        # Cargo also reads CARGO_BUILD_RUSTFLAGS and CARGO_TARGET_<TRIPLE>_RUSTFLAGS.
        for name, value in env.items():
            if name.endswith("RUSTFLAGS") and "cu_test" in value:
                raise ValueError(f"{name} enables the test API in a production build")
    env["CARGO_TARGET_DIR"] = str(ROOT / ("target/instrumented" if kind == "test" else "target"))
    destination = OUT / kind
    js = destination / "js"
    js.mkdir(parents=True, exist_ok=True)
    flags = ["--release"] if release else []
    run(
        ["cargo", "build", "--locked", "-p", "cu-sdk", "--example", "contract_driver", *flags],
        env=env,
    )
    run(
        [
            "node",
            ROOT / "sdk-js/node_modules/@napi-rs/cli/dist/cli.js",
            "build",
            "--platform",
            "--no-js",
            "--dts",
            "index.d.ts",
            "--output-dir",
            js,
            *flags,
        ],
        cwd=ROOT / "sdk-js",
        env=env,
    )
    for file in ("package.json", "index.js", "browser.js", "LICENSE", "README.md"):
        shutil.copy2(ROOT / "sdk-js" / file, js / file)
    run(
        [
            "maturin",
            "build",
            "--locked",
            "--manifest-path",
            "sdk-uniffi/Cargo.toml",
            "--out",
            destination / "wheels",
            *flags,
        ],
        env=env,
    )
    pack_npm(js, destination, require_all=False)
    suffix = ".exe" if os.name == "nt" else ""
    profile = "release" if release else "debug"
    shutil.copy2(
        Path(env["CARGO_TARGET_DIR"]) / f"{profile}/examples/contract_driver{suffix}",
        destination / f"rust-consumer{suffix}",
    )


def install(kind):
    destination = OUT / kind
    consumer = destination / "consumer"
    if consumer.exists():
        shutil.rmtree(consumer)
    consumer.mkdir()
    run([sys.executable, "-m", "venv", consumer / "venv"])
    python = consumer / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    wheels = list((destination / "wheels").glob("*.whl"))
    assert len(wheels) == 1, "one native wheel per tested target"
    run([python, "-m", "pip", "install", "--no-index", "--no-deps", wheels[0]])
    adapter = destination / "asgi-source"
    shutil.copytree(
        ROOT / "adapters/asgi",
        adapter,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("build", "*.egg-info", "__pycache__"),
    )
    run(
        [
            python,
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            adapter,
            "--wheel-dir",
            destination / "adapters",
        ]
    )
    (adapter_wheel,) = (destination / "adapters").glob("*.whl")
    run([python, "-m", "pip", "install", "--no-index", "--no-deps", adapter_wheel])
    run([python, "-m", "pip", "install", "uvicorn==0.34.3"])
    package = destination / "claveunica-server-0.2.3.tgz"
    natives = list(destination.glob("claveunica-server-*-0.2.3.tgz"))
    assert len(natives) == 1, "one native npm prebuild per tested target"
    for runtime in ("node", "bun"):
        directory = consumer / runtime
        directory.mkdir()
        (directory / "package.json").write_text('{"private":true,"type":"module"}\n')
        run(
            ["bun", "add", "--ignore-scripts", *natives, package]
            if runtime == "bun"
            else [
                "npm",
                "install",
                "--ignore-scripts",
                "--no-audit",
                "--no-fund",
                *natives,
                package,
            ],
            cwd=directory,
        )
        assert not list((directory / "node_modules/claveunica-server").glob("*.node")), (
            "wrapper must use its native dependency"
        )
        assert not (directory / "node_modules/claveunica-server/node_modules").exists(), (
            "wrapper resolved its own (registry) native copy"
        )
        shutil.copy2(ROOT / "tests/consumer.mjs", directory / "consumer.mjs")
    shutil.copy2(ROOT / "tests/consumer.py", consumer / "consumer.py")
    return consumer


class Consumer:
    def __init__(self, kind, language, script="consumer.mjs", extra_env=None):
        base = OUT / kind
        directory = base / "consumer"
        if language == "python":
            command = [
                directory / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python"),
                directory / "consumer.py",
            ]
        elif language == "rust":
            command = [base / ("rust-consumer.exe" if os.name == "nt" else "rust-consumer")]
        else:
            directory /= language
            command = (
                [shutil.which(language)]
                + (["--expose-gc"] if language == "node" else [])
                + [script]
            )
        self.stderr_path = base / f"{language}-{Path(script).stem}.stderr"
        self.stderr = self.stderr_path.open("w")
        env = os.environ.copy()
        env.update(extra_env or {})
        env.pop("PYTHONPATH", None)
        env["PATH"] = ""  # Installed consumers cannot invoke Rust or an install-time compiler.
        self.process = subprocess.Popen(
            command,
            cwd=directory,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.stderr,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        self.answers = queue.Queue()

        def read():
            for line in self.process.stdout:
                self.answers.put(line)

        self.reader = threading.Thread(target=read, daemon=True)
        self.reader.start()
        self.language = language
        self.count = 0

    def call(self, op, **fields):
        self.process.stdin.write(json.dumps({"op": op, **fields}) + "\n")
        self.process.stdin.flush()
        try:
            result = json.loads(self.answers.get(timeout=25))
        except queue.Empty:
            raise AssertionError(
                f"{self.language}: consumer stalled or crashed; see {self.stderr_path}"
            ) from None
        assert SECRET not in json.dumps(result), "credential leaked in public output"
        assert "SYNTHETIC_TOKEN_" not in json.dumps(result), "token leaked in public output"
        self.count += 1
        return result

    def close(self):
        self.process.stdin.close()
        self.process.wait(timeout=10)
        self.reader.join(timeout=1)
        self.stderr.close()
        assert self.process.returncode == 0, f"{self.language}: consumer process failed"
        logs = self.stderr_path.read_text()
        assert SECRET not in logs and "SYNTHETIC_TOKEN_" not in logs, "secrets in stderr"
        assert not logs.strip("\r\n"), f"unexpected consumer stderr: {self.stderr_path}"


def new(consumer, provider=None, **overrides):
    data = dict(clientId=CLIENT_ID, secret=SECRET, redirect=REDIRECT, logout=LOGOUT)
    if provider:
        data.update(origin=provider.origin, time=1700000000)
    data.update(overrides)
    return consumer.call("new", **data)


def begin(consumer, client, lifetime=600):
    login = consumer.call("begin", client=client)
    assert "error" not in login, login
    params = urllib.parse.parse_qs(urllib.parse.urlsplit(login["url"]).query)
    state = params["state"][0]
    record = json.loads(login["record"])
    prefix, attributes = (
        "__Host-cu_state=",
        "; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=3600",
    )
    assert login["cookie"].startswith(prefix) and login["cookie"].endswith(attributes)
    secret = login["cookie"].removeprefix(prefix).removesuffix(attributes)
    assert len(secret) == len(state) == len(record["verifier"]) == 43
    assert len({secret, state, record["verifier"]}) == 3
    assert state == digest(secret) and secret not in login["url"]
    assert state not in login["record"] and secret not in login["record"]
    assert record["state_hash"] == login["key"] == digest(state)
    assert digest(record["verifier"]) == params["code_challenge"][0]
    assert record["expires_at"] == record["created_at"] + lifetime == login["expiry"]
    for sensitive in (secret, state, record["verifier"], SECRET):
        assert sensitive not in login["implicit"]
    return login, state, secret


def bound(consumer, provider, client, mode="ok", lifetime=600):
    login, state, secret = begin(consumer, client, lifetime)
    code = provider.register(login["url"], mode)
    callback = consumer.call(
        "bind",
        client=client,
        query=urllib.parse.urlencode(dict(state=state, code=code)),
        cookie="__Host-cu_state=" + secret,
    )
    assert callback["key"] == login["key"]
    for sensitive in (secret, state, code):
        assert sensitive not in callback["implicit"]
    return login, callback["callback"], code


def check(consumer, provider=None):
    result = new(consumer, provider)
    client = result["client"]
    assert result["testApi"] == bool(provider), "test-only API leaked into production"
    # Independent RFC 7636 Appendix B vector checks our verifier oracle.
    assert (
        digest("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk")
        == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    )
    for invalid in (
        "http://example.gob.cl/auth",
        "https://example.gob.cl/auth?x=1",
        "https://example.gob.cl/auth#x",
        "https://user@example.gob.cl/auth",
        "https://EXAMPLE.gob.cl/auth",
        "https://example.gob.cl/a/../auth",
    ):
        assert new(consumer, redirect=invalid).get("error") == "InvalidConfiguration", invalid
    origin = "https://accounts.example.gob.cl:8443"
    alternate = new(consumer, providerOrigin=origin)["client"]
    assert begin(consumer, alternate)[0]["url"].startswith(origin + "/openid/authorize/?")
    assert consumer.call("logout", client=alternate)["url"].startswith(
        origin + "/api/v1/accounts/app/logout?"
    )
    for invalid in (
        "",
        "http://example.gob.cl",
        "https://localhost",
        "https://@example.gob.cl",
        "https://user:CONFIG_VALUE_SENTINEL@example.gob.cl",
        origin + "/",
        origin + "/x/..",
        origin + "/openid",
        origin + "?",
        origin + "#",
        origin + "\\path",
    ):
        result = new(consumer, providerOrigin=invalid)
        assert (
            result.get("error") == "InvalidConfiguration" and result["field"] == "provider_origin"
        ), result
        assert "CONFIG_VALUE_SENTINEL" not in json.dumps(result)
    for override, field, reason in (
        ({"flowLifetimeSeconds": 599}, "flow_lifetime_seconds", "OutOfRange"),
        ({"flowLifetimeSeconds": 1801}, "flow_lifetime_seconds", "OutOfRange"),
        ({"providerTimeoutSeconds": 0}, "provider_timeout_seconds", "OutOfRange"),
        ({"providerTimeoutSeconds": 11}, "provider_timeout_seconds", "OutOfRange"),
        ({"clientId": ""}, "client_id", "Required"),
        ({"secret": ""}, "client_secret", "Required"),
        ({"secret": "CONFIG_VALUE_SENTINEL" * 300}, "client_secret", "TooLong"),
        ({"clientId": "CONFIG_VALUE_SENTINEL\x7f"}, "client_id", "ControlCharacter"),
        ({"secret": "CONFIG_VALUE_SENTINEL\n"}, "client_secret", "ControlCharacter"),
        ({"clientId": "CONFIG_VALUE_SENTINEL "}, "client_id", "SurroundingSpace"),
        ({"secret": "\ufeffCONFIG_VALUE_SENTINEL"}, "client_secret", "SurroundingSpace"),
        ({"redirect": ""}, "redirect_uri", "Required"),
        ({"redirect": "CONFIG_VALUE_SENTINEL"}, "redirect_uri", "InvalidUrl"),
        (
            {"redirect": "http://example.gob.cl/CONFIG_VALUE_SENTINEL"},
            "redirect_uri",
            "HttpsRequired",
        ),
        (
            {"redirect": "https://localhost/CONFIG_VALUE_SENTINEL"},
            "redirect_uri",
            "LoopbackNotAllowed",
        ),
        ({"redirect": "https://127.0.0.1/auth"}, "redirect_uri", "LoopbackNotAllowed"),
        ({"redirect": "https://localhost./auth"}, "redirect_uri", "LoopbackNotAllowed"),
        ({"redirect": "https://x.localhost/auth"}, "redirect_uri", "LoopbackNotAllowed"),
        ({"redirect": "https://0.0.0.0/auth"}, "redirect_uri", "LoopbackNotAllowed"),
        ({"redirect": "https://[::]/auth"}, "redirect_uri", "LoopbackNotAllowed"),
        ({"redirect": "https://[::ffff:0:0]/auth"}, "redirect_uri", "LoopbackNotAllowed"),
        (
            {"redirect": "https://example.gob.cl/auth?CONFIG_VALUE_SENTINEL"},
            "redirect_uri",
            "ForbiddenUrlComponent",
        ),
        (
            {"redirect": "https://EXAMPLE.gob.cl/CONFIG_VALUE_SENTINEL"},
            "redirect_uri",
            "NonCanonicalUrl",
        ),
        (
            {"logout": "https://other.gob.cl/CONFIG_VALUE_SENTINEL"},
            "post_logout_uris",
            "OriginMismatch",
        ),
        ({"cookieName": "CONFIG_VALUE_SENTINEL"}, "cookie_name", "InvalidCookieName"),
        ({"cookieName": "__Host-"}, "cookie_name", "InvalidCookieName"),
    ):
        result = new(consumer, **override)
        assert (result.get("error"), result.get("field"), result.get("reason")) == (
            "InvalidConfiguration",
            field,
            reason,
        ), result
        assert "CONFIG_VALUE_SENTINEL" not in json.dumps(result), "configuration value leaked"
    custom = new(consumer, cookieName="__Host-another_integration")["client"]
    custom_flow = consumer.call("begin", client=custom)
    assert custom_flow["cookie"].startswith("__Host-another_integration=")
    assert consumer.call("logout", client=custom)["cookie"].startswith(
        "__Host-another_integration=;"
    )
    destinations = [LOGOUT, LOGOUT + "auth/failed", LOGOUT + "auth/denied", LOGOUT + "%64one"]
    configured = new(consumer, provider, additionalLogoutUris=destinations[1:])["client"]
    assert (
        consumer.call("logout", client=configured)["url"]
        == consumer.call("logoutTo", client=configured, destination=destinations[0])["url"]
    )
    for destination in destinations:
        selected = urllib.parse.urlsplit(
            consumer.call("logoutTo", client=configured, destination=destination)["url"]
        )
        assert selected.scheme == ("http" if provider else "https")
        assert selected.netloc == (
            urllib.parse.urlsplit(provider.origin).netloc
            if provider
            else "accounts.claveunica.gob.cl"
        )
        assert selected.path == "/api/v1/accounts/app/logout"
        assert urllib.parse.parse_qs(selected.query) == {"redirect": [destination]}
    for destination in (
        LOGOUT + "unlisted",
        LOGOUT + "done",  # Same decoded path is not the same configured spelling.
        LOGOUT + "auth/denied?next=CONFIG_VALUE_SENTINEL",
        "https://other.gob.cl/CONFIG_VALUE_SENTINEL",
        "/auth/failed",
    ):
        result = consumer.call("logoutTo", client=configured, destination=destination)
        assert (result.get("error"), result.get("field"), result.get("reason")) == (
            "InvalidConfiguration",
            "post_logout_uris",
            "UnregisteredDestination",
        ), result
        assert "CONFIG_VALUE_SENTINEL" not in json.dumps(result)
    for destination, reason in (
        ("", "Required"),
        ("https://other.gob.cl/", "OriginMismatch"),
        ("https://example.gob.cl:8443/", "OriginMismatch"),
        (LOGOUT + "?next=x", "ForbiddenUrlComponent"),
        (LOGOUT + "#fragment", "ForbiddenUrlComponent"),
        ("https://user@example.gob.cl/", "ForbiddenUrlComponent"),
        ("https://EXAMPLE.gob.cl/", "NonCanonicalUrl"),
        (LOGOUT + "a/../auth/failed", "NonCanonicalUrl"),
        ("http://example.gob.cl/", "HttpsRequired"),
        ("https://127.0.0.1/", "LoopbackNotAllowed"),
    ):
        result = new(consumer, additionalLogoutUris=[destinations[1], destination])
        assert (result.get("error"), result.get("field"), result.get("reason")) == (
            "InvalidConfiguration",
            "post_logout_uris",
            reason,
        ), result
    extra = [LOGOUT + f"landing/{index}" for index in range(8)]
    assert "client" in new(consumer, additionalLogoutUris=extra[:7])
    result = new(consumer, additionalLogoutUris=extra)
    assert (result.get("error"), result.get("field"), result.get("reason")) == (
        "InvalidConfiguration",
        "post_logout_uris",
        "TooMany",
    ), result
    for value, expected in (
        ("12345678-5", "12345678-5"),
        ("10.000.013-k", "10000013-K"),
        ("10000004-0", "10000004-0"),
        ("1234567-4", "1234567-4"),
        ("999.999-k", "999999-K"),
        ("123-6", "123-6"),
        ("1-9", "1-9"),
    ):
        assert consumer.call("run", value=value) == {"run": expected}
    for value in ("12345678-4", "01234567-4", "0-0", "-0", "123-5", "123456789-6"):
        assert consumer.call("run", value=value)["error"] == "InvalidIdentity"
    # Headers are Latin-1 text, as HTTP servers deliver them.
    cookie = "__Host-cu_state=VALUE"
    for prefix in (*map(chr, range(256)), "\xc2\xa0", "\xc2\x85", "\xe2\x80\x83", "\xef\xbb\xbf"):
        assert consumer.call("cookie", header="a=1; " + prefix + cookie) == {
            "value": "VALUE" if prefix in (" ", "\t", ";") else None
        }, (consumer.language, prefix)
    for header, value in (
        ("", None),
        (cookie + " \t; b=2", "VALUE"),
        ("acento=\xe9; " + cookie, "VALUE"),
        ("__Host-cu_state=", ""),
        (cookie + "; " + cookie, None),
        (cookie + "\xe9", None),
        ("__Host-cu_state =VALUE", None),
        ("__host-cu_state=VALUE", None),
        ("__Host-cu_state_2=VALUE", None),
    ):
        assert consumer.call("cookie", header=header) == {"value": value}, header
    first, state, secret = begin(consumer, client)
    second, other, other_secret = begin(consumer, client)
    assert state != other and first["key"] != second["key"]
    assert json.loads(first["record"])["verifier"] != json.loads(second["record"])["verifier"]
    for query, cookie, error in (
        ("code=x", secret, "InvalidState"),
        (f"state={state}&code=x", other_secret, "InvalidState"),
        (f"state={state}&code=x", "", "InvalidState"),
        (f"state={state}&code=x", state, "InvalidState"),
        (f"state={secret}&code=x", secret, "InvalidState"),
        (f"state={state}&state={state}&code=x", secret, "InvalidCallback"),
        (f"state={state}&code=x&code=y", secret, "InvalidCallback"),
        (f"state={state}&error=x&error=y", secret, "InvalidCallback"),
        (f"state={state}&code=%GG", secret, "InvalidCallback"),
        (f"state={state}&code=%ff", secret, "InvalidCallback"),
        (f"state={state}", secret, "InvalidCallback"),
        ("x" * 8193, secret, "InvalidCallback"),
    ):
        assert (
            consumer.call(
                "bind", client=client, query=query, cookie="__Host-cu_state=" + cookie
            ).get("error")
            == error
        )
    denied = consumer.call(
        "bind",
        client=client,
        query=f"state={state}&code=never-exchange&error=access_denied",
        cookie="__Host-cu_state=" + secret,
    )
    result = consumer.call(
        "complete", client=client, callback=denied["callback"], record=first["record"]
    )
    assert result["error"] == "AccessDenied"
    assert result["field"] is None and result["reason"] is None
    logout = consumer.call("logout", client=client)
    assert urllib.parse.parse_qs(urllib.parse.urlsplit(logout["url"]).query) == {
        "redirect": [LOGOUT]
    }
    assert "Max-Age=0" in logout["cookie"] and "HttpOnly" in logout["cookie"]
    if not provider:
        assert urllib.parse.urlsplit(first["url"]).netloc == "accounts.claveunica.gob.cl"
        return
    for case in FIXTURES["cases"]:
        login, callback, code = bound(consumer, provider, client, case["name"])
        result = consumer.call("complete", client=client, callback=callback, record=login["record"])
        if "error" in case:
            assert result.get("error") == case["error"], (consumer.language, case["name"], result)
            assert result["field"] is None and result["reason"] is None
        else:
            assert result["run"] == case["run"]
            assert result["password_update_required"] is (case["name"] == "password-required")
            assert result["nombres"] == ([] if case["name"] == "no-names" else ["María", "José"])
            assert result["apellidos"] == ([] if case["name"] == "no-names" else ["Pérez", "Muñoz"])
        assert provider.flows[code]["token"] == 1
        assert provider.flows[code]["userinfo"] <= 1
        if consumer.language != "rust":
            assert (
                consumer.call("complete", client=client, callback=callback, record=login["record"])[
                    "error"
                ]
                == "ExpiredOrUsedFlow"
            )
    for lifetime, worker_lifetime, delta, expected in (
        (600, 600, -61, "InvalidStoredLogin"),
        (600, 600, -60, None),
        (600, 1800, 599, None),
        (600, 1800, 600, "ExpiredOrUsedFlow"),
        (600, 600, 601, "ExpiredOrUsedFlow"),
        (1800, 1800, 901, None),
        (1800, 600, 1799, None),
        (1800, 600, 1800, "ExpiredOrUsedFlow"),
        (1800, 1800, 1200, "CodeRejected"),
        (999, 600, 998, None),
    ):
        starter = new(consumer, provider, flowLifetimeSeconds=lifetime)["client"]
        later = new(
            consumer, provider, time=1700000000 + delta, flowLifetimeSeconds=worker_lifetime
        )["client"]
        login, state, secret = begin(consumer, starter, lifetime)
        code = provider.register(
            login["url"], "invalid-grant" if expected == "CodeRejected" else "ok"
        )
        callback = consumer.call(
            "bind",
            client=later,
            query=f"state={state}&code={code}",
            cookie="__Host-cu_state=" + secret,
        )["callback"]
        result = consumer.call("complete", client=later, callback=callback, record=login["record"])
        assert result.get("error") == expected, (lifetime, worker_lifetime, delta, result)
        if expected is None:
            assert result["run"] == "12345678-5"
        assert provider.flows[code]["token"] == int(expected in (None, "CodeRejected"))
    foreign = new(consumer, provider, providerOrigin=origin)["client"]
    login, state, secret = begin(consumer, client)
    code = provider.register(login["url"])
    callback = consumer.call(
        "bind",
        client=foreign,
        query=f"state={state}&code={code}",
        cookie="__Host-cu_state=" + secret,
    )["callback"]
    assert (
        consumer.call("complete", client=foreign, callback=callback, record=login["record"])[
            "error"
        ]
        == "InvalidStoredLogin"
    )
    assert provider.flows[code]["token"] == 0
    extended = new(consumer, provider, flowLifetimeSeconds=1800)["client"]
    for issuer, lifetime, change in (
        (client, 600, {"version": 2}),
        (client, 600, {"binding": "foreign"}),
        (client, 600, {"state_hash": "foreign"}),
        (client, 600, {"verifier": "short"}),
        (client, 600, {"expires_at": 1700000999}),
        (extended, 1800, {"expires_at": 1700000999}),
        (client, 600, {"extra": "field"}),
    ):
        login, callback, code = bound(consumer, provider, issuer, lifetime=lifetime)
        record = json.loads(login["record"])
        record.update(change)
        assert (
            consumer.call("complete", client=client, callback=callback, record=json.dumps(record))[
                "error"
            ]
            == "InvalidStoredLogin"
        )
        assert provider.flows[code]["token"] == 0
    if consumer.language != "rust":
        login, callback, code = bound(consumer, provider, client, "slow")
        results = consumer.call("race", client=client, callback=callback, record=login["record"])[
            "results"
        ]
        assert sum(result.get("run") == "12345678-5" for result in results) == 1
        assert sum(result.get("error") == "ExpiredOrUsedFlow" for result in results) == 1
        assert provider.flows[code]["token"] == 1
        login, callback, code = bound(consumer, provider, client, "slow")
        result = consumer.call(
            "responsive", client=client, callback=callback, record=login["record"]
        )
        assert result["run"] == "12345678-5" and result["ticks"] >= 5, result
        client = new(consumer, provider)["client"]
    short = new(consumer, provider, providerTimeoutSeconds=1)["client"]
    for mode in ("timeout", "userinfo-timeout"):
        login, callback, code = bound(consumer, provider, short, mode)
        start = time.monotonic()
        result = consumer.call("complete", client=short, callback=callback, record=login["record"])
        assert result["error"] == "ProviderUnavailable" and 0.8 <= time.monotonic() - start < 3
        assert provider.flows[code]["token"] == 1
        assert provider.flows[code]["userinfo"] == int(mode == "userinfo-timeout")
    login, callback, code = bound(consumer, provider, client, "timeout")
    start = time.monotonic()
    result = consumer.call("complete", client=client, callback=callback, record=login["record"])
    assert result["error"] == "ProviderUnavailable"
    assert 9 <= time.monotonic() - start < 13
    assert provider.flows[code]["token"] == 1 and provider.flows[code]["userinfo"] == 0


def exercise(kind, language):
    provider = Provider().start() if kind == "test" else None
    consumer = Consumer(kind, language)
    try:
        check(consumer, provider)
        if provider:
            assert not provider.violations, provider.violations
            assert provider.leaks == 0, "redirect forwarded credentials"
        return {
            "build": kind,
            "runtime": language,
            "public_api_calls": consumer.count,
            "token_requests": sum(flow["token"] for flow in provider.flows.values())
            if provider
            else 0,
            "credential_forwarding": 0,
        }
    finally:
        consumer.close()
        if provider:
            provider.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--release", action="store_true")
    parser.add_argument("--kind", choices=("prod", "test", "both"), default="both")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    results = []
    for kind in ("prod", "test") if args.kind == "both" else (args.kind,):
        if not args.skip_build:
            build(kind, args.release)
            install(kind)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            for result in pool.map(
                lambda language: exercise(kind, language), ("rust", "python", "bun", "node")
            ):
                results.append(result)
                print("PASS", json.dumps(result), flush=True)
        from fetch import exercise as exercise_fetch

        for language in ("bun", "node"):
            exercise_fetch(kind, language)
        from asgi import exercise as exercise_asgi

        exercise_asgi(kind)
        if kind == "test":
            python = (
                OUT
                / kind
                / "consumer/venv"
                / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            )
            run([python, ROOT / "tests/sync_worker.py"])
    (OUT / "results.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
