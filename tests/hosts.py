"""Real HTTP routes, independent workers and SQLite commit failures in every host."""

import concurrent.futures
import http.client
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import time
import urllib.parse

from provider import CLIENT_ID, SECRET, Provider, digest
from verify import ROOT, OUT, run


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def request(port, path="/", cookie="", method="GET", body=None, origin=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    headers = {"Cookie": cookie, "X-Request-ID": "UNTRUSTED_REQUEST_ID_SENTINEL"}
    if origin:
        headers.update(Origin=origin, **{"Content-Type": "application/x-www-form-urlencoded"})
    connection.request(method, path, body=body, headers=headers)
    response = connection.getresponse()
    result = (response.status, response.headers, response.read().decode())
    connection.close()
    assert SECRET not in result[2] and "SYNTHETIC_TOKEN_" not in result[2]
    return result


class Workers:
    def __init__(self, language, provider, database, allowed=None, identity_only=False):
        self.ports = [port(), port()]
        self.origin = f"http://127.0.0.1:{self.ports[0]}"
        self.processes = []
        self.logs = []
        self.expected_logs = {}
        self.sensitive = {
            SECRET,
            CLIENT_ID,
            "SYNTHETIC_TOKEN_",
            "María José",
            "12345678-5",
            "UNTRUSTED_REQUEST_ID_SENTINEL",
        }
        for index, number in enumerate(self.ports):
            env = os.environ.copy()
            for key in (
                "APP_ORIGIN",
                "CU_DATABASE",
                "PORT",
                "LOG_LEVEL",
                "CU_ALLOWED_RUN",
                "CU_IDENTITY_ONLY",
            ):
                env.pop(key, None)
            profile_file = database.parent / f"profiles-{index}.json"
            profile_file.write_text(
                json.dumps(
                    {
                        "development": {
                            "APP_ORIGIN": "https://wrong.example.gob.cl",
                            "CU_DATABASE": str(database) + ".wrong",
                        },
                        "qa": {
                            "APP_ORIGIN": self.origin,
                            "CU_DATABASE": str(database),
                            "PORT": str(number),
                            "LOG_LEVEL": "debug",
                        },
                    }
                )
            )
            env.update(
                CU_PROFILE="qa",
                CU_PROFILES_FILE=str(profile_file),
                CU_TEST_PROVIDER=provider.origin,
                CU_CLIENT_ID=CLIENT_ID,
                CU_CLIENT_SECRET=SECRET,
            )
            if allowed:
                env["CU_ALLOWED_RUN"] = allowed
            if identity_only:
                env["CU_IDENTITY_ONLY"] = "1"
            if language == "rust":
                command = [
                    ROOT
                    / "target/instrumented/debug"
                    / ("cu-host-example.exe" if os.name == "nt" else "cu-host-example")
                ]
            elif language == "python":
                command = [
                    OUT
                    / "test/consumer/venv"
                    / ("Scripts/python.exe" if os.name == "nt" else "bin/python"),
                    ROOT / "tests/host.py",
                ]
            else:
                command = [shutil.which(language), ROOT / "tests/host.mjs"]
            log = (database.parent / f"{language}-{index}.log").open("w+", encoding="utf-8")
            self.logs.append(log)
            process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=log)
            self.processes.append(process)
            for _ in range(100):
                if process.poll() is not None:
                    raise AssertionError(f"{language} host crashed: {log.name}")
                try:
                    if request(number)[0] == 200:
                        break
                except OSError:
                    time.sleep(0.05)
            else:
                raise AssertionError(f"{language} host not ready")

    def expect_log(self, headers, event, code=None):
        request_id = headers["X-Request-ID"]
        assert request_id and request_id != "UNTRUSTED_REQUEST_ID_SENTINEL"
        assert request_id not in self.expected_logs
        self.expected_logs[request_id] = (event, code)

    def close(self):
        for process in self.processes:
            process.terminate()
            process.wait(timeout=10)
        records = {}
        for log in self.logs:
            log.seek(0)
            output = log.read()
            for sensitive in self.sensitive:
                assert sensitive not in output, f"Sensitive data in {log.name}"
            for line in output.splitlines():
                if not line.startswith("{"):
                    continue  # Runtime warnings are separate from host JSON events.
                record = json.loads(line)
                assert set(record) == {
                    "timestamp_ms",
                    "level",
                    "event",
                    "environment",
                    "request_id",
                    "status",
                    "code",
                    "duration_ms",
                }
                assert record["environment"] == "qa"
                assert record["duration_ms"] >= 0 and record["timestamp_ms"] > 0
                assert record["request_id"] not in records, "Duplicate or reused request ID"
                records[record["request_id"]] = record
                for sensitive in self.sensitive:
                    assert sensitive not in json.dumps(record, ensure_ascii=False)
            log.close()
        for request_id, expected in self.expected_logs.items():
            record = records[request_id]
            assert (record["event"], record["code"]) == expected, record


