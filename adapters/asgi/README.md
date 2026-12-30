# claveunica-asgi

[![PyPI](https://img.shields.io/pypi/v/claveunica-asgi.svg)](https://pypi.org/project/claveunica-asgi/)

Add ClaveÚnica login, callback and logout routes to your ASGI application with [`claveunica-sdk`](https://pypi.org/project/claveunica-sdk/). Your application keeps its storage, sessions and authorization rules.

```sh
pip install claveunica-asgi
```

## Usage

1. Create the handlers on the serving event loop, after your server starts its worker processes:

   `Handlers(client=client, store=store, on_authenticated=authenticated, on_logout=logout, max_concurrent_callbacks=32)`

2. Serve `auth.login`, `auth.callback` and `auth.logout` as ASGI applications at your exact login, registered callback and logout paths. In Starlette and FastAPI, [use `Route`, not `Mount`](#starlette-and-fastapi).
3. Pass the original scope, so the raw `query_string` and repeated headers reach the handlers.

The handlers accept GET for login and callback, and POST for logout.

See the [complete ASGI and SQLite host](https://github.com/digital-gob-cl/cu-sdk/blob/main/examples/python/host.py) for every hook.

### Starlette and FastAPI

`Mount` answers `/auth/callback` with a redirect to `/auth/callback/`, which repeats the authorization code in another address. Use `Route` with an object, because Starlette treats a plain function or method as a request handler instead of an ASGI application.

```python
from starlette.routing import Route


class Endpoint:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        await self.app(scope, receive, send)


routes = [
    Route("/auth/login", Endpoint(auth.login)),
    Route("/auth/callback", Endpoint(auth.callback)),
    Route("/auth/logout", Endpoint(auth.logout)),
]
```

Pass them to `Starlette(routes=routes)` or `FastAPI(routes=routes)`.

### Store and hooks

- **`FlowStore.insert(PendingFlow, Request)`** saves the flow and its context without overwriting, commits, then returns `True`. It returns `False` when storage is full or in conflict.
- **`take(key, now)`** deletes an unexpired flow and its context in one atomic operation, commits, then returns `StoredFlow(record, context)`. It returns `None` when unavailable. Times are Unix seconds.
- **`on_authenticated(identity, request, context)`** authorizes the person and commits your session and audit transaction. It returns `LoginResult("session", cookies)`, `"denied"` or `"identity-only"`. The last two log the person out of ClaveÚnica.
- **`on_logout(request)`** checks the exact origin and your CSRF token, then commits the invalidation. It returns `LogoutResult("logged-out", clearing_cookies)`, or `LogoutResult("rejected", status=403)` (413 for oversized input).

The context comes from the browser that **started** the login. Check the session in `request` before you change an existing account, and never read the context from the login URL. Read your session cookie with `request.cookie(name)`.

Keep flows out of your logs. A read followed by a delete is not atomic, so use a single statement or transaction.

### Behavior

- All hooks are async. Run blocking database work with `asyncio.to_thread` or use an async driver.
- Cookies are complete Set-Cookie values. A new session redirects to `/`.
- Exceptions in your hooks return 503, without details.
- A login that another site loads as an image, script or frame returns 403.
- The handlers set no time limit for reading a body. Set one in your server or proxy.
- Cancellation never restores a consumed flow. Work you sent to a thread can still finish.
- The handlers never retry, create sessions, read environment variables or change ClaveÚnica addresses.

The concurrency limit applies per handler instance. Your application owns global limits and flow quotas.

### Logging

`on_event` is optional. It receives a read-only mapping with the event, code, status, request ID, timestamp, duration and level. Use a nonblocking sink, such as a bounded queue's `put_nowait`. Errors in the sink never change the response.

`on_event` can be async. The adapter then runs each call as a background task, and the response does not wait for it:

- The adapter does not limit pending tasks. If your function is slow, they accumulate in memory.
- Events that are still pending when the server stops can be lost.

Keep audit records in your hooks' transactions. Log events, not scopes, cookies, identities or raw exceptions.
