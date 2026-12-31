"""Installed-wheel consumer. No source-tree imports or replacement OAuth logic."""

import asyncio
import copy
import gc
import json
import pickle
import sys

from claveunica import Client, ErrorCode, Identity, SdkError, read_cookie, validate_run

clients = {}
callbacks = {}
serial = 0


def identity(person):
    assert str(person) == repr(person) == "Identity([redacted])"
    return {
        "run": person.run,
        "nombres": person.nombres,
        "apellidos": person.apellidos,
        "password_update_required": person.password_update_required,
    }


def failure(error):
    assert isinstance(error.code, ErrorCode)
    assert error.code.name.replace("_", "").lower() == error.code_name.lower()
    return {
        "error": error.code_name,
        "message": str(error),
        "field": error.field,
        "reason": error.reason,
    }


async def execute(data):
    global serial
    client = clients.get(data.get("client"))
    op = data["op"]
    if op == "new":
        args = [data["clientId"], data["secret"], data["redirect"], data["logout"]]
        options = dict(
            additional_post_logout_uris=data.get("additionalLogoutUris"),
            provider_origin=data.get("providerOrigin"),
            flow_lifetime_seconds=data.get("flowLifetimeSeconds"),
            provider_timeout_seconds=data.get("providerTimeoutSeconds"),
        )
        value = (
            Client.for_testing(*args, data["origin"], data.get("time"), **options)
            if data.get("origin")
            else Client(*args, cookie_name=data.get("cookieName"), **options)
        )
        serial += 1
        clients[serial] = value
        return {"client": serial, "testApi": hasattr(Client, "for_testing")}
    if op == "cookie":
        return {"value": read_cookie(data["header"].encode("latin-1"), "__Host-cu_state")}
    if op == "run":
        return {"run": validate_run(data["value"])}
    if op == "begin":
        login = client.begin_login()
        return {
            "url": login.authorization_url(),
            "cookie": login.set_cookie(),
            "key": login.storage_key(),
            "expiry": login.expires_at(),
            "record": login.server_record(),
            "implicit": repr(login),
        }
    if op == "bind":
        callback = client.bind_callback_from_cookies(
            data["query"], data["cookie"].encode("latin-1")
        )
        serial += 1
        callbacks[serial] = callback
        return {"callback": serial, "key": callback.storage_key(), "implicit": repr(callback)}
    if op == "complete":
        return identity(await client.complete_login(callbacks[data["callback"]], data["record"]))
    if op == "race":
        results = await asyncio.gather(
            *(client.complete_login(callbacks[data["callback"]], data["record"]) for _ in range(2)),
            return_exceptions=True,
        )
        return {
            "results": [
                failure(value) if isinstance(value, SdkError) else identity(value)
                for value in results
            ]
        }
    if op == "responsive":
        ticks = 0

        async def ticker():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.005)
                ticks += 1

        timer = asyncio.create_task(ticker())
        try:
            pending = asyncio.create_task(
                client.complete_login(callbacks.pop(data["callback"]), data["record"])
            )
            del clients[data["client"]]
            gc.collect()
            return {**identity(await pending), "ticks": ticks}
        finally:
            timer.cancel()
    if op == "logout":
        return {"url": client.logout_url(), "cookie": client.clear_cookie()}
    if op == "logoutTo":
        return {"url": client.logout_url_to(data["destination"])}
    raise ValueError("Unknown test operation")


def reject_boolean_durations():
    args = ("id", "secret", "https://example.gob.cl/callback", "https://example.gob.cl/")
    constructors = [(Client, args)]
    if hasattr(Client, "for_testing"):
        constructors.append((Client.for_testing, (*args, "http://127.0.0.1:8080", None)))
    for create, required in constructors:
        for field in ("provider_timeout_seconds", "flow_lifetime_seconds"):
            for value in (True, False):
                try:
                    create(*required, **{field: value})
                except TypeError as error:
                    assert field in str(error)
                else:
                    raise AssertionError(f"{field} accepted a boolean")


def refuse_copies():
    client = Client(
        client_id="id",
        client_secret="secret",
        redirect_uri="https://example.gob.cl/auth/callback",
        post_logout_uri="https://example.gob.cl/",
    )
    login = client.begin_login()
    callback = client.bind_callback_from_cookies(
        login.authorization_url().split("?", 1)[1] + "&error=denied",
        login.set_cookie().split(";", 1)[0].encode(),
    )
    for value in (client, login, callback):
        for duplicate in (copy.copy, copy.deepcopy, pickle.dumps):
            try:
                duplicate(value)
            except TypeError as error:
                assert type(value).__name__ in str(error)
            else:
                raise AssertionError(f"{duplicate.__name__} accepted a {type(value).__name__}")


async def main():
    for line in sys.stdin:
        try:
            value = await execute(json.loads(line))
        except SdkError as error:
            value = failure(error)
        print(json.dumps(value), flush=True)


assert (
    Identity(run="12345678-5", nombres=["Ana"], apellidos=["Soto"]).password_update_required
    is False
)
reject_boolean_durations()
refuse_copies()
asyncio.run(main())
