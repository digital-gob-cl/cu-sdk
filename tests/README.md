# Smoke-test your application's integration

The repository provides a reusable **HTTP/store fixture interface**, not just tests of its example hosts. A trusted Python fixture starts your application with an isolated real store, describes its routes/cookies, and supplies durable reads and deterministic commit failures. The runner reuses the synthetic ClaveÚnica provider; it does not replace your routes, SDK client, authorization or session implementation.

## Try the Rust consumer

With the repository's Rust toolchain/native build tools and Python 3.11+ installed, run from the repository root:

```sh
python tests/smoke_check.py
```

This builds the [independent Rust consumer](../examples/rust/examples/smoke_consumer.rs), copies its [fixture](fixtures/rust_app.py) to a separate consumer directory, and executes the CLI there. It needs neither Bun/Node nor Python bindings. The consumer uses different routes, cookie names, workspace metadata, sessions and an audit table from the reference host. Its deliberately non-atomic take is a negative control: the same race scenario must fail with two exchanges. Additional controls verify telemetry leak detection, sanitized fixture errors, cleanup and rejection of the test consumer by a normal build. CI runs this command in its integration job.

To run only the ordinary scenarios after that build (POSIX shell):

```sh
CU_SMOKE_BINARY="$PWD/target/instrumented/debug/examples/smoke_consumer" \
  python tests/smoke.py --fixture tests/fixtures/rust_app.py
```

Each scenario prints `RUN smoke/<name>` followed by `PASS` only after its checks and teardown succeed. Failures exit nonzero with a fixed check label, or a generic fixture error without raw exception content. `--case race` selects one scenario; omit it for the complete suite. `--profile full` is the default. Do not run with Python `-O` or `PYTHONOPTIMIZE`: the CLI rejects disabled assertions.

## Start with a quick HTTP check

Use `--profile quick` with a `QuickFixture` when wiring a new application. It exercises anonymous access, login, authenticated identity and logout against the synthetic provider and checks headers/telemetry, but calls **no durable probes**. It does not establish atomic consumption, commit ordering, races or rollback. Full remains the default so an existing fixture cannot silently lose coverage.

```sh
CU_SMOKE_BINARY="$PWD/target/instrumented/debug/examples/smoke_consumer" \
  python tests/smoke.py --profile quick --fixture tests/fixtures/rust_app.py
```

