# Test your application's integration

Check your own ClaveÚnica integration with the same scenarios this repository uses. You write a small Python fixture that starts your application with an isolated database. The runner then logs in, races callbacks and injects failures against a simulated ClaveÚnica. Your routes, SDK client, authorization rules and sessions stay your own.

## Try the Rust example

Install the repository's Rust toolchain and Python 3.11 or later. Then, from the repository root, run:

```sh
python tests/smoke_check.py
```

The command builds a [separate Rust application](../examples/rust/examples/smoke_consumer.rs) and runs the CLI with its [fixture](fixtures/rust_app.py) from another directory. It needs neither Bun, Node.js nor the Python bindings.

This application uses its own routes, cookie names, metadata, sessions and audit table. It also checks that the suite catches real mistakes:

- A deliberately non-atomic store must fail the race scenario with two exchanges.
- Leaking logs, raw fixture errors and incomplete cleanup must fail.
- A normal build must refuse to start as a test application.

CI runs this command in its integration job.

To run only the regular scenarios after that build (POSIX shell):

```sh
CU_SMOKE_BINARY="$PWD/target/instrumented/debug/examples/smoke_consumer" \
  python tests/smoke.py --fixture tests/fixtures/rust_app.py
```

Each scenario prints `RUN smoke/<name>`, then `PASS` once its checks and cleanup succeed. A failure exits with an error code and a fixed label, without raw exception text.

- Use `--case race` to run one scenario; omit it to run them all.
- `--profile full` is the default.
- Run without Python's `-O` or `PYTHONOPTIMIZE`. The CLI stops when assertions are disabled.

## Start with a quick HTTP check

When you connect a new application, start with `--profile quick` and a `QuickFixture`. It checks anonymous access, login, the signed-in identity and logout, plus headers and logs. It reads **nothing** from your database, so it does not test one-time use, commit order, races or rollback. The full profile stays the default, so an existing fixture keeps its coverage.

```sh
CU_SMOKE_BINARY="$PWD/target/instrumented/debug/examples/smoke_consumer" \
  python tests/smoke.py --profile quick --fixture tests/fixtures/rust_app.py
```

The quick profile needs one worker, the route and cookie attributes, and four methods from the table below: `login`, `logout`, `session` and `logs`. The full profile adds two workers and every database and failure operation.

