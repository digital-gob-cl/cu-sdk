# Release guide

Every owned package shares one version. Each release needs the maintainer's approval and passes the [release gates](ADR.md#release-gates). Record each version's contents in [RELEASES.md](../RELEASES.md) before tagging it.

## Assemble a candidate

[CI](../.github/workflows/ci.yml) requires seven native platform targets, including both Alpine architectures, and assembles a candidate only after their runtime tests pass.

1. Build/test each target with `python tests/verify.py --release`; retain **only** `target/proof/prod/js`, `prod/wheels` and the pure-Python `prod/adapters` wheels for release. Never ship `target/instrumented` or `target/proof/test`.
2. Collect the seven `.node` files and production `binding.cjs` / `index.d.ts` in `dist/native`. Run `python tools/package.py dist/native` to create the wrapper, native optional-dependency packages and browser tarball, with version checks and SHA-256 sums. A missing target fails assembly.
3. Run `cargo package --allow-dirty -p cu-common -p cu-sdk -p cu-axum` and `maturin sdist --manifest-path sdk-uniffi/Cargo.toml --out dist`. Release from a clean, reviewed revision; `--allow-dirty` permits local verification, not undocumented release changes. The package tests check new crate versions with local source patches before they reach crates.io.
4. Retain source revision, lockfiles, dependency licenses, CI logs and checksums. Confirm registry ownership and all release gates before requesting publication approval.

## Publish

Publish dependencies first: `cu-common` before `cu-sdk` before `cu-axum`, native npm packages before `claveunica-server`, and `claveunica-sdk` before `claveunica-asgi`. Upload only verified wheels/sdist. Registries are not transactional: if publication stops, resume only missing artifacts whose checksums match the reviewed candidate. Never replace a published version; a faulty partial release needs a new version and explicit deprecation/yank approval.

### Publish from CI

[`release.yml`](../.github/workflows/release.yml) publishes `cu-common`, `cu-sdk`, `cu-axum`, `claveunica-sdk` (seven wheels and the source distribution), `claveunica-asgi`, the seven native npm packages, `claveunica-server` and `claveunica-web`.

**One-time setup**

1. In the GitHub repository, create the `release` environment under Settings → Environments. Add the maintainers as required reviewers and limit deployments to `v*` tags.
2. On PyPI, add a pending trusted publisher in the organization for `claveunica-sdk` and for `claveunica-asgi`: repository `digital-gob-cl/cu-sdk`, workflow `release.yml`, environment `release`.
3. For the first crates.io release, add a `CARGO_REGISTRY_TOKEN` secret to the `release` environment, scoped to `publish-new` and `publish-update`. After `cu-common`, `cu-sdk` and `cu-axum` exist, configure trusted publishing for all three crates on crates.io (same repository, workflow and environment) and delete the secret.
4. On npm, configure trusted publishing (same repository, workflow and environment) for `claveunica-server`, `claveunica-web` and each name in `claveunica-server`'s `optionalDependencies`. npm configures only existing packages, so publish a missing name by hand first, from the account that owns `claveunica-server`. npm expires a new configuration that completes no publish within 2 days, so create these no more than 2 days before pushing the release tag; if one shows as expired, delete it and create it again.

**Each release**

1. Update the version in every package and add its entry to [RELEASES.md](../RELEASES.md). Merge to `main`.
2. Tag the reviewed commit and push the tag: `git tag v<version> && git push origin v<version>`.
3. The workflow checks that the tag matches every package version, runs the full CI matrix and assembles the candidate.
4. Approve the three `release` jobs in GitHub. Each registry then receives only the files CI tested.

A rerun finishes a partial PyPI or npm upload without replacing existing files; npm stops if a published version differs from the candidate. crates.io refuses a version that already exists, so rerun only the jobs that failed.
