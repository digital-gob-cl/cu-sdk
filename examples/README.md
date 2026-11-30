# Backend examples

These examples share real SQLite storage and the same browser routes. They are integration references, **not a complete application's authorization policy**. By default any authenticated RUN is accepted; replace the host's `authorize` decision (Rust: `CU_ALLOWED_RUN`) with your own policy before deployment. Schema: [schema.sql](schema.sql). Protocol and atomic-store obligations: [ADR](../docs/ADR.md#the-sdk-owns-the-protocol-the-host-owns-durable-state-and-sessions).

Bun/Node use the installed [Fetch adapter](../sdk-js/README.md#fetch-handlers-for-bun-and-node), Python uses [ASGI](../adapters/asgi/README.md), and Rust uses [Axum](../cu-axum/README.md). Hosts retain SQL transactions, authorization, session/CSRF cookies and exact-Origin validation; adapters handle protocol-facing HTTP responses. The staged SDK API remains available without adapters.

## Export a standalone starter

After building candidates with `python tests/verify.py`, export into a new directory:

```sh
python tools/starter.py bun ../my-cu-app
# Also accepts rust, python or node; --candidates selects another candidate directory.
```

The export contains its own installation instructions, host, assets, profile example, doctor and `python tests/check.py` quick smoke. It imports nothing from this checkout. Rust vendors source crates until publication; other runtimes copy this platform's production candidates. **Never deploy `tests/packages` or `target/instrumented`: those dependencies allow the synthetic provider.** Smoke builds/installs separately and cannot replace production dependencies. Destinations are never overwritten. Replace the example authorization policy before deployment.

## Run a host

Build/install the SDK packages first. During development, `python tests/verify.py` produces local production wheels and tarballs. For Python, install both `target/proof/prod/wheels/*.whl` and `target/proof/prod/adapters/*.whl`, then `python -m pip install -r examples/python/requirements.txt`. For JavaScript, install both `target/proof/prod/claveunica-server-0.1.0.tgz` and the matching `claveunica-server-<platform>-0.1.0.tgz` into `examples/javascript` using `bun add`. Packages are not yet available from public registries.

Supply `CU_CLIENT_ID` and `CU_CLIENT_SECRET` through your process manager or secret store; do not commit credentials. The profile selector does **not** select credentials: inject the matching pair for each deployment. Only the backend sees the secret.

### Select an environment

All four hosts use `CU_PROFILE=development|qa|production` (default `development`). Copy [profiles.example.json](profiles.example.json), replace its placeholder origins with your registered origins, and select the file with `CU_PROFILES_FILE`. The file is JSON data, never executable shell code. It contains only these nonsecret string values:

| Field | Default without a file value | Meaning |
| --- | --- | --- |
| `APP_ORIGIN` | Required | Registered HTTPS origin, without a trailing slash, path, credentials, query or fragment. Register its exact `/auth/callback` URI and `/` logout destination. |
| `CU_DATABASE` | `<profile>.sqlite` | Writable SQLite file. Workers of one application share it; environments must not. Relative paths are resolved from the process working directory. Use a transactional database/service for multi-machine deployments. |
| `PORT` | `3000` | Internal loopback HTTP port, `1`–`65535`. Terminate HTTPS at a trusted reverse proxy. |
| `LOG_LEVEL` | `info` | `debug`, `info`, `warn`, `error` or `off`. |

Explicit process variables override selected profile values; an empty variable is an invalid value, not a request to fall back. With no `CU_PROFILES_FILE`, the same variables work directly. A specified missing/malformed file, unknown profile/field or invalid setting fails startup; it never silently selects another environment. Credentials and provider overrides are rejected as profile fields. Provider endpoints and TLS/cookie protections remain unchanged in every profile.

```sh
export CU_PROFILES_FILE="$HOME/.config/cu-sdk/profiles.json"
export CU_PROFILE=qa
```

From the repository root, choose one:

```sh
bun examples/javascript/bun.js
node examples/javascript/node.js
python examples/python/host.py
cargo run -p cu-host-example
```

Change `CU_PROFILE` and inject that deployment's credentials, then restart to switch environments. Override `LOG_LEVEL=debug` for diagnostics without editing the profile. The browser has no environment configuration or credentials; it uses its same-origin backend.

Node's example uses `node:sqlite`, available from Node 22.13 (the SDK itself supports Node 22). Python serves ASGI with pinned Uvicorn and offloads complete SQLite transactions to threads; access logging is disabled. Construct SDK clients after worker processes fork. Do not cancel a database thread and assume its transaction rolled back.

## Diagnose configuration without starting the host

After installing dependencies (Rust: also `cargo build -p cu-host-example`), run:

```sh
python tools/doctor.py bun
# rust | python | node; --project points at a standalone starter.
```

Use the Python environment where the SDK is installed. Doctor invokes the real host's `--check-config`, loads its SDK, and checks profile/process precedence and production URL/credential/cookie validation. It prints safe JSON with fixed field/reason/remedy labels and exits nonzero on failure, including missing native packages. It opens no database/listener and makes no provider request. It **does not** check credential validity, registered callbacks, database connectivity or deployed proxy/TLS behavior; run your separate acceptance checks for those.

## Read safe structured logs

Each handled request gets a new random `X-Request-ID` response header; inbound request IDs are ignored. The matching JSON line on stderr contains `timestamp_ms` (UTC Unix milliseconds), `level`, `event`, `environment`, `request_id`, `status`, `code` and `duration_ms`. Events distinguish `cu.login.started`, `cu.login.succeeded`, `cu.login.failed`, `cu.logout.succeeded` and `cu.logout.failed`. Identity-only success means authorization succeeded without creating a local session. Ordinary page/session/asset requests use `http.request` at `debug`; successful auth operations use `info`, refusals use `warn`, and HTTP 5xx failures use `error`.

SDK failures retain their [stable error code](../docs/API.md#branch-on-categories-not-messages). Host authorization denial uses `AuthorizationDenied`, capacity limits use `Busy`, other rejected requests use `RequestRejected`, and unexpected host/storage failures use `HostUnavailable`. A failed database commit is logged as failure, never successful login/logout. Unknown exception messages are not serialized.

Fatal startup failures always emit `cu.host.failed` and exit nonzero, even with `LOG_LEVEL=off`. Invalid host settings use `InvalidHostConfiguration` with fixed `field`/`reason` labels: `CU_PROFILE` / `UnknownProfile`, `CU_PROFILES_FILE` / `Unreadable` or `InvalidProfileFile`, `APP_ORIGIN` / `Required` or `InvalidOrigin`, `CU_DATABASE` / `Required`, `PORT` / `InvalidPort`, `LOG_LEVEL` / `InvalidLogLevel`. SDK configuration errors retain their own labels, such as `client_secret` / `Required`. Unknown storage/runtime failures use `StartupFailed` with null details. File paths, malformed content and rejected values never appear in these events.

Capture stderr with your process manager, or redirect it locally and filter with `jq`:

```sh
bun examples/javascript/bun.js 2>cu-host.log
# In another terminal:
jq 'select(.level == "warn" or .level == "error")' cu-host.log
```

Even at `debug`, records contain no raw URLs/query strings, headers, bodies, cookies, codes/state/verifiers, provider tokens, identities, SQL text or raw exceptions. Keep proxy/access logs and external telemetry equally restricted; these example loggers do not configure those systems. No browser console logging or SDK-global logger is installed.

## What the host demonstrates

- `/auth/login` commits a hash-keyed pending flow before issuing the HttpOnly state cookie and full-page provider redirect.
- `/auth/callback` binds the raw query/cookie, atomically deletes and **commits** the pending record, then calls the Rust SDK. A denied or browser-bound failed login redirects through provider logout; an unbound callback returns 403 without changing another flow/session.
- `/` renders a script-free official login anchor or a signed-in page with an escaped display name and protected logout form. Its `same-origin` referrer policy preserves the browser's logout Origin header; authentication callbacks retain `no-referrer`.
- `/auth/logout` requires the exact origin and session CSRF token, commits local session deletion, then returns a 303 to provider logout. A failed commit leaves a visible failure, not a misleading logout redirect.
- `/auth/session` returns only the host identity, or 401. The optional browser helper handles that response; provider tokens never leave Rust.

Examples use one-hour sessions, keep at most the newest 1,000 pending flows and allow 32 concurrent exchanges per process. Evicting the oldest flow instead of refusing raises the flood rate that blocks logins, but does not prevent it: about 1,000 anonymous logins during one user's provider round trip (roughly 8–33 per second) evict that user's flow. Rate-limit `/auth/login` per client at your proxy. Also add cleanup, multi-worker aggregate limits and an authorization transaction. `CU_IDENTITY_ONLY=1` demonstrates immediate provider logout with no local session; add your authorized identity-only business operation before that redirect. Closing a browser or going offline cannot guarantee provider logout.

Use `python tests/hosts.py` and `python tests/browser.py` for credential-free integration checks against the loopback fake. The host suite also launches production entry points to verify profile selection/overrides, every log level, sanitized startup failures and log correlation/redaction, without following provider redirects. Production entry points do not accept provider overrides. Real ClaveÚnica testing requires an authorized sandbox integration and is separate from these tests.

To check your own application's routes/store rather than these examples, use the [reusable smoke-test fixture interface](../tests/README.md). `python tests/smoke_check.py` demonstrates it with an independent Rust consumer, including a broken-store negative control.
