# Release guide

Every owned package shares one version. Nothing is published until the maintainer approves that release; the [ADR](ADR.md#release-gates) lists the gates. Record each version's contents in [RELEASES.md](../RELEASES.md) before tagging it.

## Assemble a candidate

[CI](../.github/workflows/ci.yml) requires seven native platform targets, including both Alpine architectures, and assembles a candidate only after their runtime tests pass.

1. Build/test each target with `python tests/verify.py --release`; retain **only** `target/proof/prod/js`, `prod/wheels` and the pure-Python `prod/adapters` wheels for release. Never ship `target/instrumented` or `target/proof/test`.
2. Collect the seven `.node` files and production `binding.cjs` / `index.d.ts` in `dist/native`. Run `python tools/package.py dist/native` to create the wrapper, native optional-dependency packages and browser tarball, with version checks and SHA-256 sums. A missing target fails assembly.
3. Run `cargo package --allow-dirty -p cu-common -p cu-sdk -p cu-axum` and `maturin sdist --manifest-path sdk-uniffi/Cargo.toml --out dist`. Release from a clean, reviewed revision; `--allow-dirty` permits local verification, not undocumented release changes. The package tests validate unpublished Rust dependencies using local source patches.
4. Retain source revision, lockfiles, dependency licenses, CI logs and checksums. Confirm registry ownership and all release gates before requesting publication approval.

## Publish

Publish dependencies first: `cu-common` before `cu-sdk` before `cu-axum`, native npm packages before `claveunica-server`, and `claveunica-sdk` before `claveunica-asgi`. Upload only verified wheels/sdist. Registries are not transactional: if publication stops, resume only missing artifacts whose checksums match the reviewed candidate. Never replace a published version; a faulty partial release needs a new version and explicit deprecation/yank approval.

### crates.io

`cu-sdk` requires `cu-common` on crates.io; `cu-axum` is optional and can be published in a later release. The Rust crates contain no native prebuilds, so they do not wait for the npm/PyPI platform matrix.

1. Sign in to crates.io with the publishing account and verify its email. Create an API token with the `publish-new` and `publish-update` scopes, limited to the `cu-*` crates once they exist. Store it with `cargo login` or `CARGO_REGISTRY_TOKEN`, never in the repository.
2. From the clean release revision, run `cargo publish --dry-run -p cu-common -p cu-sdk`.
3. Run `cargo publish -p cu-common -p cu-sdk`. Cargo uploads them in dependency order and waits for each to appear in the index.
4. Check `cargo add cu-sdk@<version>` in a new project, then tag the revision `v<version>`.
