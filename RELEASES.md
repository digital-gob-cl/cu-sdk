# Releases

What each version contains. The [release guide](docs/RELEASE.md) describes how to publish one.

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
