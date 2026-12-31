# ADR 001: ClaveÚnica SDK in Rust with language bindings

**Status:** Accepted. **Date:** 2026-11-18, revised 2026-12-27.

Implement server-side ClaveÚnica authentication once in Rust. Expose it as the `cu-sdk` crate, to Python through UniFFI and to Bun/Node.js through NAPI-RS, with Bun as the primary JavaScript runtime and Node.js as a required compatibility target. Ship framework-independent HTML/CSS and optional browser JavaScript that call the application's backend. The browser never receives the client secret, PKCE verifier or provider tokens.

## Context

The behavior comes from an existing internal digital-gob-cl application and the official [integration manual][integration] and [button guide][button]. That application mixed the protocol with its own configuration, database, authorization and sessions. The SDK extracts only the protocol and identity behavior. The manual's examples use short states and localhost callbacks, which contradict its own requirements. The SDK follows the requirements.

## Layout

| Package | Responsibility |
| --- | --- |
| `cu-common` | `Run`, `Identity` and `Error`. No HTTP or runtime. |
| `cu-sdk` | Public Rust API: login/logout URLs, state/PKCE, callback binding, token/UserInfo transport. Re-exports `cu-common`. |
| `cu-sdk-uniffi` → `claveunica-sdk` | Python bindings generated from the public `cu-sdk` API. |
| `cu-sdk-js` → `claveunica-server` | NAPI-RS adapter for Bun and Node.js. No OAuth logic in TypeScript. |
| `cu-axum`, `claveunica-asgi`, `claveunica-server/fetch` | Optional HTTP handlers; application hooks own storage, sessions and policy. |
| `adapters/alias` → `claveunica` | PyPI alias without code; installs the same version of `claveunica-sdk`. |
| `web/` → `claveunica-web` | Official button assets and a same-origin browser helper. |

One Cargo workspace and lockfile. Consumers do not install the binding crates. Add no shared crate until a consumer needs one.

## The SDK owns the protocol; the host owns durable state and sessions

The API is `begin_login`, `bind_callback_from_cookies`, `complete_login` and `logout_url`/`logout_url_to`. The [package guides](API.md) document it. There are no cross-language storage callbacks.

The host provides two durable operations:

- **Insert-if-absent:** persist the pending record before sending its cookie and redirect.
- **Take-if-unexpired:** atomically return and delete the record, and commit **before** any provider call. If the commit fails or is uncertain, stop the login.

A separate read and delete, a per-process mutex or a signed cookie does not guarantee one use across workers. The stored record contains the PKCE verifier, so keep it secret. The host authorizes the RUN and owns sessions, CSRF, quotas and cleanup.

### State, PKCE and callback rules

