# API diagnostics and migration

Runnable package quickstarts: [Rust](../cu-sdk/README.md), [Python](../sdk-uniffi/README.md), [Bun/Node](../sdk-js/README.md). The [complete hosts and standalone starters](../examples/README.md) cover persistence, authorization, session transactions and browser navigation; a constructor snippet is not a complete login integration. Architecture and adapter boundaries remain in the single [ADR](ADR.md).

## Update unpublished consumers

- JavaScript replaces `new Client(id, secret, callback, logout, cookieName)` with `new Client({ clientId, clientSecret, redirectUri, postLogoutUri, cookieName })`. `cookieName` is optional. No positional overload remains.
- Python's credential keyword is now `client_secret`, not `secret`. Omit `cookie_name` to use the default; passing `None` still works. `SdkError.Refused.code` is now an `ErrorCode` enum; use `code_name` where existing logs need strings.
- Rust keeps `Client::new(Config, secret)` and the single-destination `Config::new` constructor. The configuration field is now `post_logout_uris: Vec<String>`; logout configuration diagnostics use the plural field name in every binding. Match `Error::InvalidConfiguration { field, reason }` instead of the previous unit variant. `Error::code()` retains the existing identifiers and adds `ProviderRejected`; update exhaustive matches.
- All bindings keep the staged login API, fixed provider endpoints, no automatic exchange retries, and no SDK-owned sessions.

## Branch on categories, not messages

Rust uses `Error` variants. JavaScript exports the string enum `ErrorCode` and `isSdkError(unknown)` for narrowing; Python exports `ErrorCode` with uppercase snake-case members, caught through `SdkError.Refused`. Synchronous and asynchronous SDK failures follow the same contract. Invalid language-level argument types can fail in the binding before the SDK runs; they are not provider failures.

| Stable code | Host action |
| --- | --- |
| `InvalidConfiguration` | Fix the indicated field/reason at startup; never retry unchanged settings. |
| `EntropyUnavailable` | Fail closed; investigate operating-system randomness. |
| `InvalidState`, `InvalidCallback` | Reject without consuming another flow or forcing provider logout. |
| `ExpiredOrUsedFlow` | Start a fresh login; do not replay the old callback. |
| `InvalidStoredLogin` | Reject; inspect storage/version/integration isolation without logging the record. |
| `AccessDenied` | No session; clear the consumed flow cookie and navigate through provider logout. |
| `InvalidClient` | Check the deployed credential pair and provider registration, never log them. |
| `CodeRejected` | No retry: the authorization code may already be consumed. Start a fresh login. |
| `ProviderRejected` | Unclassified token 4xx or UserInfo 4xx; no session. Hosts can log `provider_refused`; never retry the exchange. |
| `ProviderUnavailable` | Provider 5xx/network/deadline failure or unexpected redirect; no session, no automatic exchange retry. |
| `InvalidResponse`, `InvalidIdentity` | Reject the response; do not log its body or trust an unverified identity. |

For **all browser-bound completion failures**, follow the [logout outcome table](ADR.md#logout-is-a-hostbrowser-operation-not-a-backend-http-call), including local-storage failure behavior. Authentication never grants application membership on its own. A cancellation does not restore a consumed flow or establish that the provider never received a request.

## Configuration details contain labels, not values

`field` and `reason` are optional safe labels: Rust exposes accessors, Python and JavaScript expose error attributes. They are absent/null for nonconfiguration failures. Labels use the same snake-case field names across bindings, including JavaScript.

| Reason | Remedy |
| --- | --- |
| `Required` | Supply the named credential/URL. |
| `TooLong` | Check credential injection: client ID limit 1,024 bytes; secret limit 4,096 bytes. |
| `TooMany` | Configure at most eight logout destinations, including the default. |
| `InvalidUrl`, `NonCanonicalUrl` | Use the exact registered absolute URL, including its path and canonical authority; the SDK will not silently normalize it. |
| `ForbiddenUrlComponent` | Remove userinfo, query or fragment from the configured destination. |
| `HttpsRequired`, `LoopbackNotAllowed` | Use a registered, non-loopback HTTPS destination in every environment. |
| `OriginMismatch` | Keep every logout destination on the callback's origin. |
| `UnregisteredDestination` | Select an exact configured logout URL from server-side policy; do not forward a browser-supplied URL. |
| `InvalidCookieName` | Use an ASCII `__Host-` name, letters/digits/underscore/hyphen only, at most 64 bytes. |
| `InitializationFailed` | Check client/transport initialization in the deployed runtime. No underlying raw cause is exposed. |

Field names identify `client_id`, `client_secret`, `redirect_uri`, `post_logout_uris`, `cookie_name`, or initialization of `client`/`transport`. Neither SDK error display nor debug output contains the rejected value. Do not attach the original configuration, request, provider body, identity or arbitrary exception as log context. [Host startup diagnostics](../examples/README.md#read-safe-structured-logs) also distinguish invalid profile settings from unknown runtime/storage failures.
