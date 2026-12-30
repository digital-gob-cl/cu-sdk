"""Installed Fetch adapter consumers with real SQLite and independent processes.

Runs in every SDK target via verify.py; only the external provider is synthetic.
Also runnable after verify.py: python tests/fetch.py.
"""

import concurrent.futures
import json
import shutil
import sqlite3
import urllib.parse

from provider import SECRET, SITES, Provider, digest
from verify import Consumer, OUT, ROOT

ORIGIN = "https://consumer.example.gob.cl"


def exercise(kind, language):
    directory = OUT / kind / "consumer" / language
    database = directory / "adapter.sqlite"
    for path in directory.glob("adapter.sqlite*"):
        path.unlink()
    provider = Provider().start() if kind == "test" else None
    consumers = []
    expected = {}
    sensitive = {SECRET, "synthetic-client", "SYNTHETIC_TOKEN_", "12345678-5", "PRIVATE_"}

    def event(response, name, code=None):
        headers = response["headers"]
        assert headers["cache-control"] == "no-store"
        assert headers["referrer-policy"] == "no-referrer"
        request_id = headers["x-request-id"]
        assert request_id != "PRIVATE_INBOUND_ID" and request_id not in expected
        expected[request_id] = (name, code, response["status"])

    def request(worker=0, handler="login", path="/identity/start", **kwargs):
        return consumers[worker].call("request", handler=handler, path=path, **kwargs)

    def flow(tag="accepted", mode="ok"):
        response = request(headers={"x-workspace": tag})
        assert response["status"] == 303 and len(response["cookies"]) == 1
        event(response, "cu.login.started")
        cookie = response["cookies"][0].split(";", 1)[0]
        location = urllib.parse.urlsplit(response["headers"]["location"])
        state = urllib.parse.parse_qs(location.query)["state"][0]
        assert cookie.startswith("__Host-consumer_flow=")
        row = db.execute(
            "SELECT record, context FROM pending WHERE key = ?", (digest(state),)
        ).fetchone()
        assert row and row[1] == tag, "redirect before committed insert/context"
        sensitive.update((state, cookie.split("=", 1)[1], json.loads(row[0])["verifier"]))
        code = provider.register(response["headers"]["location"], mode) if provider else "unused"
        sensitive.add(code)
        return (
            dict(
                handler="callback",
                path="/identity/return?" + urllib.parse.urlencode({"state": state, "code": code}),
                headers={"cookie": cookie},
            ),
            code,
            state,
        )

    def failure(table, operation):
        db.executescript(f"""
          CREATE TABLE IF NOT EXISTS parent(id INTEGER PRIMARY KEY);
          CREATE TABLE IF NOT EXISTS child(id INTEGER REFERENCES parent(id) DEFERRABLE INITIALLY DEFERRED);
          CREATE TRIGGER fail_commit AFTER {operation} ON {table}
          BEGIN INSERT INTO child VALUES (991); END;
        """)

    def clear_failure():
        db.execute("DROP TRIGGER fail_commit")
        db.commit()

    try:
        for number in range(2):
            script = f"fetch_consumer_{number}.mjs"
            shutil.copy2(ROOT / "tests/fetch_consumer.mjs", directory / script)
            consumer = Consumer(kind, language, script, {"NODE_NO_WARNINGS": "1"})
            consumers.append(consumer)
            assert consumer.call(
                "new",
                database=str(database),
                secret=SECRET,
                provider=provider.origin if provider else None,
            ) == {"ready": True}
        db = sqlite3.connect(database)
        if provider:

            def consumed(params):
                with sqlite3.connect(database) as connection:
                    assert (
                        connection.execute(
                            "SELECT count(*) FROM pending WHERE key = ?", (digest(params["state"]),)
                        ).fetchone()[0]
                        == 0
                    ), "exchange before committed take"

            provider.on_token = consumed

        for handler, method in (("login", "POST"), ("callback", "POST"), ("logout", "GET")):
            response = request(handler=handler, method=method)
            assert response["status"] == 405 and not response["cookies"]
            assert response["headers"]["allow"] == ("POST" if handler == "logout" else "GET")
            event(
                response,
                "cu.logout.failed" if handler == "logout" else "cu.login.failed",
                "RequestRejected",
            )
        for site, mode, destination, status in SITES:
            response = request(
                headers={
                    "sec-fetch-site": site,
                    "sec-fetch-mode": mode,
                    "sec-fetch-dest": destination,
                }
            )
            assert response["status"] == status, (site, mode, destination)
            assert len(response["cookies"]) == (status == 303)
            event(
                response,
                "cu.login.started" if status == 303 else "cu.login.failed",
                None if status == 303 else "RequestRejected",
            )
        for mode in ("throw", "reject", "pending", "ok"):
            consumers[0].call("log", mode=mode)
            flow("PRIVATE_CONTEXT")
        response = request(path="/identity/start?full")
        assert response["status"] == 503 and not response["cookies"]
        event(response, "cu.login.failed", "Busy")
        failure("pending", "INSERT")
        response = request()
        assert (
            response["status"] == 503
            and not response["cookies"]
            and "location" not in response["headers"]
        )
        event(response, "cu.login.failed", "HostUnavailable")
        clear_failure()

        pending, code, state = flow("PRIVATE_CONTEXT", "slow")
        for headers, extra in (
            ({}, ""),
            ({"cookie": "__Host-consumer_flow=" + state}, ""),
            ({"cookie": pending["headers"]["cookie"] + "; " + pending["headers"]["cookie"]}, ""),
            ({"cookie": "a=1; \u00a0" + pending["headers"]["cookie"]}, ""),
            (pending["headers"], "&state=" + state),
            (pending["headers"], "&code=duplicate"),
        ):
            response = request(handler="callback", path=pending["path"] + extra, headers=headers)
            assert (
                response["status"] == 403
                and not response["cookies"]
                and "location" not in response["headers"]
            )
            event(response, "cu.login.failed", "InvalidCallback" if extra else "InvalidState")
        assert (
            db.execute("SELECT count(*) FROM pending WHERE key = ?", (digest(state),)).fetchone()[0]
            == 1
        )
        if provider:
            assert provider.flows[code]["token"] == 0
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda worker: request(worker=worker, **pending), range(2)))
            (success,) = [r for r in results if r["headers"].get("location") == "/"]
            (rejected,) = [r for r in results if r is not success]
            event(success, "cu.login.succeeded")
            event(rejected, "cu.login.failed", "ExpiredOrUsedFlow")
            assert (
                len(success["cookies"]) == 2
                and provider.flows[code]["token"] == provider.flows[code]["userinfo"] == 1
            )
            session = next(
                c.split(";", 1)[0]
                for c in success["cookies"]
                if c.startswith("__Host-app_session=")
            )
            key = digest(session.split("=", 1)[1])
            csrf, run, tag = db.execute(
                "SELECT csrf, run, tag FROM sessions WHERE key = ?", (key,)
            ).fetchone()
            assert run == "12345678-5" and tag == "PRIVATE_CONTEXT"
            assert db.execute("SELECT count(*) FROM audit WHERE tag = ?", (tag,)).fetchone()[0] == 1
            sensitive.update((session.split("=", 1)[1], csrf))
            rotation, _, _ = flow("PRIVATE_ROTATED")
            rotation["headers"]["cookie"] += "; acento=é; " + session
            consumers[0].call("log", mode="throw")
            response = request(**rotation)
            assert response["status"] == 303 and response["headers"]["location"] == "/"
            event(response, "cu.login.succeeded")
            assert (
                db.execute("SELECT count(*) FROM sessions WHERE key = ?", (key,)).fetchone()[0] == 0
            )
            session = next(
                c.split(";", 1)[0]
                for c in response["cookies"]
                if c.startswith("__Host-app_session=")
            )
            key = digest(session.split("=", 1)[1])
            csrf, tag = db.execute(
                "SELECT csrf, tag FROM sessions WHERE key = ?", (key,)
            ).fetchone()
            assert (
                tag == "PRIVATE_ROTATED"
                and db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 1
            )
            sensitive.update((session.split("=", 1)[1], csrf))
            consumers[0].call("log", mode="ok")
            for sent_origin, body, status in (
                ("https://other.invalid", f"csrf={csrf}", 403),
                (ORIGIN, "csrf=wrong", 403),
                (ORIGIN, f"csrf={csrf}&csrf={csrf}", 403),
                (ORIGIN, "x" * 1025, 413),
            ):
                response = request(
                    handler="logout",
                    method="POST",
                    headers={"cookie": session, "origin": sent_origin},
                    body=body,
                )
                assert response["status"] == status and not response["cookies"]
                assert response["body"] == ("Payload too large" if status == 413 else "Forbidden")
                event(response, "cu.logout.failed", "RequestRejected")
            for malformed in (
                "rejected-without-status",
                "unknown-kind",
                "malformed-cookies",
                "cookie-hole",
            ):
                response = request(
                    handler="logout",
                    method="POST",
                    headers={"cookie": session, "origin": ORIGIN, "x-malformed-result": malformed},
                    body=f"csrf={csrf}",
                )
                assert (
                    response["status"] == 503
                    and not response["cookies"]
                    and "location" not in response["headers"]
                ), malformed
                event(response, "cu.logout.failed", "HostUnavailable")
            assert (
                db.execute("SELECT count(*) FROM sessions WHERE key = ?", (key,)).fetchone()[0] == 1
            )
            failure("sessions", "DELETE")
            logout = dict(
                handler="logout",
                method="POST",
                headers={"cookie": session, "origin": ORIGIN},
                body=f"csrf={csrf}",
            )
            response = request(**logout)
            assert (
                response["status"] == 503
                and "location" not in response["headers"]
                and not response["cookies"]
            )
            assert (
                db.execute("SELECT count(*) FROM sessions WHERE key = ?", (key,)).fetchone()[0] == 1
            )
            event(response, "cu.logout.failed", "HostUnavailable")
            clear_failure()
            consumers[0].call("log", mode="reject")
            response = request(**logout)
            assert response["status"] == 303 and len(response["cookies"]) == 2
            assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
            event(response, "cu.logout.succeeded")
            consumers[0].call("log", mode="ok")

            for tag, mode, error in (
                ("denied", "ok", "AuthorizationDenied"),
                ("identity-only", "ok", None),
                ("accepted", "denial", "AccessDenied"),
                ("accepted", "invalid-grant", "CodeRejected"),
                ("accepted", "expired", "ExpiredOrUsedFlow"),
                ("accepted", "take-failure", "HostUnavailable"),
                ("accepted", "session-failure", "HostUnavailable"),
            ):
                pending, code, state = flow(tag, mode)
                if mode == "denial":
                    pending["path"] += "&error=access_denied"
                if mode == "expired":
                    db.execute("UPDATE pending SET expires_at = 0 WHERE key = ?", (digest(state),))
                    db.commit()
                if mode == "take-failure":
                    failure("pending", "DELETE")
                if mode == "session-failure":
                    failure("sessions", "INSERT")
                audit_before = db.execute("SELECT count(*) FROM audit").fetchone()[0]
                response = request(**pending)
                event(response, "cu.login.failed" if error else "cu.login.succeeded", error)
                if mode.endswith("failure"):
                    assert (
                        response["status"] == 503
                        and not response["cookies"]
                        and "location" not in response["headers"]
                    )
                    clear_failure()
                    assert db.execute(
                        "SELECT count(*) FROM pending WHERE key = ?", (digest(state),)
                    ).fetchone()[0] == (1 if mode == "take-failure" else 0)
                else:
                    assert response["status"] == 303 and response["headers"]["location"].startswith(
                        provider.origin + "/api/v1/accounts/app/logout"
                    )
                assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
                assert db.execute("SELECT count(*) FROM audit").fetchone()[0] == audit_before + (
                    1 if tag == "identity-only" else 0
                )
                assert provider.flows[code]["token"] == (
                    0 if mode in ("denial", "expired", "take-failure") else 1
                )
            for tag in ("missing-record", "malformed-kind", "malformed-cookies", "cookie-hole"):
                pending, code, _ = flow(tag)
                response = request(**pending)
                assert (
                    response["status"] == 503
                    and not response["cookies"]
                    and "location" not in response["headers"]
                ), tag
                event(response, "cu.login.failed", "HostUnavailable")
                assert provider.flows[code]["token"] == (0 if tag == "missing-record" else 1)
            first, _, _ = flow("first", "slow")
            second, second_code, second_state = flow("second")
            results = consumers[0].call("race", requests=[first, second])["responses"]
            assert [r["status"] for r in results] == [303, 503]
            event(results[0], "cu.login.succeeded")
            event(results[1], "cu.login.failed", "Busy")
            assert not results[1]["cookies"] and provider.flows[second_code]["token"] == 0
            assert (
                db.execute(
                    "SELECT count(*) FROM pending WHERE key = ?", (digest(second_state),)
                ).fetchone()[0]
                == 1
            )
            response = request(**second)
            assert response["status"] == 303 and response["headers"]["location"] == "/"
            event(response, "cu.login.succeeded")
            assert not provider.violations and provider.leaks == 0

        records = {}
        for consumer in consumers:
            for item in consumer.call("events")["events"]:
                assert set(item) == {
                    "timestamp_ms",
                    "level",
                    "event",
                    "request_id",
                    "status",
                    "code",
                    "duration_ms",
                }
                serialized = json.dumps(item, ensure_ascii=False)
                assert all(value not in serialized for value in sensitive)
                assert item["request_id"] not in records and item["duration_ms"] >= 0
                records[item["request_id"]] = (item["event"], item["code"], item["status"])
        assert records == expected
        print(
            f"PASS Fetch {kind}/{language}: installed handlers, async SQLite commits, safe events"
            + (
                ", independent-worker race, host policy, CSRF, logout, capacity"
                if provider
                else ", production startup without provider calls"
            ),
            flush=True,
        )
    finally:
        if "db" in locals():
            db.close()
        for consumer in consumers:
            consumer.close()
        if provider:
            provider.close()


if __name__ == "__main__":
    for kind in ("prod", "test"):
        for language in ("bun", "node"):
            exercise(kind, language)