- Flow cookie and verifier: 32 bytes of OS randomness each, unpadded base64url. `state` is the cookie's SHA-256, so whoever reads a callback URL, such as in a proxy log, cannot build the cookie. Persist only the state's SHA-256, with a 600-second expiry (`now >= expires_at` is expired). Workers' clocks differ, so accept a record created up to 60 seconds in the future. Its expiry does not move.
- Cookie `__Host-cu_state`: `Secure; HttpOnly; SameSite=Lax; Path=/; Max-Age=3600`. It outlives the 600-second flow, so a person who returns late is logged out of ClaveÚnica instead of getting a 403. One pending flow per integration; the newest login wins, and a stale tab never clears a newer cookie.
- The adapters answer 403 to a login that another site loads as an image, script or frame, because its cookie would replace the one of a login in progress. They read the browser's `Sec-Fetch-Site`, `Sec-Fetch-Mode` and `Sec-Fetch-Dest` headers, and accept requests without them. `cu-sdk` holds the rule in a hidden function that only the adapters call. ClaveÚnica refuses frames too. Another site can still open the login as a page.
- Rust parses the raw `Cookie` header. `read_cookie` trims only space and tab, matches the name byte for byte and refuses a repeated cookie. Browsers keep other whitespace as part of the name, so trimming it would defeat `__Host-`. Adapters and hosts never parse cookies.
- Compare `state` with the cookie's hash in constant time before any lookup. Reject missing or duplicate parameters. An `error` response never reaches token exchange.
- Always send S256 PKCE. Whether ClaveÚnica enforces it is a [release gate](#release-gates).
- Keep queries, cookies and tokens out of logs. Login and callback responses send `Cache-Control: no-store` and `Referrer-Policy: no-referrer`.

### Wire protocol

| Operation | Endpoint (`https://accounts.claveunica.gob.cl`) | Behavior |
| --- | --- | --- |
| Authorize | `/openid/authorize/` | Browser GET; `scope=openid run name`, fresh state, S256 challenge |
| Token | `/openid/token/` | Backend form POST; credentials in the body only |
| UserInfo | `/openid/userinfo/` | Backend POST with Bearer token |
| Logout | `/api/v1/accounts/app/logout` | Browser top-level GET to a configured destination |

Every environment uses these endpoints with its own credentials. Published packages cannot override the endpoints, inject an HTTP client or disable certificate validation. Only separate test builds can. Backend calls use rustls with TLS 1.2+ and the root certificates compiled into each package, so a change of roots needs a release and not a system update. They follow no redirects, read at most 64 KiB, time out after 10 seconds per call and 20 seconds per login, and never retry a code exchange. Errors never carry provider bodies, tokens, credentials or RUNs. The redirect URI must use HTTPS, avoid loopback addresses and match the registered one byte for byte.

### Identity is the RUN from UserInfo

Identity is the modulo-11-validated RUN from backend UserInfo, never `sub` or an unverified `id_token`. Names are display data, never authorization keys. The SDK does not store or refresh tokens.

### Logout is a host/browser operation, not a backend HTTP call

Only browser navigation can clear ClaveÚnica's cookie. `logout_url_to` accepts only exact configured same-origin destinations (one to eight).

| Outcome | Local action | Provider logout |
| --- | --- | --- |
| Explicit logout | Check CSRF and origin, durably invalidate the session | Then navigate |
| The local session ended, but the browser still sends its cookie | Clear the cookie and start no login yet | Yes |
| Valid flow with provider denial or application rejection | Consume the flow, issue no session | Yes |
| Missing, mismatched or malformed unbound callback | Reject; keep unrelated sessions and newer flows | No |
| Bound but expired or used flow | Reject; no provider calls | Yes |
| Local invalidation fails | Report failure | No |

Never use fetch, iframes or popups for provider logout.

## Bindings and distribution

Python uses UniFFI 0.33 or later with maturin. Earlier versions stall the event loop on long arguments. Bun and Node use one NAPI-RS package with per-platform prebuilds. Installing never requires Rust or compiles code. The loader is handwritten. A generated one also names packages this project does not publish, and Bun downloads and runs such a name if someone registers it. NAPI-RS supports Bun only as best effort, so this project tests Bun itself and its failures block a release. Network calls are async only. The required targets are Linux glibc and Alpine/musl on x64 and ARM64, macOS x64 and ARM64, and Windows x64, as defined in [CI](../.github/workflows/ci.yml).

All packages share one version. **License: Apache-2.0**, replacing MIT on 2026-11-30. It grants no right to the [ClaveÚnica name or logo](../README.md#licencia-y-marca).

## Acceptance cases

Exercise these through public APIs, installed packages and the complete hosts:

- **State and PKCE:** independent 43-character cookies, whose hash is the state; neither is persisted, and the cookie never appears in a URL; S256 matches an independent RFC 7636 vector.
- **Cookie names:** every byte before the name except space and tab makes it another cookie, in every binding, adapter and host; unrelated cookies never affect the result.
- **Binding, expiry and replay:** wrong or duplicate state, or a cookie built from the URL, rejects without consuming the legitimate flow; expiry is exact; racing workers cause at most one exchange and one session; a failed commit causes zero provider calls.
- **Wire and transport:** exact methods, fields and encoding; redirects, error statuses, malformed or oversized bodies and timeouts yield no identity and forward no credentials.
- **Identity:** `sub` differs from RUN; check digits, number formats and Unicode names.
- **Logout:** follows the outcome table; storage failure never reports success.
- **Parity:** Python, Bun and Node return Rust's identities and error categories on every required target, including Alpine, without a compiler.
- **Privacy:** known test secrets never appear in logs, errors, bundles or browser storage.

Local tests use a simulated provider, so they do not prove how ClaveÚnica behaves.

## Release gates

- All required CI targets pass.
- In the authorized sandbox: real login, logout and re-login, denied-user logout, registered URIs, and PKCE probes with correct, missing and wrong verifiers, each using a fresh code.
- ClaveÚnica confirms the RUN range. The manual gives none. The SDK accepts one to eight digits, because a minimum of seven would lock out RUNs below 1.000.000.
- Publisher access is confirmed on each registry.

The [release guide](RELEASE.md) describes approval and publishing.

## Alternatives rejected

- **Browser-only WASM:** a browser cannot protect a client secret.
- **Separate Python/JavaScript implementations:** protocol behavior would drift.
- **SDK-owned storage and sessions:** couples consumers to one store and authorization model.
- **Generic OAuth/OIDC library or HTTP sidecar:** not needed for ClaveÚnica.

[integration]: https://wikiguias.digital.gob.cl/Manuales/Integraci%C3%B3n_Clave%C3%9Anica
[button]: https://wikiguias.digital.gob.cl/Manuales/Bot%C3%B3nCU
