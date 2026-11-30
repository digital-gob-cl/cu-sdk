# cu-axum

Optional Axum 0.8 handlers for `cu-sdk`. Not yet published; use a path dependency
on this crate alongside `cu-sdk`. The core SDK has no Axum dependency.

Implement `cu_axum::Host` on your application's state, then construct
`Handlers::new(Arc<Client>, Arc<YourHost>, NonZeroUsize)` and mount its async
`login(Request)`, `callback(Request)` and `logout(Request)` methods on your routes.
They enforce GET/GET/POST; mount callback at the exact registered URI and preserve
the raw URI and repeated Cookie headers. The complete consumer is
`examples/rust/src/main.rs` in the source repository.

- `insert(&Login, &Parts)` commits the sensitive pending record and any request
  context before returning true; false means capacity/conflict.
- `take(key, now)` atomically deletes an unexpired record and context, commits, then
  returns `Some(StoredFlow { record, context })`, or `None`. Unix seconds, not milliseconds.
- `on_authenticated(identity, request, context)` authorizes and commits the host's
  session/business/audit transaction before returning `LoginResult::Session(cookies)`.
  `IdentityOnly` and `Denied` navigate through provider logout instead.
- `on_logout(request)` validates exact configured Origin and your CSRF token before
  committed invalidation. Return `LoggedOut(cookies)`, `Forbidden` or `PayloadTooLarge`.

Cookies are complete Set-Cookie values, kept as separate headers. Session success
returns to `/`; provider logout uses the client's fixed destination. `HostError`
fails closed as 503 without cookies/redirects. Callback limits are per instance,
with no waiting queue. No automatic retries, sessions or global logger are added.
The host owns aggregate limits, cleanup and cancellation of its own transactions.

Responses carry safe `AuthEvent` metadata in their extensions. Log this with your
own environment/level policy, not the request or headers; no exception, identity,
context, token or flow record is included. Logging never runs inside the adapter.
