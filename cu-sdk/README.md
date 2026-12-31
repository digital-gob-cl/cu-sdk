# cu-sdk

[![crates.io](https://img.shields.io/crates/v/cu-sdk.svg)](https://crates.io/crates/cu-sdk)
[![docs.rs](https://img.shields.io/docsrs/cu-sdk)](https://docs.rs/cu-sdk)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/digital-gob-cl/cu-sdk/blob/main/LICENSE)

Add ClaveÚnica login to your Rust backend. The SDK binds each login to the browser, uses PKCE, exchanges the code and returns the validated RUN. The same code powers the [Python](https://github.com/digital-gob-cl/cu-sdk/tree/main/sdk-uniffi) and [Bun and Node.js](https://github.com/digital-gob-cl/cu-sdk/tree/main/sdk-js) packages.

## Installation

```sh
cargo add cu-sdk
```

You need Rust 1.94 or later. Async calls run on your application's Tokio runtime.

## Quickstart

Create one client per integration and reuse it across requests. Read your credentials from `CU_CLIENT_ID` and `CU_CLIENT_SECRET`. Use the exact HTTPS addresses you registered with ClaveÚnica.

```rust
use cu_sdk::{Client, Config};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut config = Config::new(
        std::env::var("CU_CLIENT_ID")?,
        "https://example.gob.cl/auth/callback".into(),
        "https://example.gob.cl/".into(),
    );
    config.post_logout_uris.extend([
        "https://example.gob.cl/auth/failed".into(),
        "https://example.gob.cl/auth/denied".into(),
    ]);
    let client = Client::new(
        config,
        std::env::var("CU_CLIENT_SECRET")?,
    )?;
    let login = client.begin_login()?;
    // Commit login.server_record(), keyed by login.storage_key(), with login.expires_at().
    // Only after commit: send login.set_cookie() and redirect to login.authorization_url().
    assert!(login.expires_at() > 0);
    Ok(())
}
```

- **Cookie name:** the default is `__Host-cu_state`. Give each integration on the same origin its own `__Host-` name.
- **Expiry:** `expires_at()` returns Unix seconds.
- **Server record:** it holds the PKCE verifier. Keep it in protected server storage, out of responses and logs.

### Choose a logout destination

Add logout destinations when your application shows different outcomes, such as a denied login. `post_logout_uris` accepts one to eight exact HTTPS addresses on the callback's origin, without user info, query or fragment.

- `logout_url()` uses the first destination.
- `logout_url_to("https://example.gob.cl/auth/denied")?` uses another listed destination.

Choose the destination in your server code, never from request parameters. An unlisted address returns `InvalidConfiguration`. The optional HTTP adapters always use the first destination.

## Finish a login

1. Call `client.bind_callback_from_cookies(raw_query, cookie_headers)` before you touch storage. Pass the raw query, with any repeated parameters, and every raw `Cookie` header. Read your session cookie with `cu_sdk::read_cookie`.
2. Delete the unexpired record at `callback.storage_key()` in one atomic operation, and **commit** the deletion.
3. Choose **one** completion method. Both consume the callback.
   - For the RUN and names, call `client.complete_login(callback, &record).await`. It returns an `Identity` with `run`, `nombres`, and `apellidos`.
   - For password status too, call `client.complete_login_with_details(callback, &record).await`. It returns `LoginDetails` with `identity` and `password_update_required`. Only JSON `true` in UserInfo sets the flag.
4. Check any password requirement before granting access. Apply your authorization rules to `identity.run` and create a session.
5. Clear the flow cookie with `client.clear_cookie()`.

After a failed code exchange, start a new login.

To log out, check the CSRF token and origin, commit the session invalidation, then redirect the browser to `client.logout_url()`.

See the [complete Axum and SQLite host](https://github.com/digital-gob-cl/cu-sdk/blob/main/examples/rust/src/main.rs) for denial, expiry, failed commits and logout.

## Handle errors

Match `Error` variants, or use `error.code()` for the same codes in every language. `Error::InvalidConfiguration { field, reason }` names the field and the reason, never the rejected value. Read the [errors and diagnostics guide](https://github.com/digital-gob-cl/cu-sdk/blob/main/docs/API.md) for each fix.

- `Error::ProviderRejected` means ClaveÚnica refused the request with a 4xx status, such as UserInfo 401.
- `Error::ProviderUnavailable` covers 5xx responses, network failures and timeouts.
- `LOGIN_COMPLETION_TIMEOUT` limits completion to 20 seconds. Budget extra time for your queue and database.

Log error codes, not identities, flow records or raw errors.

## Configure your environments

`Client::new(config, secret)` connects to production. For other environments, use `Client::builder` and set only the options you need:

```rust
pub fn certification_client(config: Config, secret: String) -> Result<Client, cu_sdk::Error> {
    use std::time::Duration;

    Client::builder(config, secret)
        .provider_origin("https://accounts.example.gob.cl")
        .flow_lifetime(Duration::from_mins(30))
        .provider_timeout(Duration::from_secs(2))
        .build()
}
```

The provider receives your client secret. Set `provider_origin` from trusted server configuration, never from a request. Use an HTTPS origin without a path or trailing slash. The SDK keeps the same endpoint paths and TLS checks.

| Setting | Default | Allowed values |
| --- | --- | --- |
| `flow_lifetime` | 10 minutes | 600 to 1,800 whole seconds from login start |
| `provider_timeout` | 10 seconds | 1 to 10 whole seconds per token or UserInfo request |

Upgrade every worker before enabling longer flows. The lifetime applies only to new logins. Store each record until its original `login.expires_at()`. A longer flow does not extend the provider's authorization code or session.

The SDK reads no environment variables and installs no logger. See the [environment profiles and safe logs](https://github.com/digital-gob-cl/cu-sdk/blob/main/examples/README.md) in the examples.

## Test your integration

Clone the [repository](https://github.com/digital-gob-cl/cu-sdk) and run `python tests/smoke_check.py`. It runs login scenarios against a simulated provider and needs no credentials.

Adapt the [test fixture](https://github.com/digital-gob-cl/cu-sdk/blob/main/tests/README.md) to your own routes, store and sessions.

## Probe the ClaveÚnica sandbox

With an authorized integration, set `CU_SANDBOX_CLIENT_ID`, `CU_SANDBOX_CLIENT_SECRET` and the registered `CU_SANDBOX_REDIRECT_URI` from your secret store. Then run:

```sh
cargo test -p cu-sdk --lib sandbox::userinfo_rejects_unissued_token -- --ignored --exact
```

The probe calls the official UserInfo address with a token that ClaveÚnica never issued, and expects HTTP 401. It confirms the connection, not your client's registration.
