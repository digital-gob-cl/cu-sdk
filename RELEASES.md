# Releases

What each version contains. The [release guide](docs/RELEASE.md) describes how to publish one.

## 0.2.0

Security and reliability fixes. We recommend that every host updates. Thanks to Sebastián Cifuentes for the report.

- The Fetch and ASGI handlers now match the flow cookie by its exact name. Before, another subdomain could interfere with a login.
- **Breaking:** `bind_callback_from_cookies` replaces `bind_callback` and takes the raw `Cookie` header (`bindCallbackFromCookies` in JavaScript).
- Read your session cookie with the new `read_cookie` (`readCookie` in JavaScript) instead of your framework's parser.
- **If you copied an example host**, make the same session cookie change. For Node.js, also copy the new `node.js` bridge and review the [proxy configuration](examples/README.md#rate-limit-logins).
- `cu-axum`: an unrelated non-ASCII cookie no longer blocks the callback.
- `claveunica-sdk`: a long query or cookie no longer stalls the event loop.

## 0.1.1

Security and compatibility fixes reported by 7TYPX Research. See the [security policy](SECURITY.md).

- Update `serde_json` to 1.0.157 (RUSTSEC-2026-0650) and `url` to 2.5.9 (RUSTSEC-2026-0592) in every package and native binary.
- Accept RUNs of one to eight digits, so people with RUNs below 1.000.000 can log in.
- `claveunica-server`: the release workflow publishes the seven native packages before the main package, with npm trusted publishing.
- Pin every GitHub Action in CI and release to a commit.

## 0.1.0

First release.

- `cu-sdk` and `cu-common`: server-side ClaveÚnica login with browser-bound state and PKCE, UserInfo RUN identity and provider logout URLs.
- `cu-axum`: optional Axum handlers.
- `claveunica-sdk` and `claveunica-asgi` for Python, with optional ASGI handlers.
- `claveunica-server` for Bun and Node.js, with optional Fetch handlers.
- `claveunica-web`: the official ClaveÚnica button and a same-origin browser helper.
- Licensed under Apache-2.0.
