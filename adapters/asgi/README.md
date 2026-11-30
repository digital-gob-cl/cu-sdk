# claveunica-asgi

Opt-in ASGI handlers for the Rust-backed `claveunica-sdk`. Not yet published.
Install the candidate SDK wheel first, then `pip install ./adapters/asgi`.
ASGI servers are application dependencies, not adapter dependencies.

Create `Handlers(client=client, store=store, on_authenticated=authenticated,
on_logout=logout, max_concurrent_callbacks=32)` after fork on the serving event loop.
Mount `auth.login`, `auth.callback` and `auth.logout` as ASGI HTTP applications at your
login, exact registered callback and logout paths. They enforce GET/GET/POST.
Pass the original scope: its raw `query_string` and repeated headers must survive routing.

`FlowStore.insert(PendingFlow, Request)` asynchronously commits insert-if-absent and
application context before returning true; false reports capacity/conflict.
`take(key, now)` atomically deletes an unexpired flow and its context, commits, then
returns `StoredFlow(record, context)` or `None`. Expiry uses Unix seconds.
Never log these inputs or implement take as a separate read and delete.

`on_authenticated(identity, request, context)` authorizes and commits the application's
session/business/audit transaction before returning `LoginResult("session", cookies)`.
Use `"denied"` or `"identity-only"` for the other outcomes. Cookies are complete
Set-Cookie values; session success returns to `/`, other bound outcomes visit provider logout.
`on_logout(request)` validates exact configured Origin and your session CSRF token,
commits invalidation, then returns `LogoutResult("logged-out", clearing_cookies)`;
`LogoutResult("rejected", status=403)` or 413 rejects without clearing anything.

All hooks are async. Offload complete blocking transactions with `asyncio.to_thread`
or use a nonblocking driver. Exceptions fail closed as sanitized 503 responses.
Cancellation never restores a consumed flow; an offloaded transaction can still finish.
There are no retries, application sessions, environment loading or provider overrides.
Capacity is per handler instance; the application owns aggregate limits and flow quotas.

Optional `on_event` receives an immutable safe mapping (event, code, status, fresh
request ID, timestamp, duration and level). Use a synchronous nonblocking sink such
as a bounded queue's `put_nowait`; sink exceptions cannot change the response.
Do not use it for transactional audit. Never log scopes, cookies, identities or raw exceptions.

The complete ASGI/SQLite host is in `examples/python/host.py` in the source repository.
Its installed-package HTTP tests cover real transactions, independent-worker races,
CSRF and failed commits; synthetic-provider results are not provider certification.