def flow(workers, provider, mode="ok"):
    status, headers, _ = request(workers.ports[0], "/auth/login")
    assert status == 303
    assert headers["Cache-Control"] == "no-store" and headers["Referrer-Policy"] == "no-referrer"
    assert "HttpOnly" in headers["Set-Cookie"] and "Secure" in headers["Set-Cookie"]
    workers.expect_log(headers, "cu.login.started")
    cookie_seconds = int(re.search(r"Max-Age=([0-9]+)", headers["Set-Cookie"])[1])
    assert cookie_seconds > 600, "a return after the flow expires must still carry the cookie"
    cookie = headers["Set-Cookie"].split(";", 1)[0]
    code = provider.register(headers["Location"], mode)
    state = provider.flows[code]["params"]["state"]
    workers.sensitive.update((code, state, cookie.split("=", 1)[1]))
    path = "/auth/callback?" + urllib.parse.urlencode(dict(code=code, state=state))
    return cookie, path, code, state


def check_ended_session(workers, provider, db, session):
    logout = provider.origin + "/api/v1/accounts/app/logout"
    flows = db.execute("SELECT count(*) FROM flows").fetchone()[0]
    for path in ("/", "/auth/login"):
        status, headers, _ = request(workers.ports[0], path, session)
        assert status == 303 and headers["Location"].startswith(logout), path
        (cleared,) = headers.get_all("Set-Cookie")
        assert cleared.startswith("__Host-cu_session=;") and "Max-Age=0" in cleared
        workers.expect_log(headers, "http.request")
    assert db.execute("SELECT count(*) FROM flows").fetchone()[0] == flows
    assert request(workers.ports[0], "/auth/session", session)[0] == 401
    for cookie, origin in ((session, "https://attacker.invalid"), ("", workers.origin)):
        response = request(workers.ports[0], "/auth/logout", cookie, "POST", "csrf=old", origin)
        assert response[0] == 403 and response[1].get("Location") is None
    status, headers, _ = request(
        workers.ports[0], "/auth/logout", session, "POST", "csrf=old", workers.origin
    )
    assert status == 303 and headers["Location"].startswith(logout)
    workers.expect_log(headers, "cu.logout.succeeded")


def commit_failure(db, table):
    db.executescript(f"""
      CREATE TABLE IF NOT EXISTS guard_parent(id INTEGER PRIMARY KEY);
      CREATE TABLE IF NOT EXISTS guard_child(id INTEGER REFERENCES guard_parent(id) DEFERRABLE INITIALLY DEFERRED);
      CREATE TRIGGER fail_commit AFTER DELETE ON {table} BEGIN INSERT INTO guard_child VALUES (987654); END;
    """)


