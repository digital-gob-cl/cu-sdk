# Releases

What each version contains. The [release guide](docs/RELEASE.md) describes how to publish one.

## 0.2.1

Security and reliability fixes. We recommend that every host updates. Thanks to Sebastián Cifuentes for the report.

- `claveunica-server` on macOS asked for a package name that this project did not publish. With Bun and no `node_modules`, anyone who registered that name could run code in the application. The name is now reserved, which also protects earlier versions. The loader now names only published packages.
- Whoever read an unused callback address, for example in a proxy log, could finish that login as the other person. The flow cookie now holds a secret that the address does not reveal.
- **Update all your workers at once.** Old and new versions reject each other's callbacks. Logins in progress during the update fail once.
- **If you copied an example host**, copy its session changes. When a session ends without a logout, the host now closes ClaveÚnica before the next login, so the next person on a shared computer does not enter as the previous one.
- **If you copied `tests/smoke.py`**, copy the new version.
- A login that takes more than 10 minutes now logs out of ClaveÚnica instead of showing a 403.
- A login now works when the workers' clocks differ by up to 60 seconds.
- `claveunica-server`: type errors no longer repeat the rejected value, which could be the client secret. Their `code` is now `InvalidArg` instead of `StringExpected`.
- `claveunica-sdk`: copying or pickling a `Client`, `Login` or `Callback` now raises `TypeError`. Before, it corrupted memory and could crash the process.
- Review the new [proxy configuration](examples/README.md#rate-limit-logins) and [log settings](examples/README.md#keep-callback-addresses-out-of-proxy-logs).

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
