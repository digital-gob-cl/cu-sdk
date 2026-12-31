# Errors and diagnostics

To add a login, start with the package guide for [Rust](../cu-sdk/README.md), [Python](../sdk-uniffi/README.md) or [Bun and Node.js](../sdk-js/README.md).

## Branch on categories, not messages

Rust uses `Error` variants. JavaScript exports the string enum `ErrorCode` and `isSdkError(unknown)`. Python exports `ErrorCode` with uppercase snake-case members, caught through `SdkError.Refused`. Synchronous and asynchronous calls use the same codes. An argument of the wrong type fails before the SDK runs. In JavaScript, that error names the types and never the value.

| Stable code | Host action |
| --- | --- |
| `InvalidConfiguration` | Fix the named field before you start the application. |
| `EntropyUnavailable` | Refuse the login. Check the operating system's random number source. |
| `InvalidState`, `InvalidCallback` | Reject without consuming another flow or forcing provider logout. |
| `ExpiredOrUsedFlow` | No session; navigate through provider logout before a fresh login. Do not replay the old callback. |
| `InvalidStoredLogin` | Reject; inspect storage/version/integration isolation and the workers' clocks (at most 60 seconds apart) without logging the record. |
| `AccessDenied` | No session; clear the consumed flow cookie and navigate through provider logout. |
| `InvalidClient` | Check the deployed credential pair and provider registration, never log them. |
| `CodeRejected` | No retry: the authorization code may already be consumed. Start a fresh login. |
| `ProviderRejected` | Unclassified token 4xx or UserInfo 4xx; no session. Hosts can log `provider_refused`; never retry the exchange. |
| `ProviderUnavailable` | Provider 5xx/network/deadline failure or unexpected redirect; no session, no automatic exchange retry. |
| `InvalidResponse`, `InvalidIdentity` | Reject the response; do not log its body or trust an unverified identity. |

For **all browser-bound completion failures**, follow the [logout outcome table](ADR.md#logout-is-a-hostbrowser-operation-not-a-backend-http-call). Canceling a call does not restore a consumed flow, and ClaveÚnica may still have received the request.

## Configuration details contain labels, not values

Configuration errors set `field` and `reason`. Rust exposes them as methods, Python and JavaScript as attributes. Field names use snake case in every language.

| Reason | Remedy |
| --- | --- |
| `Required` | Supply the named credential/URL. |
| `TooLong` | Check credential injection: client ID limit 1,024 bytes; secret limit 4,096 bytes. |
| `ControlCharacter` | Remove line breaks and other control characters from the credential, such as the newline at the end of a secret file. |
| `SurroundingSpace` | Remove the space or byte order mark (BOM) at the start or end of the credential. |
| `TooMany` | Configure at most eight logout destinations, including the default. |
| `InvalidUrl`, `NonCanonicalUrl` | Use the exact registered absolute URL, including its path. The SDK does not normalize it. |
| `ForbiddenUrlComponent` | Remove userinfo, query or fragment from the configured destination. |
| `HttpsRequired`, `LoopbackNotAllowed` | Use a registered, non-loopback HTTPS destination in every environment. |
| `OriginMismatch` | Keep every logout destination on the callback's origin. |
| `InvalidOrigin` | Supply only the HTTPS scheme, host and optional nonzero port. Omit the trailing slash. |
| `OutOfRange` | Use whole seconds. Set `flow_lifetime_seconds` to 600 through 1,800 or `provider_timeout_seconds` to 1 through 10. |
| `UnregisteredDestination` | Select an exact configured logout URL from server-side policy; do not forward a browser-supplied URL. |
| `InvalidCookieName` | Use an ASCII `__Host-` name, letters/digits/underscore/hyphen only, at most 64 bytes. |
| `InitializationFailed` | Check client/transport initialization in the deployed runtime. |

Do not log the configuration, request, provider response or identity. The example hosts add their own [startup errors](../examples/README.md#read-safe-structured-logs).
