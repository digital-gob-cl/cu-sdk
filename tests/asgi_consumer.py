"""Installed public ASGI API with an independent SQLite/context/session consumer."""

import asyncio
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
import tempfile
from urllib.parse import parse_qs, urlencode, urlsplit

from claveunica import Client
from claveunica_asgi import Handlers, LoginResult, LogoutResult, StoredFlow
from provider import CLIENT_ID, SECRET, SITES, Provider, digest


async def exercise(database, provider):
    events = []
    entered, release = asyncio.Event(), asyncio.Event()
    blocked = None
    logout_result = LogoutResult("rejected")

    @contextmanager
    def connect():
        with closing(sqlite3.connect(database)) as db, db:
            yield db

    with connect() as db:
        db.executescript(
            "CREATE TABLE pending(key TEXT PRIMARY KEY, record TEXT, deadline INTEGER, context TEXT); CREATE TABLE sessions(actor TEXT, context TEXT);"
        )

    class Store:
        async def insert(self, flow, request):
            with connect() as db:
                db.execute(
                    "INSERT INTO pending VALUES (?, ?, ?, ?)",
                    (flow.key, flow.record, flow.expires_at, request.header("x-workspace")),
                )
                if blocked == "insert":
                    entered.set()
                    await release.wait()
            return True

        async def take(self, key, now):
            with connect() as db:
                # Lock before reading: Rocky 8's SQLite has no DELETE RETURNING.
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT record, context FROM pending WHERE key = ? AND deadline > ?",
                    (key, now),
                ).fetchone()
                db.execute("DELETE FROM pending WHERE key = ? AND deadline > ?", (key, now))
                if blocked == "take":
                    entered.set()
                    await release.wait()
            return StoredFlow(*row) if row else None

    async def authenticated(identity, request, context):
        with connect() as db:
            db.execute("INSERT INTO sessions VALUES (?, ?)", (identity.run, context))
        return LoginResult(
            "session", ("__Host-app=synthetic; Path=/; Secure; HttpOnly", "other=synthetic; Secure")
        )

    async def logout(request):
        return logout_result

    def log(event):
        events.append(dict(event))
        raise RuntimeError("LOGGER_SECRET_SENTINEL")

    config = dict(
        client_id=CLIENT_ID,
        client_secret=SECRET,
        redirect_uri="https://consumer.example.gob.cl/return",
        post_logout_uri="https://consumer.example.gob.cl/",
        cookie_name="__Host-custom",
    )
    client = (
        Client.for_testing(
            CLIENT_ID,
            SECRET,
            config["redirect_uri"],
            config["post_logout_uri"],
            provider.origin,
            None,
        )
        if provider
        else Client(**config)
    )
    auth = Handlers(
        client=client,
        store=Store(),
        on_authenticated=authenticated,
        on_logout=logout,
        max_concurrent_callbacks=1,
        on_event=log,
    )

    async def call(handler, method="GET", query=b"", headers=()):
        messages = []

        async def receive():
            return {"type": "http.request", "body": b""}

        async def send(message):
            messages.append(message)

        await handler(
            {
                "type": "http",
                "method": method,
                "path": "/return",
                "query_string": query,
                "headers": list(headers),
            },
            receive,
            send,
        )
        assert len(messages) == 2 and messages[1]["body"] == b""
        return messages[0]

    for handler, wrong, allowed in (
        (auth.login, "POST", b"GET"),
        (auth.callback, "POST", b"GET"),
        (auth.logout, "GET", b"POST"),
    ):
        result = await call(handler, wrong)
        assert result["status"] == 405 and dict(result["headers"])[b"allow"] == allowed
    for site, mode, destination, status in SITES:
        result = await call(
            auth.login,
            headers=[
                (b"sec-fetch-site", site.encode()),
                (b"sec-fetch-mode", mode.encode()),
                (b"sec-fetch-dest", destination.encode()),
            ],
        )
        assert result["status"] == status, (site, mode, destination)
        assert (b"set-cookie" in dict(result["headers"])) == (status == 303)
    with connect() as db:
        db.execute("DELETE FROM pending")
    # A str is iterable: without validation it would become one Set-Cookie per character.
    logout_result = LogoutResult("logged-out", "__Host-app=")
    malformed = await call(auth.logout, "POST")
    assert malformed["status"] == 503 and b"set-cookie" not in dict(malformed["headers"])
    assert b"location" not in dict(malformed["headers"])
    for control in ("\r", "\0", "\x01", "\x7f"):
        logout_result = LogoutResult("logged-out", (f"__Host-app={control}",))
        malformed = await call(auth.logout, "POST")
        assert malformed["status"] == 503 and events[-1]["code"] == "HostUnavailable"
    logout_result = LogoutResult("logged-out", (" __Host-app=a b; Path=/\t",))
    trimmed = await call(auth.logout, "POST")
    assert (b"set-cookie", b"__Host-app=a b; Path=/") in trimmed["headers"]
    awaited = []

    async def log_later(event):
        await asyncio.sleep(0)
        awaited.append(event["code"])
        raise RuntimeError("LOGGER_SECRET_SENTINEL")

    auth.on_event = log_later
    await call(auth.login, "POST")
    await asyncio.sleep(0.05)
    assert awaited == ["RequestRejected"]
    auth.on_event = log
    logout_result = LogoutResult("rejected")
    blocked = "insert"
    task = asyncio.create_task(call(auth.login, headers=[(b"x-workspace", b"PRIVATE_CONTEXT_A")]))
    await asyncio.wait_for(entered.wait(), 5)
    assert not task.done()
    with connect() as db:
        assert db.execute("SELECT count(*) FROM pending").fetchone()[0] == 0
    release.set()
    login = await task
    assert login["status"] == 303
    with connect() as db:
        assert db.execute("SELECT count(*) FROM pending").fetchone()[0] == 1
    location = dict(login["headers"])[b"location"].decode()
    state_cookie = dict(login["headers"])[b"set-cookie"].split(b";", 1)[0]
    state = parse_qs(urlsplit(location).query)["state"][0]
    query = urlencode({"state": state, "code": "synthetic"}).encode()
    for raw, cookies in (
        (query + b"&state=" + state.encode(), [(b"cookie", state_cookie)]),
        (query, [(b"cookie", state_cookie), (b"cookie", state_cookie)]),
        (query, [(b"cookie", b"a=1; \xa0" + state_cookie)]),
        (query, [(b"cookie", b"a=1; \x85" + state_cookie)]),
        (query, [(b"cookie", state_cookie.split(b"=", 1)[0] + b"=" + state.encode())]),
        (query, []),
    ):
        refused = await call(auth.callback, query=raw, headers=cookies)
        assert refused["status"] == 403 and b"set-cookie" not in dict(refused["headers"])
    with connect() as db:
        assert db.execute("SELECT count(*) FROM pending").fetchone()[0] == 1
    if provider:
        code = provider.register(location, "ok")
        query = urlencode({"state": state, "code": code}).encode()

        def consumed(params):
            with connect() as db:
                assert (
                    db.execute(
                        "SELECT count(*) FROM pending WHERE key = ?", (digest(params["state"]),)
                    ).fetchone()[0]
                    == 0
                )

        provider.on_token = consumed
        entered.clear()
        release.clear()
        blocked = "take"
        task = asyncio.create_task(
            call(auth.callback, query=query, headers=[(b"cookie", state_cookie)])
        )
        await asyncio.wait_for(entered.wait(), 5)
        busy = await call(auth.callback, query=query, headers=[(b"cookie", state_cookie)])
        assert busy["status"] == 503 and b"set-cookie" not in dict(busy["headers"])
        assert provider.flows[code]["token"] == 0
        # Cancellation rolls back this host transaction and releases adapter capacity.
        task.cancel()
        try:
            await task
            raise AssertionError("cancellation ignored")
        except asyncio.CancelledError:
            pass
        assert events[-1]["code"] == "HostUnavailable"
        with connect() as db:
            assert db.execute("SELECT count(*) FROM pending").fetchone()[0] == 1
        blocked = None
        result = await call(
            auth.callback,
            query=query,
            headers=[
                (b"cookie", b"acento=\xc3\xa9"),
                (b"cookie", state_cookie),
                (b"x-workspace", b"FORGED_CONTEXT"),
            ],
        )
        assert result["status"] == 303 and dict(result["headers"])[b"location"] == b"/"
        assert len([v for k, v in result["headers"] if k == b"set-cookie"]) == 3
        with connect() as db:
            assert db.execute("SELECT * FROM sessions").fetchall() == [
                ("12345678-5", "PRIVATE_CONTEXT_A")
            ]
        assert provider.flows[code]["token"] == provider.flows[code]["userinfo"] == 1
        assert not provider.violations
    output = json.dumps(events)
    for value in (
        SECRET,
        state,
        state_cookie.split(b"=", 1)[1].decode(),
        "PRIVATE_CONTEXT_A",
        "LOGGER_SECRET_SENTINEL",
        "12345678-5",
    ):
        assert value not in output
    assert len({e["request_id"] for e in events}) == len(events)
    print(
        "PASS installed ASGI: methods, raw binding, delayed commit, safe logger failure"
        + (
            ", context, capacity/cancellation, separate cookies, committed exchange"
            if provider
            else " (production)"
        ),
        flush=True,
    )


def main():
    provider = Provider().start() if hasattr(Client, "for_testing") else None
    try:
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            asyncio.run(exercise(Path(directory) / "app.sqlite", provider))
    finally:
        if provider:
            provider.close()


if __name__ == "__main__":
    main()
