# Releases

What each version contains. The [release guide](docs/RELEASE.md) describes how to publish one.

## 0.2.3

Existing clients keep their defaults. To change a setting, use [`Client::builder`](cu-sdk/README.md#configure-your-environments) in Rust or pass it to `Client` in [Python](sdk-uniffi/README.md#environments) or [JavaScript](sdk-js/README.md#browser-and-environments).

- Select a trusted HTTPS provider for development or certification. The default is production.
- Allow 10 to 30 minutes for login, including a second factor. The default is 10 minutes. Pending logins keep their original deadlines when you change this setting.
- Set a timeout of 1 to 10 seconds for each token and UserInfo request. The default is 10 seconds.
- Check whether the user needs to update their password. Rust exposes the flag through [`complete_login_with_details`](cu-sdk/README.md#finish-a-login). Python and JavaScript return it on `Identity` as `password_update_required` and `passwordUpdateRequired`, respectively.
- Complete a login in a [synchronous Flask worker](sdk-uniffi/README.md#finish-a-login-in-flask) with `client.complete_login_sync(...)`.

## 0.2.2

Security and reliability fixes. We recommend that every host updates.

- A page on another subdomain could interrupt a login in progress by loading your login address as an image, script or frame. The login handlers now refuse those requests with a 403.
- **Check your client ID and secret before you update.** The client no longer starts when either one contains a control character, such as the line break at the end of a secret file. The reason is `ControlCharacter`. A space or a byte order mark (BOM) at the start or end gives `SurroundingSpace`.
- The client no longer starts with the address `0.0.0.0` or `[::]`, or with the cookie name `__Host-` and nothing after it.
- An error page over 64 KiB from ClaveÚnica now gives `ProviderUnavailable`. Before, it gave `InvalidResponse`.
- `cu-sdk`: the client now trusts only the root certificates compiled into it. Before, another crate in your application could make it trust the certificates of the operating system. If your network inspects TLS and your logins depended on that, they now fail with `ProviderUnavailable`.
- `claveunica-server`: when your store returns no record, the callback now answers 503. Before, it logged the person out of ClaveÚnica.
- `claveunica-server`: `isSdkError` now returns `false` for an error with a getter that throws. Before, it threw that error.
- `claveunica-asgi`: `on_event` can now be an async function. Before, its events were lost.
- `claveunica-asgi`: a cookie with a control character now answers 503. The handlers remove spaces and tabs at the start and end of a cookie. Before, the server could drop the response after the log reported success.
- `claveunica-sdk`: `str(identity)` no longer contains the RUN or the names. Read `identity.run`, `identity.nombres` and `identity.apellidos`.
- `claveunica-web`: `getSession` now always asks the page's own site. Before, a `<base>` element could send the request to another site.
- **If you copied an example host**, copy its changes. Only the owner can now read a new database. For an existing one, run `chmod 600` on the database and its `-wal` and `-shm` files.
- The Linux release images check Rust, Bun and Node.js against known checksums. A weekly job looks for vulnerable dependencies.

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
