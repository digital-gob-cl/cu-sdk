# cu-axum

[![crates.io](https://img.shields.io/crates/v/cu-axum.svg)](https://crates.io/crates/cu-axum)

Add ClaveÚnica login, callback and logout routes to your Axum 0.8 application with [`cu-sdk`](https://crates.io/crates/cu-sdk). Your application keeps its storage, sessions and authorization rules.

```sh
cargo add cu-sdk cu-axum
```

## Usage

1. Implement `cu_axum::Host` on your application's state.
2. Create `Handlers::new(Arc<Client>, Arc<YourHost>, NonZeroUsize)`. The number sets how many callbacks one instance handles at once.
3. Mount its async `login(Request)`, `callback(Request)` and `logout(Request)` methods on your routes.

Mount `callback` at your exact registered address. Keep the raw URI and any repeated Cookie headers. The handlers accept GET for login and callback, and POST for logout.

See the [complete Axum and SQLite host](https://github.com/digital-gob-cl/cu-sdk/blob/main/examples/rust/src/main.rs) for every hook.

### Host hooks

- **`insert(&Login, &Parts)`** saves the sensitive pending record and any request context, commits, then returns `true`. It returns `false` when storage is full or in conflict.
- **`take(key, now)`** deletes an unexpired record and its context in one atomic operation, commits, then returns `Some(StoredFlow { record, context })`. It returns `None` when unavailable. Times are Unix seconds.
- **`on_authenticated(identity, request, context)`** authorizes the person and commits your session and audit transaction. It returns `LoginResult::Session(cookies)`, `IdentityOnly` or `Denied`. The last two log the person out of ClaveÚnica.
- **`on_logout(request)`** checks the exact origin and your CSRF token, then commits the invalidation. It returns `LoggedOut(cookies)`, `Forbidden` or `PayloadTooLarge`.

The context comes from the browser that **started** the login. Check the session in `request` before you change an existing account, and never read the context from the login URL. Read your session cookie with `cu_sdk::read_cookie`.

### Behavior

- Cookies are complete Set-Cookie values, each in its own header.
- A new session redirects to `/`. Logout uses the client's first logout destination.
- A login that another site loads as an image, script or frame returns 403.
- A `HostError` returns 503, without cookies or redirects.
- Callbacks beyond the limit get 503 right away.
- The handlers never retry, create sessions or install a logger.

Your application owns global limits, cleanup and cancellation of its own transactions.

### Logging

Each response carries an `AuthEvent` in its extensions. Log it instead of the request or its headers. The event never includes errors, identities, context, tokens or flow records.
