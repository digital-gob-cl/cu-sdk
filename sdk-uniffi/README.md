# claveunica-sdk · Python

Server-side ClaveÚnica authentication using the same Rust implementation as `cu-sdk` and `claveunica-server`. Python 3.11+; async completion uses `asyncio`. Construct clients after forking, then reuse them.

Packages are not yet published. Install the matching candidate wheel with `python -m pip install /path/to/claveunica_sdk-0.1.0-<platform>.whl`. Supported wheel targets: Linux glibc 2.28+ and Alpine/musl 1.2+ (x64/ARM64), macOS (x64/ARM64), Windows x64. Wheels need no Rust compiler. A source install does.

## Quickstart

Supply `CU_CLIENT_ID` and `CU_CLIENT_SECRET` from your backend's secret store. Replace both example URLs with your exact registered HTTPS destinations. This snippet checks configuration and creates a pending flow; it does not log in a person or contact the provider.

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

`cookie_name` defaults to `__Host-cu_state`. Give integrations on the same origin distinct `__Host-` cookie names. Expiry values are Unix **seconds**. Pending records contain a verifier: never send them to a browser, log them, or treat encoding as encryption.

`additional_post_logout_uris` is optional (`None` or omission keeps the existing single destination). The default plus additions must contain at most eight exact, same-origin HTTPS URLs without userinfo/query/fragment. `client.logout_url()` keeps the default; `client.logout_url_to("https://example.gob.cl/auth/denied")` selects an allowlisted URL or raises a safe configuration error. Choose the outcome server-side, never from request parameters; optional ASGI handlers still use the default destination.

## Finish a login in your host

1. `callback = client.bind_callback(raw_query, state_cookie)` validates the browser binding before storage access. Pass the original query without `?`, preserving duplicate parameters.
2. Atomically take the unexpired record at `callback.storage_key()` from your durable store and **commit** its deletion. Fail closed if missing or commit is uncertain.
3. `identity = await client.complete_login(callback, server_record)` returns `run`, `nombres`, `apellidos`. No provider tokens are returned. A callback handle is single-use; never retry a code exchange.
4. Authorize that RUN using your application's rules, create/rotate your own session, and clear the flow cookie using `client.clear_cookie()`.

The [working SQLite host](https://github.com/digital-gob-cl/cu-sdk/blob/main/examples/python/host.py) shows the required failure, denial, expiry and CSRF paths. This staged API is not a session manager. For logout, commit local invalidation first, then navigate the browser to `client.logout_url()`; server-side fetch cannot clear the provider's browser session.

## Errors and typing

```python
from claveunica import ErrorCode, SdkError

try:
    client.bind_callback("", "")
except SdkError.Refused as error:
    if error.code == ErrorCode.INVALID_STATE:
        pass  # Reject this callback without consuming a flow or forcing logout.
```

Use `error.code` for enum comparisons and `error.code_name` for the stable cross-language string. Configuration errors include fixed `field`/`reason` labels, e.g. `client_secret` / `Required`; other errors have `None`. Never branch on messages, dump arbitrary exceptions, or log `Identity`. [Error handling and configuration diagnostics](https://github.com/digital-gob-cl/cu-sdk/blob/main/docs/API.md) list the categories and remedies.

`ErrorCode.PROVIDER_REJECTED` / `code_name == "ProviderRejected"` identifies an otherwise-unclassified token 4xx or a UserInfo 4xx such as 401, distinct from `PROVIDER_UNAVAILABLE`. Neither exception contains the provider's response body or status text.

The wheel includes `py.typed` and re-exports Rust-generated annotations for clients, methods, records and enums. UniFFI 0.30 creates exception variants dynamically: their inheritance and payload attributes are not fully understood by static type checkers. Runtime enum/error behavior is integration-tested; do not interpret this marker as complete exception typing. No handwritten runtime wrapper is used.

Environment profiles and structured logs belong to the [host examples](https://github.com/digital-gob-cl/cu-sdk/blob/main/examples/README.md), not the SDK. All environments use the same official endpoints and TLS policy. Never use this confidential-client SDK in a browser.
