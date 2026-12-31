# claveunica-sdk

[![PyPI](https://img.shields.io/pypi/v/claveunica-sdk.svg)](https://pypi.org/project/claveunica-sdk/)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/digital-gob-cl/cu-sdk/blob/main/LICENSE)

Add ClaveÚnica login to your Python backend. The package runs the same Rust code as [`cu-sdk`](https://crates.io/crates/cu-sdk) and [`claveunica-server`](https://www.npmjs.com/package/claveunica-server). Its async calls use `asyncio`, and it includes type information.

## Installation

```sh
pip install claveunica-sdk
```

You need Python 3.11 or later. Wheels for these platforms need no Rust compiler:

- Linux with glibc 2.28 or later, x64 and ARM64
- Alpine Linux with musl 1.2 or later, x64 and ARM64
- macOS, x64 and ARM64
- Windows, x64

On other platforms, pip builds from source and needs Rust.

## Quickstart

Read `CU_CLIENT_ID` and `CU_CLIENT_SECRET` from your secret store. Use the exact HTTPS addresses you registered with ClaveÚnica.

```python
import os
from claveunica import Client

client = Client(
    client_id=os.environ["CU_CLIENT_ID"],
    client_secret=os.environ["CU_CLIENT_SECRET"],
    redirect_uri="https://example.gob.cl/auth/callback",
    post_logout_uri="https://example.gob.cl/",
    additional_post_logout_uris=[
        "https://example.gob.cl/auth/failed",
        "https://example.gob.cl/auth/denied",
    ],
)
login = client.begin_login()
# Commit login.server_record(), keyed by login.storage_key(), with login.expires_at().
# Only after commit: send login.set_cookie() and redirect to login.authorization_url().
```

Create the client after your server starts its worker processes, then reuse it. Pass the same object around: copying or pickling a `Client`, `Login` or `Callback` raises `TypeError`, also inside `dataclasses.asdict`.

- **Cookie name:** the default is `__Host-cu_state`. Give each integration on the same origin its own `__Host-` name.
- **Expiry:** `expires_at()` returns Unix **seconds**.
- **Server record:** it holds the PKCE verifier. It is not encrypted. Keep it in protected server storage, out of the browser and logs.

### Choose a logout destination

`additional_post_logout_uris` is optional. Together with `post_logout_uri`, list up to eight exact HTTPS addresses on the callback's origin, without user info, query or fragment.

- `client.logout_url()` uses `post_logout_uri`.
- `client.logout_url_to("https://example.gob.cl/auth/denied")` uses another listed address.

Choose the destination in your server code, never from request parameters. An unlisted address raises `INVALID_CONFIGURATION`. The ASGI handlers always use `post_logout_uri`.

## Finish a login

1. Call `client.bind_callback_from_cookies(raw_query, cookie_header)` before you touch storage. Pass the original query without `?`, with any repeated parameters, and the [raw `Cookie` header](#read-cookies) as bytes.
2. Delete the unexpired record at `callback.storage_key()` in one atomic operation, and **commit** the deletion. If the record is missing or the commit is uncertain, stop.
3. In an async handler, call `await client.complete_login(callback, server_record)`. In a [synchronous Flask worker](#finish-a-login-in-flask), call `client.complete_login_sync(callback, server_record)`. Both return an `Identity` with `run`, `nombres`, `apellidos`, and `password_update_required`.
4. Check `identity.password_update_required` before granting access. Only JSON `true` in UserInfo sets the flag. Apply your authorization rules to `identity.run` and create a session.
5. Clear the flow cookie with `client.clear_cookie()`.

The callback handle works once. After a failed code exchange, start a new login.

To log out, commit the session invalidation, then redirect the browser to `client.logout_url()`. The browser must visit that address; a server-side request does not end the ClaveÚnica session.

See the [complete Python host with SQLite](https://github.com/digital-gob-cl/cu-sdk/blob/main/examples/python/host.py) for failure, denial, expiry and CSRF handling.

### Finish a login in Flask

Create one client **after Gunicorn forks each worker**. For example, call `install_callback` in a Flask application factory and start Gunicorn without `--preload`. Reuse the returned client for every login in that worker. `complete_login_sync` blocks the worker until the exchange finishes.

This example uses a portal and a backend on different origins of the same HTTPS site:

1. Navigate the browser to the backend's login route. The backend sets the `__Host-` cookie. Apply the `Sec-Fetch-*` navigation check here.
2. Register the portal page as `redirect_uri`. Set `post_logout_uri` on **the same origin as that page**, even though Flask runs on another host.
3. From the portal page, append `location.search` unchanged to the backend callback URL. Call `fetch` with `credentials: "include"`. The browser sends the cookie to the backend only.
4. In Flask, check the exact portal `Origin` before accessing storage. The callback is a CORS request, so do not apply the login navigation check to it.

Set `CU_PROVIDER_ORIGIN` in [server configuration](#environments). Omit `provider_origin` to use production.

```python
def install_callback(app, store, authorize_and_start_session):
    from flask import after_this_request, request
    from claveunica import Client, ErrorCode, SdkError

    portal = "https://www.dev.claveunica.gob.cl"
    client = Client(
        client_id=app.config["CU_CLIENT_ID"],
        client_secret=app.config["CU_CLIENT_SECRET"],
        redirect_uri=portal + "/auth/callback",
        post_logout_uri=portal + "/",
        provider_origin=app.config["CU_PROVIDER_ORIGIN"],
        flow_lifetime_seconds=1800,
        provider_timeout_seconds=2,
    )

    @app.get("/auth/accounts/callback")
    def callback():
        @after_this_request
        def headers(response):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Access-Control-Allow-Origin"] = portal
            response.headers["Access-Control-Allow-Credentials"] = "true"
            return response

        if request.headers.get("Origin") != portal:
            return "", 403
        try:
            bound = client.bind_callback_from_cookies(
                request.query_string.decode("ascii"),
                request.headers.get("Cookie", "").encode("latin-1"),
            )
        except (UnicodeError, SdkError):
            return "", 403

        @after_this_request
        def clear_flow(response):
            response.headers.add("Set-Cookie", client.clear_cookie())
            return response

        logout = {"logout": client.logout_url()}
        key = bound.storage_key()
        try:
            record = store.take_if_unexpired(key)
        except Exception:
            app.logger.error("Login store failed")
            return logout, 503
        if record is None:
            return logout, 410
        try:
            identity = client.complete_login_sync(bound, record)
        except SdkError.Refused as error:
            status = {
                ErrorCode.ACCESS_DENIED: 401,
                ErrorCode.CODE_REJECTED: 401,
                ErrorCode.EXPIRED_OR_USED_FLOW: 410,
                ErrorCode.PROVIDER_REJECTED: 502,
                ErrorCode.INVALID_RESPONSE: 502,
                ErrorCode.INVALID_IDENTITY: 502,
                ErrorCode.PROVIDER_UNAVAILABLE: 503,
            }.get(error.code, 500)
            return logout, status
        return authorize_and_start_session(identity)

    return client
```

Implement `store.take_if_unexpired` as one atomic operation. Commit the deletion before returning the record. Return `None` for a missing or expired record. If you cannot confirm the commit, raise an exception.

If Flask returns `logout`, navigate the browser to that URL before offering a new login. Never retry the callback.

In `authorize_and_start_session`, restrict access to `/actualizar` if `identity.password_update_required` is true. To build the portal's `name` and `RolUnico` fields, split the validated RUN at the hyphen. Keep the check digit as a string because it can be `K`.

```python
def portal_user(identity):
    number, dv = identity.run.split("-")
    return {
        "name": {"nombres": identity.nombres, "apellidos": identity.apellidos},
        "RolUnico": {"numero": int(number), "DV": dv, "tipo": "RUN"},
    }
```

### Read cookies

Read your session cookie with `read_cookie(cookie_header, "__Host-session")`. Take the raw header, not your framework's parsed cookies:

- **Starlette, FastAPI and other ASGI applications:** `b"; ".join(v for k, v in scope["headers"] if k == b"cookie")`
- **Django and Flask:** `request.headers.get("Cookie", "").encode("latin-1")`

## Handle errors

```python
from claveunica import ErrorCode, SdkError

try:
    client.bind_callback_from_cookies("", b"")
except SdkError.Refused as error:
    if error.code == ErrorCode.INVALID_STATE:
        pass  # Reject this callback without consuming a flow or forcing logout.
```

Compare `error.code` with `ErrorCode` members. For logs, use `error.code_name`, the same string in every language. Configuration errors name the field and the reason, such as `client_secret` and `Required`. Other errors set both to `None`.

- `ErrorCode.PROVIDER_REJECTED` means ClaveÚnica refused the request with a 4xx status, such as UserInfo 401.
- `ErrorCode.PROVIDER_UNAVAILABLE` covers 5xx responses, network failures and timeouts.

Branch on codes, not messages. Exceptions never include the provider's response. Log codes, not exceptions or `Identity` values. Read the [errors and diagnostics guide](https://github.com/digital-gob-cl/cu-sdk/blob/main/docs/API.md) for each fix.

## Type checking

The wheel includes `py.typed` and annotations for clients, methods, records and enums. Type checkers see only part of the exception types, because UniFFI creates them at runtime.

## Environments

`Client` connects to production by default. Pass only the keyword arguments you need:

| Argument | Default | Example |
| --- | --- | --- |
| `provider_origin` | `https://accounts.claveunica.gob.cl` | `"https://accounts.example.gob.cl"` |
| `flow_lifetime_seconds` | `600` | `1800` allows 30 minutes for login, including a second factor. |
| `provider_timeout_seconds` | `10` | `2` limits each token and UserInfo request to two seconds. |

The provider receives your client secret. Read its HTTPS origin from trusted server configuration, never from a request. Omit the path and trailing slash. The SDK keeps the same endpoint paths and TLS checks.

Use whole seconds: 600 to 1,800 for the flow and 1 to 10 per request. Upgrade every worker before enabling longer flows. The lifetime applies only to new logins. Store each record until its original `login.expires_at()`. The one-hour cookie lets you recognize late callbacks. It does not extend the flow or the authorization code.

The SDK reads no environment variables and installs no logger. See the [environment profiles and safe logs](https://github.com/digital-gob-cl/cu-sdk/blob/main/examples/README.md) in the examples.

Use this package only on your server. It holds your client secret.
