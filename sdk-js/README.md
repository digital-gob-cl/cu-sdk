# claveunica-server · Bun and Node.js

Server-only ClaveÚnica authentication using the same Rust implementation as `cu-sdk` and `claveunica-sdk`. Bun 1.4.4+ is preferred; Node 22+ uses the same API. TypeScript declarations ship with the package. Async completion returns a Promise and does not block the host event loop.

Packages are not yet published. Install the candidate wrapper and matching native tarball together: `bun add /path/to/claveunica-server-0.1.0.tgz /path/to/claveunica-server-<platform>-0.1.0.tgz` (or `npm install` for Node). Native targets: Linux glibc 2.28+ and Alpine/musl 1.2+ (x64/ARM64), macOS (x64/ARM64), Windows x64. Installation requires no Rust compiler. Missing native support fails rather than compiling or downloading code at runtime.

## Quickstart

Supply `CU_CLIENT_ID` and `CU_CLIENT_SECRET` from your backend's secret store. Replace both example URLs with your exact registered HTTPS destinations. This snippet checks configuration and creates a pending flow; it does not log in a person or contact the provider.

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

`cookieName` defaults to `__Host-cu_state`. Give integrations on the same origin distinct `__Host-` cookie names. Expiry values are Unix **seconds**, not JavaScript milliseconds. Pending records contain a verifier: never return them as JSON, put them in browser storage or log them.

`additionalPostLogoutUris` is optional; omission keeps the existing single destination. The default plus additions must contain at most eight exact, same-origin HTTPS URLs without userinfo/query/fragment. `client.logoutUrl()` keeps the default; `client.logoutUrlTo("https://example.gob.cl/auth/denied")` selects an allowlisted URL or throws a safe configuration error. Choose the outcome server-side, never from request parameters; optional Fetch handlers still use the default destination.

## Finish a login in your host

1. `const callback = client.bindCallback(rawQuery, stateCookie)` validates browser binding before storage access. Pass the original query without `?`, preserving duplicate parameters; do not reconstruct it from an object.
2. Atomically take the unexpired record at `callback.storageKey()` from your durable store and **commit** deletion. Fail closed if missing or commit is uncertain.
3. `const identity = await client.completeLogin(callback, serverRecord)` returns `run`, `nombres`, `apellidos`, never provider tokens. Callback handles are single-use, including concurrent calls; never retry an exchange.
4. Authorize the RUN and create/rotate the application's session, then clear the flow cookie using `client.clearCookie()`.

The [working Bun/Node SQLite host](https://github.com/digital-gob-cl/cu-sdk/blob/main/examples/javascript/host.js) includes the required failure, denial, expiry and CSRF paths. For logout, commit local session invalidation before navigating the browser to `client.logoutUrl()`; fetching it on the backend does not sign the browser out.

## Typed errors

```javascript
import { ErrorCode, isSdkError } from "claveunica-server";

try {
  client.bindCallback("", "");
} catch (error) {
  if (!isSdkError(error)) throw error;
  if (error.code === ErrorCode.InvalidState) {
    // Reject without consuming a flow or forcing logout.
  }
}
```

The type guard narrows `unknown` to `SdkError`. Both synchronous throws and Promise rejections use the same codes. Configuration errors include fixed `field`/`reason` labels, e.g. `client_secret` / `Required`; other errors have null details. Never branch on messages or dump arbitrary errors, configuration objects or identities. [Error handling and configuration diagnostics](https://github.com/digital-gob-cl/cu-sdk/blob/main/docs/API.md) list remedies.

`ErrorCode.ProviderRejected` identifies an otherwise-unclassified token 4xx or a UserInfo 4xx such as 401, distinct from `ProviderUnavailable`. Neither error contains the provider's response body or status text.

## Fetch handlers for Bun and Node

The optional `claveunica-server/fetch` entry point orchestrates the staged SDK. It does not own your database, authorization, session cookies or CSRF policy. The complete SQLite host above uses it. Supply the application hooks below; this mounting example preserves the raw callback query and keeps unknown routes outside authentication:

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

Pass the returned function to `Bun.serve({ fetch })`, or use the example's Node HTTP bridge. A bridge must preserve **every** `response.headers.getSetCookie()` value, not combine cookies into one header. Mount `callback` at the client's exact registered URI. The handler methods enforce GET/GET/POST; they do not mount routes or derive origins from proxy headers. Node 22+ and the same tested Bun/native targets as the base package apply; this is not an edge-runtime or browser adapter.

`FetchOptions<Context>` requires:

| Option | Application contract |
| --- | --- |
| `client` | Your reusable Rust-backed `Client`, with the configuration above. The adapter respects its custom flow-cookie name. |
| `store.insert(flow, request)` | Insert `flow.key`, sensitive `flow.record` and Unix-seconds `flow.expiresAt` without overwriting; store any host context alongside them. Resolve `true` **after commit**, `false` for capacity/conflict, or throw on storage failure. |
| `store.take(key, now)` | Atomically delete and return `{ record, context }` only if unexpired, resolving **after commit**; return `null` if unavailable. Never implement GET followed by DELETE. |
| `onAuthenticated(identity, request, context)` | Authorize, then commit your session/business/audit transaction. Return `{ kind: "session", cookies: [...] }`, `{ kind: "identity-only" }`, or `{ kind: "denied" }`. Session success redirects to `/`; the other outcomes visit provider logout. Cookies are complete Set-Cookie values for your application's session, never the SDK flow cookie. |
| `onLogout(request)` | Validate exact configured Origin and your session CSRF token, then commit invalidation. Return `{ kind: "logged-out", cookies: [...] }` or `{ kind: "rejected", status: 403 }` (413 for oversized input). Throw on uncertain/failed commit; the adapter will not redirect or clear cookies. |
| `maxConcurrentCallbacks` | Positive integer limiting outstanding callback operations per instance, including host hooks. Choose aggregate rate limits, store quotas and cleanup separately. Saturated callbacks return 503 without consuming their flow. |

Optional `onEvent(event)` receives an immutable safe event with `timestamp_ms`, `level`, `event`, `request_id`, `status`, `code` and `duration_ms`. Add environment/filtering in your own logger. IDs are freshly generated, not accepted from incoming headers. Logging is best effort: synchronous throws/rejected promises are discarded and asynchronous sinks are not awaited. Use a nonblocking sink; transactional audit belongs in `onAuthenticated`/`onLogout`, not telemetry.

Missing/mismatched/duplicate flow cookies or malformed callbacks return 403 without clearing another flow. Store or application-hook exceptions return sanitized 503 responses without cookies or redirects; provider errors/expiry follow the existing browser-bound logout policy. See the [ADR outcome table](https://github.com/digital-gob-cl/cu-sdk/blob/main/docs/ADR.md#logout-is-a-hostbrowser-operation-not-a-backend-http-call). No callback retries or automatic session creation are added.

Consumer checks: `python tests/verify.py --release` includes installed Fetch consumers on Bun and Node; `python tests/fetch.py` reruns just that suite after packages have been built/installed. It uses a test-only provider and real SQLite, not real ClaveÚnica authentication. `tests/hosts.py` and `tests/browser.py` additionally exercise the example HTTP bridges and browser flow.

This replaces the unpublished positional constructor; update to the named object shown above. Use the separate `claveunica-web` assets in HTML. Browser imports of this server package fail explicitly. [Environment profiles and safe logs](https://github.com/digital-gob-cl/cu-sdk/blob/main/examples/README.md) are host responsibilities; the SDK reads no environment or global logger and keeps provider endpoints fixed.