Quick needs the route/cookie attributes and `login`, `logout`, `session`, `logs` methods in the table below, with at least one worker; full additionally needs two independent workers and every durable/fault operation. [`fixtures/quick_app.py`](fixtures/quick_app.py) is the HTTP-only mapping used by all [standalone starters](../examples/README.md#export-a-standalone-starter). Their `python tests/check.py` builds/installs isolated instrumented dependencies and invokes quick automatically.

## Connect your own Rust application

1. Build your actual host with its normal route/store/session code and a **compile-time-only** test constructor branch. The test branch calls `Client::for_testing(config, synthetic_secret, loopback_provider_origin, None)`; the normal branch calls `Client::new(config, real_secret)`. Both use the same application handlers. Register `cfg(cu_test)` in your application's lint configuration. Build with `RUSTFLAGS="--cfg cu_test"` in a separate `CARGO_TARGET_DIR`; ensure `CARGO_ENCODED_RUSTFLAGS` is unset so it cannot override that flag. Never ship this build or add a production provider switch.
2. Copy `fixtures/rust_app.py` into your application's tests. Replace its launcher, schema, request builders, probes and fault injector with your real integration. Do not import the example-host implementation or return hard-coded successful observations. `CU_SMOKE_BINARY` is a convention of this sample fixture, not a requirement of the runner.
3. Run the repository's CLI against your fixture, from any directory:

```sh
CU_SMOKE_BINARY=/absolute/path/to/your/instrumented-host \
  python /absolute/path/to/cu-sdk/tests/smoke.py \
  --fixture /absolute/path/to/your-app/tests/cu_fixture.py
```

The fixture is ordinary trusted Python code executed locally, not a sandbox for untrusted plugins. Use only synthetic credentials and disposable stores. The runner sends requests only to explicit `http://127.0.0.1:<port>` origins and never follows redirects. It cannot stop an arbitrary fixture or application from contacting other services; isolate those dependencies in your fixture too.

## Fixture contract

The public types and signatures live in [`smoke.py`](smoke.py). Export `fixture(sandbox)` as a context manager yielding an object implementing `Fixture`. Import `Pending`, `Request` and `send` from `smoke`; the CLI supplies that module without installing a Python SDK. `Sandbox` supplies a unique `directory`, `provider_origin`, `client_id` and `client_secret`. They are synthetic, never copied from production credentials.

For full coverage start **two independent workers** sharing the isolated store; wait for readiness before yielding. The `workers(sandbox, command, environment=..., count=2, ready_path="/")` context manager handles loopback ports, bounded HTTP readiness (200), combined stdout/stderr capture and stop/wait cleanup, including partial startup. `environment(origins)` returns your application's environment overrides; each process gets its own `PORT`, runs in `sandbox.directory`, and inherits the calling environment. The yielded object has `origins` and `logs()`. Use an absolute executable path and sanitize/isolate inherited settings in your fixture as needed.

Whether using the helper or your own launcher, close database/log handles on every exit. The runner stops its provider and deletes the scenario directory on success or failure. Leave flushed logs readable until the directory is removed: telemetry is checked after worker shutdown. Resources outside that directory are the fixture's cleanup responsibility.

| Member | Required observation or operation |
| --- | --- |
| `origins` | Two distinct worker origins. Both workers use `origins[0]` as the configured application origin. |
| `callback_path`, `success_path`, `logout_return_path` | Your registered test callback path and fixed post-login/post-provider-logout paths. |
| `state_cookie`, `session_cookie` | Your cookie names. The runner enforces the SDK flow-cookie contract and Secure/HttpOnly session cookies, not your session encoding or lifetime. |
| `login(context, allow=True)` | Prepare your application's authorization policy for this synthetic context; return a `Request` starting login with that metadata. `allow=False` must make the eventual authenticated identity unauthorized. Do not insert a pending flow yourself. |
| `logout(cookie, valid_csrf=True)` | Obtain your actual CSRF token through your public application interface; return the protected POST request including Cookie, Origin and body. `False` supplies an invalid token. The runner separately tampers with Origin. |
| `session(cookie, worker=0)` | Read the session through that worker's public HTTP interface. Normalize its result to `(canonical_run, context)`, or `None` when unauthenticated. |
| `pending(key)` | Fresh, independently committed store read, including expired rows. Return `Pending(record, context, expires_at)` or `None`. Decrypt at rest if necessary, but never parse/change the SDK record. May be called from the provider thread. |
| `session_count()` | Count durable sessions in this isolated application store. Never infer it from response cookies. |
| `expire(key)` | Durably expire that pending row in your real store, without waiting ten minutes. |
| `fail_commit(operation)` | Context manager causing the next relevant transaction commit to fail: `insert`, `take`, `session` (including your audit transaction) or `logout`. Remove the fault on exit; check your business/audit rollback invariants there. No mocked SDK or success responses. |
| `logs()` | Return captured application/telemetry output from both workers, including shutdown output. It must be nonempty. Do not pre-redact this observation to make a leaking implementation pass. |

`Request(path, method="GET", headers={}, body=None)` describes a relative-path HTTP request. `send(origin, request)` makes one bounded request and returns `Response(status, headers, body)`; headers preserve multiple Set-Cookie values. No browser cookie jar is involved: this suite checks HTTP/storage semantics, not actual browser enforcement of Secure/SameSite.

## Scenarios and limits

- `login_logout`: unique state, durable insert, reversed callbacks for two different identities/contexts, session rotation, invalid CSRF/Origin, durable logout and unrelated-session preservation.
- `binding`: missing/wrong/duplicate cookies and duplicate query fields reject without consuming legitimate flows, clearing newer cookies or destroying unrelated sessions; valid callbacks still work afterward.
- `replay_expiry`: reused and expired flows cannot exchange again or create another session.
- `race`: callbacks hit separate workers concurrently; exactly one exchange, UserInfo request and session succeed.
- `denial`: provider denial, application rejection, rejected code and invalid identity consume the flow without a session and redirect through provider logout.
- `commits`: failed insert/take/session-audit/logout commits issue no success redirect/cookie; failed take preserves the flow, failed logout preserves the session, and subsequent valid operations recover.

Every full scenario checks committed consumption from a separate connection at the first token call, provider wire behavior, response headers and telemetry redaction. The consumer owns the fixture's truthfulness: a stubbed probe cannot prove your database semantics. This initial suite targets cookie-based hosts with 303 success/logout, 403 binding/CSRF refusal and 503 storage failure responses. Adapting it to a materially different HTTP contract requires an explicit test-kit decision, not translating failures into passing responses.

This repository-based kit is not a published emulator package. It complements the [installed SDK/package tests](../README.md#build-and-verify-without-provider-credentials), [reference-host browser tests](browser.py) and your application's own browser tests; passing it does not prove browser navigation, proxy/TLS configuration or a platform that was not executed.

## Real-provider acceptance remains separate

Use a normal, noninstrumented build behind HTTPS with an authorized ClaveÚnica integration and its registered callback/logout destinations. Exercise login, application denial, logout/re-login and session invalidation in your real browser. Record sanitized source revision, environment and pass/fail outcomes; do not capture credentials, callback queries, cookies, RUNs or provider bodies in shared logs/recordings.

The runner intentionally has no live-provider mode or credential option. Sending S256 does not establish that ClaveÚnica enforces PKCE: the [ADR's release gates](../docs/ADR.md#release-gates) require separately authorized correct/missing/wrong-verifier probes with fresh codes. No synthetic test result claims provider certification.