def exercise(language):
    directory = OUT / "hosts" / language
    if directory.exists():
        shutil.rmtree(directory)
    directory.mkdir(parents=True)
    database = directory / "host.sqlite"
    provider = Provider().start()
    workers = Workers(language, provider, database)

    def deletion_committed(params):
        with sqlite3.connect(database) as connection:
            assert (
                connection.execute(
                    "SELECT count(*) FROM flows WHERE key = ?", (digest(params["state"]),)
                ).fetchone()[0]
                == 0
            ), "provider called before durable consumption"

    provider.on_token = deletion_committed
    db = sqlite3.connect(database)
    try:
        if os.name != "nt":
            for file in directory.glob("host.sqlite*"):
                assert file.stat().st_mode & 0o077 == 0, (language, file.name)
        for method, path, event in (
            ("POST", "/auth/login", "cu.login.failed"),
            ("GET", "/auth/logout", "cu.logout.failed"),
        ):
            status, headers, _ = request(workers.ports[0], path, method=method)
            assert status == 405 and headers["Content-Security-Policy"].startswith(
                "default-src 'none'"
            )
            workers.expect_log(headers, event, "RequestRejected")
        assert request(workers.ports[0], "/", method="TRACE")[0] in (404, 405)
        status, headers, _ = request(
            workers.ports[0], "/auth/logout", method="POST", body=b"\xff", origin=workers.origin
        )
        assert status == 403
        workers.expect_log(headers, "cu.logout.failed", "RequestRejected")
        cookie, path, code, state = flow(workers, provider, "slow")
        saved = db.execute("SELECT record FROM flows WHERE key = ?", (digest(state),)).fetchone()[0]
        assert state not in saved
        workers.sensitive.add(json.loads(saved)["verifier"])
        lookalike = "a=1; \u00a0"
        for wrong in ("", "__Host-cu_state=" + state, cookie + "; " + cookie, lookalike + cookie):
            status, headers, _ = request(workers.ports[0], path, wrong)
            assert status == 403 and headers.get("Set-Cookie") is None
            workers.expect_log(headers, "cu.login.failed", "InvalidState")
        assert db.execute("SELECT count(*) FROM flows").fetchone()[0] == 1
        assert provider.flows[code]["token"] == 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda number: request(number, path, cookie), workers.ports))
        success = [response for response in responses if response[1].get("Location") == "/"]
        assert len(success) == 1, (language, [response[0] for response in responses])
        workers.expect_log(success[0][1], "cu.login.succeeded")
        assert provider.flows[code]["token"] == provider.flows[code]["userinfo"] == 1
        assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 1
        (session,) = [
            value
            for value in success[0][1].get_all("Set-Cookie")
            if value.startswith("__Host-cu_session=")
        ]
        assert "Max-Age=86400" in session
        session = session.split(";", 1)[0]
        assert request(workers.ports[1], "/auth/session", session)[0] == 200
        assert request(workers.ports[1], "/auth/session", "acento=é; " + session)[0] == 200
        assert request(workers.ports[1], "/auth/session", lookalike + session)[0] == 401
        status, _, html = request(workers.ports[0], "/", session)
        assert status == 200 and "María José" in html
        csrf = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
        workers.sensitive.update((session.split("=", 1)[1], csrf))
        replay = request(workers.ports[0], path, cookie)
        assert replay[1]["Location"].startswith(provider.origin + "/api/v1/accounts/app/logout")
        assert provider.flows[code]["token"] == 1
        workers.expect_log(replay[1], "cu.login.failed", "ExpiredOrUsedFlow")
        for body, origin in (
            (f"csrf={csrf}", "https://attacker.invalid"),
            ("csrf=wrong", workers.origin),
            (f"csrf={csrf}&csrf={csrf}", workers.origin),
        ):
            assert (
                request(workers.ports[0], "/auth/logout", session, "POST", body, origin)[0] == 403
            )
        connection = http.client.HTTPConnection("127.0.0.1", workers.ports[0], timeout=15)
        connection.putrequest("POST", "/auth/logout")
        for name, value in (
            ("Origin", workers.origin),
            ("Origin", "https://attacker.invalid"),
            ("Content-Type", "application/x-www-form-urlencoded"),
            ("Cookie", session),
            ("Content-Length", str(len(f"csrf={csrf}"))),
        ):
            connection.putheader(name, value)
        connection.endheaders(f"csrf={csrf}".encode())
        assert connection.getresponse().status == 403
        connection.close()
        commit_failure(db, "sessions")
        status, headers, _ = request(
            workers.ports[0], "/auth/logout", session, "POST", f"csrf={csrf}", workers.origin
        )
        assert status == 503 and headers.get("Location") is None
        workers.expect_log(headers, "cu.logout.failed", "HostUnavailable")
        assert request(workers.ports[1], "/auth/session", session)[0] == 200
        db.execute("DROP TRIGGER fail_commit")
        (expiry,) = db.execute("SELECT expires_at FROM sessions").fetchone()
        assert 3590 < expiry - time.time() <= 3600
        db.execute("UPDATE sessions SET expires_at = ?", (int(time.time()),))
        db.commit()
        check_ended_session(workers, provider, db, session)
        db.execute("UPDATE sessions SET expires_at = ?", (expiry,))
        db.commit()
        status, headers, _ = request(
            workers.ports[0], "/auth/logout", session, "POST", f"csrf={csrf}", workers.origin
        )
        assert status == 303 and headers["Location"].startswith(
            provider.origin + "/api/v1/accounts/app/logout"
        )
        workers.expect_log(headers, "cu.logout.succeeded")
        assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
        assert request(workers.ports[1], "/auth/session", session)[0] == 401
        check_ended_session(workers, provider, db, session)
        for name in ("constructor", "toString", "__proto__", "missing.css"):
            assert request(workers.ports[0], "/assets/cu/" + name)[0] == 404, (language, name)
        assert request(workers.ports[0], "/assets/cu/claveunica.css")[0] == 200
        # A proxy limits /auth/login by its path, so no other spelling may start a login. Bun hides
        # the raw target and reads "\\" as "/"; examples/README.md has the proxy refuse it.
        for path in ("//x/auth/login", "/auth\\login", "/x\\..\\auth/login"):
            if language != "bun" or path.startswith("//"):
                assert request(workers.ports[0], path)[0] == 404, (language, path)
        if language == "bun":
            for host in ("a b", "[", "x:99999"):
                connection = http.client.HTTPConnection("127.0.0.1", workers.ports[0], timeout=3)
                connection.request("GET", "/INVALID_HOST_PATH_SENTINEL", headers={"Host": host})
                assert connection.getresponse().status == 400, host
                connection.close()
            workers.sensitive.add("INVALID_HOST_PATH_SENTINEL")
        # Node pauses the connection of an unread upload; the next request on it must not wait.
        if language == "node":
            connection = http.client.HTTPConnection("127.0.0.1", workers.ports[0], timeout=3)
            # Send one byte of the declared body. The host closes without reading the rest, so
            # writing it all could fail before the response arrives.
            connection.putrequest("POST", "/example.css")
            connection.putheader("Content-Length", "400000")
            connection.endheaders(b"a")
            response = connection.getresponse()
            response.read()
            assert response.status == 404
            connection.request("GET", "/example.css")
            response = connection.getresponse()
            response.read()
            assert response.status == 200
            connection.close()
        for mode in ("denial", "expired", "invalid-grant", "wrong-dv", "commit-failure"):
            cookie, path, code, state = flow(workers, provider, mode)
            if mode == "denial":
                path += "&error=access_denied"
            if mode == "expired":
                db.execute("UPDATE flows SET expires_at = 0")
                db.commit()
            if mode == "commit-failure":
                commit_failure(db, "flows")
            status, headers, _ = request(workers.ports[0], path, cookie)
            workers.expect_log(
                headers,
                "cu.login.failed",
                {
                    "denial": "AccessDenied",
                    "expired": "ExpiredOrUsedFlow",
                    "invalid-grant": "CodeRejected",
                    "wrong-dv": "InvalidIdentity",
                    "commit-failure": "HostUnavailable",
                }[mode],
            )
            if mode == "commit-failure":
                assert status == 503 and headers.get("Location") is None
                assert (
                    db.execute(
                        "SELECT count(*) FROM flows WHERE key = ?", (digest(state),)
                    ).fetchone()[0]
                    == 1
                )
                db.execute("DROP TRIGGER fail_commit")
                db.commit()
            else:
                assert status == 303 and headers["Location"].startswith(
                    provider.origin + "/api/v1/accounts/app/logout"
                )
            assert provider.flows[code]["token"] == (
                1 if mode in ("invalid-grant", "wrong-dv") else 0
            )
            assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
        # A full flow table evicts the oldest flow instead of refusing every new login.
        filler = int(time.time()) + 300
        db.executemany(
            "INSERT INTO flows VALUES (?, '{}', ?)", ((f"FILLER-{n}", filler) for n in range(1000))
        )
        db.commit()
        cookie, path, code, state = flow(workers, provider)
        assert db.execute("SELECT count(*) FROM flows").fetchone()[0] == 1000
        assert not db.execute("SELECT 1 FROM flows WHERE key = 'FILLER-0'").fetchone()
        status, headers, _ = request(workers.ports[0], path, cookie)
        assert status == 303 and headers["Location"] == "/"
        workers.expect_log(headers, "cu.login.succeeded")
        db.execute("DELETE FROM flows")
        db.execute("DELETE FROM sessions")
        db.commit()
        assert not provider.violations, provider.violations
    finally:
        db.close()
        workers.close()
        provider.close()
    # Application rejection and identity-only flows must visit provider logout without a session.
    for identity_only in (False, True):
        provider = Provider().start()
        workers = Workers(
            language,
            provider,
            database,
            allowed="10000013-K" if not identity_only else None,
            identity_only=identity_only,
        )
        try:
            cookie, path, code, _ = flow(workers, provider)
            status, headers, _ = request(workers.ports[0], path, cookie)
            workers.expect_log(
                headers,
                "cu.login.succeeded" if identity_only else "cu.login.failed",
                None if identity_only else "AuthorizationDenied",
            )
            assert status == 303 and headers["Location"].startswith(
                provider.origin + "/api/v1/accounts/app/logout"
            )
            with sqlite3.connect(database) as connection:
                assert connection.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
            assert provider.flows[code]["token"] == 1
        finally:
            workers.close()
            provider.close()
    print(
        f"PASS {language}: independent-worker race, committed consume, replay, forged cookies, denial, expiry, CSRF, failed commits, durable logout; correlated JSON events without secrets/PII",
        flush=True,
    )


