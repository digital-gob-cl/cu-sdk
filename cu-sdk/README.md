# cu-sdk · Rust

Backend-only ClaveÚnica authentication. Rust 1.94+, edition 2024; async completion uses the host's Tokio runtime. This crate re-exports `Config`, `Client`, `Error`, `Identity` and `Run`; consumers do not need UniFFI or NAPI-RS.

Not yet published. In this checkout use `cu-sdk = { path = "/path/to/cu-sdk/cu-sdk" }`; after publication the coordinate will be `cu-sdk = "0.1"`. Reuse a client per integration rather than building its HTTP pool on every request.

## Quickstart

Supply backend credentials through `CU_CLIENT_ID` and `CU_CLIENT_SECRET`. Replace the example URLs with your exact registered HTTPS destinations. This snippet validates configuration and creates a pending flow without contacting the provider.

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

`Config::new` defaults `cookie_name` to `__Host-cu_state`. Give integrations on the same origin distinct `__Host-` names. Expiry is Unix seconds. The server record contains the recoverable verifier and must stay in protected server storage, never JSON responses or logs.

The single logout argument remains valid; add destinations only when your host needs distinct outcomes. `post_logout_uris` accepts one to eight exact, same-origin HTTPS URLs without userinfo/query/fragment. `logout_url()` uses the first; `logout_url_to("https://example.gob.cl/auth/denied")?` selects a listed destination. Unlisted or differently spelled URLs fail with safe `InvalidConfiguration` labels. Select from server-side outcome policy, never request parameters. Optional HTTP adapters continue using the default; use the staged API when your host chooses the outcome URL.

## Host contract

Call `client.bind_callback(raw_query, state_cookie)` before touching storage; preserve duplicate query parameters. Atomically take the unexpired record at `callback.storage_key()` and **commit** deletion before `client.complete_login(callback, &record).await`. That returns the authenticated UserInfo `Identity`, never provider tokens. Rust consumes the handle; storage must still enforce one-time use across workers.

Authorize `identity.run` and create/rotate the application's own session. Clear the flow cookie with `client.clear_cookie()`. On logout, validate CSRF/origin and commit local session invalidation before navigating the browser to `client.logout_url()`. Never automatically retry an authorization-code exchange. The [complete Axum/SQLite host](https://github.com/digital-gob-cl/cu-sdk/blob/main/examples/rust/src/main.rs) demonstrates denial, expiry, failed commits and logout paths.

Match `Error` variants or use `error.code()` for stable cross-language categories. `Error::InvalidConfiguration { field, reason }` contains fixed safe labels, never the invalid value; `field()` and `reason()` return `None` for other errors. [Error handling and diagnostics](https://github.com/digital-gob-cl/cu-sdk/blob/main/docs/API.md) explain remedies. Do not log identities, flow records or arbitrary host errors.

`Error::ProviderRejected` distinguishes otherwise-unclassified provider 4xx refusals (including UserInfo 401) from `ProviderUnavailable`. Token `invalid_grant` and `invalid_client` keep their specific errors on 4xx, never on 5xx. Exported `Duration` constants `PROVIDER_REQUEST_TIMEOUT` (10 s) and `LOGIN_COMPLETION_TIMEOUT` (20 s) are the enforced limits, not configurable defaults; allow additional host time for queues and database/session commits.

The SDK reads no environment, installs no logger and owns neither persistence nor sessions. [Profiles and safe logs](https://github.com/digital-gob-cl/cu-sdk/blob/main/examples/README.md) belong to the host. Every environment uses the same official endpoints and TLS policy.

## Smoke-test your application

From the repository checkout, `python tests/smoke_check.py` builds a separate Rust HTTP consumer and runs credential-free integration scenarios with real SQLite and two workers. Adapt the [consumer fixture interface](https://github.com/digital-gob-cl/cu-sdk/blob/main/tests/README.md) to your application's routes, store and session model; the same runner checks committed consumption, replay/races, authorization, failed commits, logout and telemetry. It does not require Python SDK bindings. Production builds retain fixed provider endpoints; synthetic testing uses separately instrumented artifacts that must never ship.

## Authorized sandbox probe

Only with an authorized integration, supply `CU_SANDBOX_CLIENT_ID`, `CU_SANDBOX_CLIENT_SECRET` and the exact registered HTTPS `CU_SANDBOX_REDIRECT_URI` through your secret store/process environment, then explicitly run:

```sh
cargo test -p cu-sdk --lib sandbox::userinfo_rejects_unissued_token -- --ignored --exact
```

This ignored test requires that configuration (missing or invalid values fail), uses the SDK's private bounded transport and fixed official UserInfo endpoint, and asserts HTTP 401 for `a-token-that-was-never-issued`. It sends neither client credential to UserInfo and exposes no public token API. It does **not** authenticate the configured client, verify registration or complete the other [certification gates](https://github.com/digital-gob-cl/cu-sdk/blob/main/docs/ADR.md#release-gates). Default test runs skip the live probe; an ignored result is not provider evidence.
