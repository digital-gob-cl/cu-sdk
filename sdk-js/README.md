# claveunica-server

[![npm](https://img.shields.io/npm/v/claveunica-server.svg)](https://www.npmjs.com/package/claveunica-server)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/digital-gob-cl/cu-sdk/blob/main/LICENSE)

Add ClaveÚnica login to your Bun or Node.js backend. The package runs the same Rust code as [`cu-sdk`](https://crates.io/crates/cu-sdk) and [`claveunica-sdk`](https://pypi.org/project/claveunica-sdk/). It includes TypeScript types.

## Installation

```sh
bun add claveunica-server
# or
npm install claveunica-server
```

You need Bun 1.4.4 or later, or Node.js 22 or later. The package includes binaries for these platforms, so you need no Rust compiler:

- Linux with glibc 2.28 or later, x64 and ARM64
- Alpine Linux with musl 1.2 or later, x64 and ARM64
- macOS, x64 and ARM64
- Windows, x64

Other platforms are not supported.

**Install before you start.** When a project has no `node_modules`, Bun downloads the packages from the registry at startup and runs them. Start production with `bun --no-install`, or add this to your `bunfig.toml`:

```toml
[install]
auto = "disable"
```

## Quickstart

Read `CU_CLIENT_ID` and `CU_CLIENT_SECRET` from your secret store. Use the exact HTTPS addresses you registered with ClaveÚnica.

```javascript
import { Client } from "claveunica-server";

const client = new Client({
  clientId: process.env.CU_CLIENT_ID ?? "",
  clientSecret: process.env.CU_CLIENT_SECRET ?? "",
  redirectUri: "https://example.gob.cl/auth/callback",
  postLogoutUri: "https://example.gob.cl/",
  additionalPostLogoutUris: [
    "https://example.gob.cl/auth/failed",
    "https://example.gob.cl/auth/denied",
  ],
});
const login = client.beginLogin();
// Commit login.serverRecord(), keyed by login.storageKey(), with login.expiresAt().
// Only after commit: send login.setCookie() and redirect to login.authorizationUrl().
```

- **Cookie name:** the default is `__Host-cu_state`. Give each integration on the same origin its own `__Host-` name.
- **Expiry:** `expiresAt()` returns Unix **seconds**, not JavaScript milliseconds.
- **Server record:** it holds the PKCE verifier. Keep it in protected server storage, out of JSON responses, browser storage and logs.

### Choose a logout destination

`additionalPostLogoutUris` is optional. Together with `postLogoutUri`, list up to eight exact HTTPS addresses on the callback's origin, without user info, query or fragment.

- `client.logoutUrl()` uses `postLogoutUri`.
- `client.logoutUrlTo("https://example.gob.cl/auth/denied")` uses another listed address.

Choose the destination in your server code, never from request parameters. An unlisted address throws `InvalidConfiguration`. The Fetch handlers always use `postLogoutUri`.

## Finish a login

1. Call `client.bindCallbackFromCookies(rawQuery, cookieHeader)` before you touch storage. Pass the original query without `?`, with any repeated parameters, and the raw `Cookie` header: `request.headers.get("cookie")`, or `req.headers.cookie` in Node.js and Express. Read your session cookie with `readCookie(cookieHeader, "__Host-session")`.
2. Delete the unexpired record at `callback.storageKey()` in one atomic operation, and **commit** the deletion. If the record is missing or the commit is uncertain, stop.
3. Call `await client.completeLogin(callback, serverRecord)`. The SDK returns `run`, `nombres`, `apellidos`, and `passwordUpdateRequired`.
4. Check `identity.passwordUpdateRequired` before granting access. Apply your authorization rules to `identity.run` and create a session.
5. Clear the flow cookie with `client.clearCookie()`.

TypeScript accepts `Identity` objects without `passwordUpdateRequired` so existing mocks still work. The SDK always returns a boolean. Only JSON `true` in UserInfo sets the flag.

The callback handle works once. After a failed code exchange, start a new login.

To log out, commit the session invalidation, then redirect the browser to `client.logoutUrl()`. The browser must visit that address; a backend `fetch` does not end the ClaveÚnica session.

See the [complete Bun and Node.js host with SQLite](https://github.com/digital-gob-cl/cu-sdk/blob/main/examples/javascript/host.js) for failure, denial, expiry and CSRF handling.

## Handle errors

```javascript
import { ErrorCode, isSdkError } from "claveunica-server";

try {
  client.bindCallbackFromCookies("", null);
} catch (error) {
  if (!isSdkError(error)) throw error;
  if (error.code === ErrorCode.InvalidState) {
    // Reject without consuming a flow or forcing logout.
  }
}
```

`isSdkError` narrows `unknown` to `SdkError`. Thrown errors and rejected Promises use the same codes. Configuration errors name the field and the reason, such as `client_secret` and `Required`. Other errors leave both empty.

- `ErrorCode.ProviderRejected` means ClaveÚnica refused the request with a 4xx status, such as UserInfo 401.
- `ErrorCode.ProviderUnavailable` covers 5xx responses, network failures and timeouts.

Branch on codes, not messages. Errors never include the provider's response. Log codes, not configuration objects or identities. Read the [errors and diagnostics guide](https://github.com/digital-gob-cl/cu-sdk/blob/main/docs/API.md) for each fix.

## Fetch handlers for Bun and Node

`claveunica-server/fetch` handles the login, callback and logout routes. Your application keeps its database, authorization rules, session cookies and CSRF protection. Mount the handlers and keep the raw callback query:

```typescript
import { createFetchHandlers, type FetchOptions } from "claveunica-server/fetch";

export function authRoutes<Context>(options: FetchOptions<Context>) {
  const auth = createFetchHandlers(options);
  return (request: Request) => {
    switch (new URL(request.url).pathname) {
      case "/auth/login": return auth.login(request);
      case "/auth/callback": return auth.callback(request);
      case "/auth/logout": return auth.logout(request);
      default: return new Response("Not found", { status: 404 });
    }
  };
}
```

Pass the returned function to `Bun.serve({ fetch })`, or use the Node.js HTTP bridge from the example host. A bridge must keep **every** `response.headers.getSetCookie()` value as its own header, route on the same path your proxy sees, and close connections whose body it did not read. Mount `callback` at your exact registered address.

The handlers accept GET for login and callback, and POST for logout. They run on Bun and Node.js 22 or later, not on edge runtimes or in the browser.

### Options

| Option | What your application does |
| --- | --- |
| `client` | Passes your reusable `Client`. The handlers use its flow-cookie name. |
| `store.insert(flow, request)` | Saves `flow.key`, the sensitive `flow.record` and `flow.expiresAt` (Unix seconds) without overwriting, plus any context. Resolves `true` **after commit**, `false` when full or in conflict, and throws on storage failure. |
| `store.take(key, now)` | Deletes and returns `{ record, context }` in one atomic operation, only if unexpired, and resolves **after commit**. Returns `null` when unavailable. A read followed by a delete is not atomic. |
| `onAuthenticated(identity, request, context)` | Authorizes the person and commits your session and audit transaction. Returns `{ kind: "session", cookies: [...] }`, `{ kind: "identity-only" }` or `{ kind: "denied" }`. A session redirects to `/`; the other outcomes log out of ClaveÚnica. Cookies are complete Set-Cookie values for your session. |
| `onLogout(request)` | Checks the exact origin and your CSRF token, then commits the invalidation. Stops reading the body at a limit you set, because `request.text()` loads all of it first. Returns `{ kind: "logged-out", cookies: [...] }` or `{ kind: "rejected", status: 403 }` (413 for oversized input). Throws when the commit fails or is uncertain. |
| `maxConcurrentCallbacks` | Sets how many callbacks one instance handles at once. Extra callbacks get 503 and keep their flow. Set global rate limits, quotas and cleanup separately. |

The context comes from the browser that **started** the login. Check the session in `request` before you change an existing account, and never read the context from the login URL.

### Responses

- A missing, mismatched or repeated flow cookie, or a malformed callback, returns 403 and leaves other flows untouched.
- A login that another site loads as an image, script or frame returns 403.
- A failure in your store or hooks returns 503, without cookies or redirects.
- Provider errors and expired flows follow the [logout outcomes](https://github.com/digital-gob-cl/cu-sdk/blob/main/docs/ADR.md#logout-is-a-hostbrowser-operation-not-a-backend-http-call).

The handlers never retry a callback or create sessions on their own.

### Logging

`onEvent(event)` is optional. It receives a read-only event with `timestamp_ms`, `level`, `event`, `request_id`, `status`, `code` and `duration_ms`. Each request gets a new ID.

The handlers ignore errors in your logger and do not wait for it. Use a nonblocking sink, and keep audit records in `onAuthenticated` and `onLogout`.

## Browser and environments

For the login button, use the [`claveunica-web`](https://www.npmjs.com/package/claveunica-web) package. Importing this package in a browser fails on purpose.

`new Client(options)` connects to production by default. Set only the options you need:

| Option | Default | Example |
| --- | --- | --- |
| `providerOrigin` | `https://accounts.claveunica.gob.cl` | `"https://accounts.example.gob.cl"` |
| `flowLifetimeSeconds` | `600` | `1800` allows 30 minutes for login, including a second factor. |
| `providerTimeoutSeconds` | `10` | `2` limits each token and UserInfo request to two seconds. |

The provider receives your client secret. Read its HTTPS origin from trusted server configuration, never from a request. Omit the path and trailing slash. The SDK keeps the same endpoint paths and TLS checks.

Use whole seconds: 600 to 1,800 for the flow and 1 to 10 per request. Upgrade every worker before enabling longer flows. The lifetime applies only to new logins. Store each record until its original `login.expiresAt()`. The cookie expires later and does not extend the flow.

The SDK reads no environment variables and installs no logger. See the [environment profiles and safe logs](https://github.com/digital-gob-cl/cu-sdk/blob/main/examples/README.md) in the examples.