Every [standalone starter](../examples/README.md#export-a-standalone-starter) uses [`fixtures/quick_app.py`](fixtures/quick_app.py). Its `python tests/check.py` installs isolated test dependencies and runs the quick profile.

## Connect your own Rust application

1. **Add a test build.** Build your real host with its normal routes, store and sessions. Add a test branch enabled only at compile time:
   - The test branch calls `Client::for_testing(config, synthetic_secret, loopback_provider_origin, None)`.
   - The normal branch calls `Client::new(config, real_secret)`.
   - Both branches use the same handlers.

   Register `cfg(cu_test)` in your lint configuration. Build with `RUSTFLAGS="--cfg cu_test"` in its own `CARGO_TARGET_DIR`, and unset `CARGO_ENCODED_RUSTFLAGS` so it cannot override the flag. Keep this build out of production, and never add a production switch for the provider.
2. **Write your fixture.** Copy `fixtures/rust_app.py` into your tests. Replace its launcher, schema, requests, database reads and failure injection with your real integration. Avoid importing the example host or returning fixed successful results. `CU_SMOKE_BINARY` is a convention of this sample, not a runner requirement.
3. **Run the CLI** against your fixture, from any directory:

```sh
CU_SMOKE_BINARY=/absolute/path/to/your/instrumented-host \
  python /absolute/path/to/cu-sdk/tests/smoke.py \
  --fixture /absolute/path/to/your-app/tests/cu_fixture.py
```

Your fixture is trusted Python code that runs on your machine, not a sandbox. Use only synthetic credentials and disposable databases. The runner sends requests only to `http://127.0.0.1:<port>` and never follows redirects. Your fixture isolates any other services your application calls.

## Fixture contract

[`smoke.py`](smoke.py) defines the public types and signatures. Export `fixture(sandbox)` as a context manager that yields an object implementing `Fixture`. Import `Pending`, `Request` and `send` from `smoke`; the CLI provides that module, with no Python SDK needed.

`Sandbox` gives you a unique `directory`, `provider_origin`, `client_id` and `client_secret`. All values are synthetic.

### Start the workers

For the full profile, start **two separate workers** that share the isolated database, and wait until both are ready. The `workers(sandbox, command, environment=..., count=2, ready_path="/")` context manager does this for you:

- It assigns loopback ports and waits for an HTTP 200 on `ready_path`, with a time limit.
- It captures stdout and stderr, and stops every worker on exit, even after a partial start.
- `environment(origins)` returns your application's environment variables. Each process gets its own `PORT`, runs in `sandbox.directory` and inherits the calling environment.
- The object it yields has `origins` and `logs()`.

Use an absolute executable path, and clean inherited settings in your fixture when needed.

### Clean up

Close database and log handles on every exit, with or without the helper. The runner stops its provider and deletes the scenario directory after each run. It checks logs after the workers stop, so keep them readable until then. Your fixture cleans up anything outside that directory.

### Members

| Member | What your fixture provides |
| --- | --- |
| `origins` | Two different worker origins. Both workers use `origins[0]` as their configured origin. |
| `callback_path`, `success_path`, `logout_return_path` | Your registered test callback path, and the fixed paths after login and after ClaveÚnica logout. |
| `state_cookie`, `session_cookie` | Your cookie names. The runner checks the SDK flow cookie and that your session cookie is Secure and HttpOnly. Your session format and lifetime stay yours. |
| `login(context, allow=True)` | Sets your authorization rules for this synthetic context and returns a `Request` that starts the login. With `allow=False`, the identity ends up unauthorized. The application, not the fixture, saves the pending flow. |
| `logout(cookie, valid_csrf=True)` | Gets your real CSRF token through your public interface and returns the protected POST, with Cookie, Origin and body. With `False`, it sends an invalid token. The runner tests a wrong Origin separately. |
| `session(cookie, worker=0)` | Reads the session through that worker's HTTP interface. Returns `(canonical_run, context)`, or `None` when signed out. |
| `pending(key)` | Reads the pending flow with a fresh, separately committed query, including expired rows. Returns `Pending(record, context, expires_at)` or `None`. Decrypt it if you store it encrypted, but leave the SDK record unchanged. The provider thread can call it. |
| `session_count()` | Counts the sessions stored in this isolated database, not the cookies in responses. |
| `expire(key)` | Expires that pending flow in your real database, without waiting ten minutes. |
| `fail_commit(operation)` | A context manager that makes the next commit fail for `insert`, `take`, `session` (including your audit) or `logout`. Remove the failure on exit and check your rollback there. Use your real code, not mocked SDK calls or responses. |
| `logs()` | Returns the captured output of both workers, including shutdown. It is never empty. Return it unredacted, so the runner can detect leaks. |

`Request(path, method="GET", headers={}, body=None)` describes a request to a relative path. `send(origin, request)` makes one request with a time limit and returns `Response(status, headers, body)`. Headers keep every Set-Cookie value. There is no browser cookie jar: the suite checks HTTP and storage, not how a browser enforces Secure or SameSite.

## Scenarios

| Scenario | What it checks |
| --- | --- |
| `login_logout` | Unique state, saved flows, two identities finishing in reverse order, session rotation, invalid CSRF and Origin, durable logout and untouched unrelated sessions |
| `binding` | Look-alike cookies, and missing, wrong or repeated cookies and query fields, fail without consuming valid flows, clearing newer cookies or ending other sessions; valid callbacks still work afterward |
| `replay_expiry` | Reused and expired flows cannot exchange again or create another session |
| `race` | Concurrent callbacks on separate workers produce exactly one exchange, one UserInfo request and one session |
| `denial` | Provider denial, application rejection, a rejected code and an invalid identity consume the flow, create no session and log out of ClaveÚnica |
| `commits` | Failed commits on insert, take, session or logout send no success; a failed take keeps the flow, a failed logout keeps the session, and the next valid request works |

Every full scenario also checks, from a separate connection, that the flow was consumed before the first token call. It checks the provider requests, response headers and log redaction too.

Your fixture must report real results: a stubbed read cannot prove your database's behavior. The suite expects cookie-based hosts. They answer 303 on success and logout, 403 on binding or CSRF refusals, and 503 on storage failures. A different HTTP contract needs a change to the test kit, not translated responses.

This kit runs from a repository clone. It complements the [package tests](../README.md#desarrollo), the [browser tests for the example hosts](browser.py) and your own browser tests. It does not test browser navigation, your proxy or TLS setup, or platforms you did not run.

## Test against ClaveÚnica

Use a normal build, without test code, behind HTTPS, with an authorized ClaveÚnica integration and its registered addresses. In a real browser, test login, a denied person, logout and logging in again, and session invalidation.

Record the source revision, environment and results. Keep credentials, callback queries, cookies, RUNs and provider responses out of shared logs and recordings.

The runner has no live mode or credential option, so it never sends real credentials. A run with the simulated provider checks your integration, not ClaveÚnica itself.
