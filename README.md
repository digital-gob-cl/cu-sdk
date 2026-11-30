# ClaveÚnica SDK

One Rust implementation for **Rust, Python, Bun and Node.js**, with plain HTML/CSS and optional browser JavaScript. Packages are implemented locally but **not published**; the seven-platform release matrix and real-provider certification are release gates, not implied by a successful local build. See the single [ADR](docs/ADR.md) for the security contract and outstanding provider questions.

| Consumer | Package | Entry point |
| --- | --- | --- |
| Rust | [`cu-sdk`](cu-sdk/README.md) (re-exports `cu-common`) | `cu_sdk::{Client, Config, Identity}` |
| Python | [`claveunica-sdk`](sdk-uniffi/README.md) | `from claveunica import Client` |
| Bun / Node / TypeScript | [`claveunica-server`](sdk-js/README.md) | `import { Client } from "claveunica-server"` |
| Browser | `claveunica-web` or copied static files | [Button and assets](web/README.md) |

The SDK generates state/PKCE, binds callbacks, exchanges the code and obtains the RUN from UserInfo. **Your backend must commit atomic flow consumption before `complete_login` / `completeLogin`.** It also owns authorization, local sessions and CSRF protection. Never return `server_record()` / `serverRecord()` to a browser. The [working SQLite examples](examples/README.md) show those responsibilities in each language.

Start with the package quickstarts above, then the complete host for your language. [Diagnostics and migration notes](docs/API.md) explain typed errors and the named constructor API; [environment profiles and safe logging](examples/README.md#select-an-environment) configure hosts without changing provider endpoints. Optional [Fetch](sdk-js/README.md#fetch-handlers-for-bun-and-node), [Axum](cu-axum/README.md) and [ASGI](adapters/asgi/README.md) handlers orchestrate HTTP while your application retains committed storage and session/policy hooks.

Export a [standalone starter](examples/README.md#export-a-standalone-starter) for your runtime, run its safe configuration doctor, then its credential-free quick smoke. For your own routes/store, the [fixture interface](tests/README.md) distinguishes quick HTTP checks from the full transaction/race contract; `python tests/smoke_check.py` demonstrates both with an independent Rust consumer.

## Build and verify without provider credentials

Use the pinned Rust toolchain, Python 3.11+, Bun 1.4.4, Node 22+, and maturin 1.11.5. Install Rust through rustup, then:

```sh
python -m pip install maturin==1.11.5 ruff==0.15.7
npm ci
npm ci --prefix sdk-js
python tests/verify.py --release
python tests/hosts.py
python tests/smoke_check.py
python tests/starters.py
python tests/packaging.py
```

`verify.py` builds production and separately instrumented test packages, installs wheels and npm tarballs into clean consumers, then runs the same contract under all four runtimes with no compiler on their `PATH`. It also runs the installed Fetch and ASGI consumers (`python tests/fetch.py` / `python tests/asgi.py` to rerun separately). Only the external provider is synthetic. `hosts.py` runs real HTTP routes and SQLite across independent workers, including commit failures. `starters.py` installs every export independently and tests doctor, smoke, broken-session detection and production/test separation. `packaging.py` checks package contents, typed consumers, browser guard, packaged Rust sources and a rebuilt Python sdist. Commands produce evidence under `target/proof/`; they do not publish or contact ClaveÚnica.

For the browser regression, install `agent-browser@0.38.1` and its Chromium (`agent-browser install --with-deps`), then run `python tests/browser.py` after `hosts.py`. It exercises keyboard login, reload, HttpOnly sessions and ordinary POST logout through every host. [All formatting/lint/test checks](docs/CODESTYLE.md#checks) are required before commits.

## Releases

[RELEASES.md](RELEASES.md) lists what each version contains; the [release guide](docs/RELEASE.md) describes how to assemble, verify and publish one.

## License and trademarks

Licensed under [Apache-2.0](LICENSE). Third-party browser assets keep their [own notices](web/README.md#asset-notices).

The license covers this code, not the ClaveÚnica name or logo (Apache-2.0 §6). Do not use them to name, brand or promote your product, service, fork or package, or to suggest endorsement by the Government of Chile. The only permitted use is the official login button that starts ClaveÚnica authentication, as the [button guide](https://wikiguias.digital.gob.cl/Manuales/Bot%C3%B3nCU) specifies.