def check_profiles(language):
    """Start the production entry points; never follow their provider redirects."""
    directory = OUT / "profiles" / language
    if directory.exists():
        shutil.rmtree(directory)
    directory.mkdir(parents=True)
    if language == "rust":
        command = [
            ROOT
            / "target/debug"
            / ("cu-host-example.exe" if os.name == "nt" else "cu-host-example")
        ]
    elif language == "python":
        command = [
            OUT
            / "prod/consumer/venv"
            / ("Scripts/python.exe" if os.name == "nt" else "bin/python"),
            ROOT / "examples/python/host.py",
        ]
    else:
        command = [shutil.which(language), ROOT / f"examples/javascript/{language}.js"]
    base = os.environ.copy()
    for key in (
        "CU_PROFILE",
        "CU_PROFILES_FILE",
        "APP_ORIGIN",
        "CU_DATABASE",
        "PORT",
        "LOG_LEVEL",
        "CU_ALLOWED_RUN",
        "CU_IDENTITY_ONLY",
    ):
        base.pop(key, None)
    # Even this variable must not switch a production entry point to loopback transport.
    base.update(
        CU_CLIENT_ID=CLIENT_ID, CU_CLIENT_SECRET=SECRET, CU_TEST_PROVIDER="http://127.0.0.1:1"
    )
    profiles = ("development", "qa", "production")
    levels = ("debug", "info", "warn", "error", "off")
    profile_file = directory / "profiles.json"
    for index, level in enumerate((*levels, "info")):
        name = "development" if index == len(levels) else profiles[index % len(profiles)]
        number = port()
        database = directory / f"{index}-{level}.sqlite"
        origin = f"https://{name}.example.gob.cl"
        data = {
            profile: {
                "APP_ORIGIN": "https://wrong.example.gob.cl",
                "CU_DATABASE": str(database) + ".wrong",
            }
            for profile in profiles
        }
        data[name] = dict(
            APP_ORIGIN=origin, CU_DATABASE=str(database), PORT=str(number), LOG_LEVEL=level
        )
        env = {**base, "CU_PROFILE": name, "CU_PROFILES_FILE": str(profile_file)}
        if level == "info":
            # All four explicit process values must win over different file values.
            env.update(data[name])
            data[name] = dict(
                APP_ORIGIN="https://wrong.example.gob.cl",
                CU_DATABASE=str(database) + ".wrong",
                PORT=str(port()),
                LOG_LEVEL="off",
            )
        if index == len(levels):
            # Existing environment-only startup still works with the default profile.
            env.pop("CU_PROFILE")
            env.pop("CU_PROFILES_FILE")
        profile_file.write_text(json.dumps(data))
        log_path = directory / f"{index}-{level}.log"
        with log_path.open("w", encoding="utf-8") as log:
            process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=log)
            try:
                for _ in range(100):
                    assert process.poll() is None, f"{language} startup failed: {log_path}"
                    try:
                        if request(number)[0] == 200:
                            break
                    except OSError:
                        time.sleep(0.05)
                else:
                    raise AssertionError(f"{language} production entry point not ready")
                status, headers, _ = request(number, "/auth/login")
                assert status == 303
                destination = urllib.parse.urlsplit(headers["Location"])
                assert destination.netloc == "accounts.claveunica.gob.cl"
                assert urllib.parse.parse_qs(destination.query)["redirect_uri"] == [
                    origin + "/auth/callback"
                ]
                assert database.exists() and not database.with_suffix(".sqlite.wrong").exists()
                status, _, _ = request(
                    number,
                    "/auth/callback?code=RAW_CODE_SENTINEL&state=RAW_STATE_SENTINEL",
                    "__Host-cu_state=RAW_COOKIE_SENTINEL",
                )
                assert status == 403
                malformed = http.client.HTTPConnection("127.0.0.1", number, timeout=5)
                # Parsers differ on the authority; the path must fail even if it is accepted.
                malformed.putrequest(
                    "GET", "http://[RAW_URL_SENTINEL]/RAW_PATH_SENTINEL", skip_host=True
                )
                malformed.putheader("Host", "localhost")
                malformed.endheaders()
                response = malformed.getresponse()
                assert response.status >= 400
                response.read()
                malformed.close()
                with sqlite3.connect(database) as db:
                    db.executescript(
                        "CREATE TRIGGER fail_insert BEFORE INSERT ON flows BEGIN SELECT RAISE(ABORT, 'SQL_EXCEPTION_SENTINEL'); END;"
                    )
                status, headers, _ = request(number, "/auth/login")
                assert status == 503
                if level != "off":
                    for _ in range(100):
                        if headers["X-Request-ID"] in log_path.read_text():
                            break
                        time.sleep(0.01)
                    else:
                        raise AssertionError("Missing failure log")
            finally:
                process.terminate()
                process.wait(timeout=10)
        output = log_path.read_text()
        for sensitive in (
            SECRET,
            CLIENT_ID,
            "RAW_",
            "SQL_EXCEPTION_SENTINEL",
            "UNTRUSTED_REQUEST_ID_SENTINEL",
        ):
            assert sensitive not in output, log_path
        records = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
        assert {record["level"] for record in records} == set(levels[levels.index(level) : 4]), (
            language,
            level,
            records,
        )
        assert all(record["environment"] == name for record in records)
        assert all(record["request_id"] != "UNTRUSTED_REQUEST_ID_SENTINEL" for record in records)
    valid = {
        "qa": dict(
            APP_ORIGIN="https://qa.example.gob.cl",
            CU_DATABASE=str(directory / "invalid.sqlite"),
            PORT=str(port()),
        )
    }
    for data, overrides, field, reason in (
        (valid, {"CU_PROFILE": "UNKNOWN_PROFILE_SENTINEL"}, "CU_PROFILE", "UnknownProfile"),
        ({"production": {}}, {}, "CU_PROFILES_FILE", "InvalidProfileFile"),
        ("MALFORMED_JSON_SENTINEL", {}, "CU_PROFILES_FILE", "InvalidProfileFile"),
        (
            {"qa": {**valid["qa"], "CU_CLIENT_SECRET": SECRET}},
            {},
            "CU_PROFILES_FILE",
            "InvalidProfileFile",
        ),
        ({"qa": {**valid["qa"], "PORT": 3000}}, {}, "CU_PROFILES_FILE", "InvalidProfileFile"),
        (valid, {"LOG_LEVEL": "UNKNOWN_LEVEL_SENTINEL"}, "LOG_LEVEL", "InvalidLogLevel"),
        (valid, {"APP_ORIGIN": ""}, "APP_ORIGIN", "Required"),
        (valid, {"APP_ORIGIN": "https://[ORIGIN_SENTINEL]"}, "APP_ORIGIN", "InvalidOrigin"),
        (valid, {"CU_DATABASE": ""}, "CU_DATABASE", "Required"),
        (valid, {"PORT": ""}, "PORT", "InvalidPort"),
        (valid, {"PORT": "65536"}, "PORT", "InvalidPort"),
        (valid, {"LOG_LEVEL": ""}, "LOG_LEVEL", "InvalidLogLevel"),
        (
            valid,
            {"CU_PROFILES_FILE": str(directory / "MISSING_FILE_SENTINEL")},
            "CU_PROFILES_FILE",
            "Unreadable",
        ),
        (valid, {"CU_CLIENT_SECRET": ""}, "client_secret", "Required"),
        (valid, {"CU_CLIENT_ID": ""}, "client_id", "Required"),
        (valid, {"APP_ORIGIN": "http://example.gob.cl"}, "redirect_uri", "HttpsRequired"),
        (valid, {"CU_DATABASE": str(directory / "MISSING_DIR_SENTINEL/db.sqlite")}, None, None),
    ):
        profile_file.write_text(data if isinstance(data, str) else json.dumps(data))
        result = subprocess.run(
            command,
            cwd=ROOT,
            env={**base, "CU_PROFILE": "qa", "CU_PROFILES_FILE": str(profile_file), **overrides},
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode != 0, "Invalid configuration silently accepted"
        output = result.stdout + result.stderr
        assert SECRET not in output and "SENTINEL" not in output
        events = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
        code = (
            "StartupFailed"
            if field is None
            else ("InvalidHostConfiguration" if field.isupper() else "InvalidConfiguration")
        )
        assert (
            len(events) == 1
            and events[0]["event"] == "cu.host.failed"
            and events[0]["code"] == code
            and events[0]["field"] == field
            and events[0]["reason"] == reason
        ), (language, events)
    assert not (directory / "invalid.sqlite").exists()
    print(
        f"PASS {language}: production profile selection, environment precedence, five log levels, sanitized startup/SQL failures, fixed provider",
        flush=True,
    )


if __name__ == "__main__":
    run(["cargo", "build", "--locked", "-p", "cu-host-example"])
    packages = sorted((OUT / "prod").glob("claveunica-server*.tgz"))
    run(
        ["npm", "install", "--ignore-scripts", "--no-save", "--package-lock=false", *packages],
        cwd=ROOT / "examples/javascript",
    )
    for language in ("bun", "node", "python", "rust"):
        check_profiles(language)
    packages = sorted((OUT / "test").glob("claveunica-server*.tgz"))
    run(
        ["npm", "install", "--ignore-scripts", "--no-save", "--package-lock=false", *packages],
        cwd=ROOT / "examples/javascript",
    )
    env = os.environ.copy()
    env["RUSTFLAGS"] = env.get("RUSTFLAGS", "") + " --cfg cu_test"
    env["CARGO_TARGET_DIR"] = str(ROOT / "target/instrumented")
    run(["cargo", "build", "--locked", "-p", "cu-host-example"], env=env)
    for language in ("bun", "node", "python", "rust"):
        exercise(language)
