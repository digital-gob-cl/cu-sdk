# Backend examples

Run a complete ClaveÚnica login in Rust, Python, Bun or Node.js. All four hosts share a real SQLite database, the same browser routes and the [same schema](schema.sql).

The examples show how to integrate the SDK. They accept any authenticated RUN, so **add your own authorization rules before you deploy**. In the Rust host, `CU_ALLOWED_RUN` shows where that decision goes. Read [how the SDK and your application share the work](../docs/ADR.md#the-sdk-owns-the-protocol-the-host-owns-durable-state-and-sessions).

| Language | HTTP adapter |
| --- | --- |
| Bun and Node.js | [Fetch handlers](../sdk-js/README.md#fetch-handlers-for-bun-and-node) |
| Python | [ASGI handlers](../adapters/asgi/README.md) |
| Rust | [Axum handlers](../cu-axum/README.md) |

The adapters handle the ClaveÚnica routes. Each host keeps its SQL transactions, authorization, session and CSRF cookies, and origin checks. You can also call the SDK directly, without an adapter.

## Export a standalone starter

From a repository clone, build the packages with `python tests/verify.py`. Then export a starter into a new directory:

```sh
python tools/starter.py bun ../my-cu-app
# Also accepts rust, python or node; --candidates selects another package directory.
```

The starter includes its own installation steps, host, assets, sample profile, configuration check and quick test (`python tests/check.py`). It imports nothing from the repository. Rust starters include the SDK source crates; the others include the packages built for your platform.

- **Deploy only production dependencies.** `tests/packages` and `target/instrumented` contain the simulated provider; leave them out of every deployment.
- **Replace the authorization rules** before you deploy.
- The export never overwrites an existing directory.

## Run a host

Install the host's dependencies:

- **Python:** `python -m pip install -r examples/python/requirements.txt`
- **Bun and Node.js:** `bun install --cwd examples/javascript`

To use your own build instead, run `python tests/verify.py`. It writes the wheels and tarballs to `target/proof/prod/`.

Provide `CU_CLIENT_ID` and `CU_CLIENT_SECRET` through your process manager or secret store, never in committed files. Profiles do **not** select credentials, so set the matching pair for each deployment. Only the backend sees the secret.

### Select an environment

Choose an environment with `CU_PROFILE=development|qa|production`. The default is `development`.

1. Copy [profiles.example.json](profiles.example.json).
2. Replace the sample origins with your registered origins.
3. Point `CU_PROFILES_FILE` to your copy.

It accepts these values, none of them secret:

| Field | Default | Meaning |
| --- | --- | --- |
| `APP_ORIGIN` | Required | Your registered HTTPS origin, without trailing slash, path, credentials, query or fragment. Register its `/auth/callback` address and `/` as the logout destination. |
| `CU_DATABASE` | `<profile>.sqlite` | A writable SQLite file. Workers of one application share it; each environment has its own. Relative paths start from the working directory. For several machines, use a transactional database service. |
| `PORT` | `3000` | The internal loopback port, from `1` to `65535`. Serve HTTPS from a trusted reverse proxy. |
| `LOG_LEVEL` | `info` | `debug`, `info`, `warn`, `error` or `off`. |

- **Keep the database readable only by the service account.** It holds RUNs and names. The hosts create it that way on Linux and macOS, but never change an existing file: run `chmod 600` on a database created before 0.2.2 and on its `-wal` and `-shm` files. On Windows, use a directory that only the service account can open.
- Process variables override the profile file. An empty variable counts as an invalid value.
- Without `CU_PROFILES_FILE`, set the same variables directly.
- A missing or malformed file, an unknown profile or field, or an invalid value stops the host at startup.
- Profiles reject credentials and provider addresses. Every profile uses the same ClaveÚnica addresses, TLS and cookie protections.

```sh
export CU_PROFILES_FILE="$HOME/.config/cu-sdk/profiles.json"
export CU_PROFILE=qa
```

From the repository root, start one host. There, [bunfig.toml](../bunfig.toml) stops Bun from downloading packages you did not install:

```sh
bun examples/javascript/bun.js
node examples/javascript/node.js
python examples/python/host.py
cargo run -p cu-host-example
```

To switch environments, change `CU_PROFILE`, set that deployment's credentials and restart.

The Node.js host uses `node:sqlite`, which needs Node.js 22.13 or later. The Python host runs on Uvicorn and sends each SQLite transaction to a thread, with access logs off. Create SDK clients after your server starts its worker processes. A canceled database thread can still commit its transaction.

## Diagnose configuration without starting the host

After you install the dependencies (for Rust, also run `cargo build -p cu-host-example`), run:

```sh
python tools/doctor.py bun
# rust | python | node; --project points at a standalone starter.
```

Use the Python environment where the SDK is installed. The check runs the host's `--check-config` mode with its real SDK package. It validates profiles, variable precedence, addresses, credentials and the cookie name.

It prints safe JSON with a field, reason and fix for each problem, and exits with an error code on failure. It opens no database or port and contacts no provider. It **does not** verify your credentials, registered addresses, database or proxy. Check those with your own acceptance tests.

## Read safe structured logs

Each request gets a new random ID in the `X-Request-ID` response header. The host ignores incoming request IDs. The matching JSON line on stderr contains `timestamp_ms` (UTC Unix milliseconds), `level`, `event`, `environment`, `request_id`, `status`, `code` and `duration_ms`.

| Event | Meaning |
| --- | --- |
| `cu.login.started` | The host saved a flow and redirected to ClaveÚnica |
| `cu.login.succeeded` | The person logged in; identity-only success means authorization passed without a local session |
| `cu.login.failed` | The login stopped |
| `cu.logout.succeeded` | The host ended the local session |
| `cu.logout.failed` | The logout stopped |
| `http.request` | Other page, session or asset requests, at `debug` level |

Successful logins and logouts log at `info`, refusals at `warn` and 5xx failures at `error`.

SDK failures keep their [stable error code](../docs/API.md#branch-on-categories-not-messages). The hosts add `AuthorizationDenied`, `Busy` for capacity limits, `RequestRejected` and `HostUnavailable` for storage failures. A failed database commit always logs as a failure.

Startup failures always log `cu.host.failed` and exit with an error code, even with `LOG_LEVEL=off`. Invalid settings use `InvalidHostConfiguration` with a field and a reason:

- `CU_PROFILE`: `UnknownProfile`
- `CU_PROFILES_FILE`: `Unreadable` or `InvalidProfileFile`
- `APP_ORIGIN`: `Required` or `InvalidOrigin`
- `CU_DATABASE`: `Required`
- `PORT`: `InvalidPort`
- `LOG_LEVEL`: `InvalidLogLevel`

SDK configuration errors keep their own labels, such as `client_secret` and `Required`. Other startup failures use `StartupFailed`. Logs never include file paths, file contents or rejected values.

Collect stderr with your process manager, or save it locally and filter it with `jq`:

```sh
bun examples/javascript/bun.js 2>cu-host.log
# In another terminal:
jq 'select(.level == "warn" or .level == "error")' cu-host.log
```

Even at `debug`, logs exclude URLs, query strings, headers, bodies, cookies, codes, state, verifiers, tokens, identities, SQL and raw exceptions. Apply the same care to your proxy logs and external telemetry.

## What the host demonstrates

- `/auth/login` commits the pending flow, then sets the HttpOnly state cookie and redirects the whole page to ClaveÚnica.
- `/auth/callback` validates the raw query and cookie, deletes and **commits** the pending record, then calls the SDK. A denied or failed login logs out of ClaveÚnica. A callback from another browser gets 403 and changes nothing.
- `/` shows the official login button without scripts, or a signed-in page with the escaped name and a protected logout form. Its `same-origin` referrer policy keeps the Origin header on logout; login routes use `no-referrer`.
- `/auth/logout` checks the exact origin and the session's CSRF token, and commits the session deletion. Then it redirects to ClaveÚnica's logout with a 303. A failed commit shows an error instead of logging out.
- `/`, `/auth/login` and the logout button close ClaveÚnica first when the browser sends a session cookie but the session has ended. Otherwise, the next person on a shared computer would enter as the previous one. The logout button then checks only the exact origin, because no local session is left. This also closes ClaveÚnica for a person still using it on another site.
- `/auth/session` returns the host's identity, or 401. The optional browser helper reads it. Provider tokens never leave Rust.

### Limits in the examples

- Sessions last one hour, and their cookie lasts a day. After that day, or when the person logged in at another site, the host cannot tell that ClaveÚnica is still open.
- Each process keeps up to 1,000 pending flows, replacing the oldest, and handles 32 exchanges at once.
- About 1,000 anonymous logins during one person's round trip to ClaveÚnica (roughly 8 to 33 per second) replace that person's flow. [Rate-limit logins at your proxy](#rate-limit-logins).
- Add cleanup, limits across workers and your authorization transaction before production.

`CU_IDENTITY_ONLY=1` shows a login that logs out of ClaveÚnica right away, without a local session. Add your identity-only business operation before that redirect. Closing the browser or going offline cannot end the ClaveÚnica session.

### Rate-limit logins

The proxy must limit the same path the application routes. Bun reads `\` as `/` and does not expose the original path, so refuse backslashes and forward the path nginx normalized:

```nginx
# In http:
limit_req_zone $binary_remote_addr zone=login:1m rate=5r/s;
# In your existing server:
if ($uri ~ "\\\\") { return 400; }
client_max_body_size 1k;
location /auth/login { limit_req zone=login burst=5 nodelay; proxy_pass http://127.0.0.1:3000/auth/login; }
location / { proxy_pass http://127.0.0.1:3000/; }
```

- **Keep the final path in both `proxy_pass` lines.** Without it, nginx forwards the path as the client wrote it, and Node.js or Bun may read another spelling as `/auth/login`.
- **Keep the body limit.** The hosts answer without reading large bodies. With several hosts behind it, nginx counts those closed connections as failures and answers 502 to other people. The limit covers the whole server. Raise it only in the locations that receive larger bodies.
- A limit per client does not stop an attacker with many addresses.

### Do not share the domain with untrusted sites

A site on a sibling subdomain can set cookies for the parent domain. It cannot replace a `__Host-` cookie, but a few large ones make nginx, Node.js or Bun refuse every request with 400 or 431. Do not host third-party content on sibling subdomains.

### Keep callback addresses out of proxy logs

The callback address carries the authorization code. By default nginx logs it, so log only the path. Set this for the whole server, because an error page or the icon request also logs the address:

```nginx
# In http:
log_format path '$remote_addr - [$time_local] "$request_method $uri $server_protocol" $status $body_bytes_sent';
# In your existing server, in place of its access_log and error_log:
access_log /var/log/nginx/access.log path;
error_log /var/log/nginx/error.log crit;
```

`error.log` then omits failed connections to the host, but the 502 stays in `access.log`. If the host listens on a Unix socket, use `alert` instead of `crit`.

## Test the hosts

Run `python tests/hosts.py` and `python tests/browser.py` to test the hosts against a local simulated provider, without credentials. The host tests also start the production entry points to check profiles, log levels, startup failures and log redaction. To test with the real ClaveÚnica, use an authorized sandbox integration.

To test your own application's routes and store, use the [test fixture interface](../tests/README.md). `python tests/smoke_check.py` runs it against a separate Rust application.
