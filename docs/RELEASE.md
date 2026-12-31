# Release guide

Every package shares one version. A release needs the maintainer's approval and must pass the [release gates](ADR.md#release-gates).

## Assemble a candidate

[CI](../.github/workflows/ci.yml) tests the seven native targets and then assembles the candidate. To assemble one by hand:

1. On each target, run `python tests/verify.py --release`. Keep **only** `js`, `wheels` and the `claveunica-asgi` wheel in `adapters`, all under `target/proof/prod`. Never ship `target/instrumented` or `target/proof/test`.
2. Collect the seven `.node` files and `index.d.ts` in `dist/native`, then run `python tools/package.py dist/native`. It creates `dist/npm` with the npm packages and their SHA-256 sums. It fails if `dist/npm` exists, a target is missing, a binary contains the test API or the loader names a package that is not published.
3. From a clean, reviewed commit, run `cargo package -p cu-common -p cu-sdk -p cu-axum` and `maturin sdist --manifest-path sdk-uniffi/Cargo.toml --out dist`. Build the `claveunica` alias with `pip wheel --no-deps ./adapters/alias --wheel-dir dist`.
4. Keep the commit ID, lockfiles, dependency licenses, CI logs and checksums. Check registry ownership and the release gates before you ask for approval.

## Publish

Publish dependencies first: `cu-common` before `cu-sdk` before `cu-axum`, native npm packages before `claveunica-server`, and `claveunica-sdk` before `claveunica-asgi` and the [`claveunica` alias](../adapters/alias/pyproject.toml).

If publication stops, upload only the missing files, and only if their checksums match the candidate. Never replace a published version. A faulty release needs a new version, and approval to deprecate or yank the old one.

### Keep the reserved names

`claveunica` on PyPI only installs `claveunica-sdk`, so nobody else can publish under the name that Python code imports. It belongs to the same organization as `claveunica-sdk`. Never delete or transfer it.

Versions 0.1.0 to 0.2.0 ask for native packages that this project does not build, and Bun downloads them when a project has no `node_modules`. The account that owns `claveunica-server` holds a `0.0.0-reserved` version of the names that Bun can request: `claveunica-server-` followed by `darwin-universal`, `win32-arm64-msvc`, `freebsd-x64`, `freebsd-arm64`, `android-arm64` and `wasm32-wasi`. Never unpublish or transfer them.

### Update the build tools

The release images check every tool against [`SHA256SUMS`](../tests/platforms/SHA256SUMS), and pip checks [`tools/requirements`](../tools/requirements). When you change a version, take the new sums from its publisher. The [dependency audit](../.github/workflows/audit.yml) runs every week and on each lockfile change.

### Publish from CI

[`release.yml`](../.github/workflows/release.yml) publishes every package.

**One-time setup**

1. In the GitHub repository, create the `release` environment under Settings → Environments. Add the maintainers as required reviewers and limit deployments to `v*` tags.
2. On PyPI, add a pending trusted publisher in the organization for `claveunica-sdk` and for `claveunica-asgi`: repository `digital-gob-cl/cu-sdk`, workflow `release.yml`, environment `release`. For `claveunica`, which already exists, add the same publisher in the project's settings.
3. On crates.io, configure trusted publishing for `cu-common`, `cu-sdk` and `cu-axum` with the same repository, workflow and environment. It needs an existing crate, so publish a new one by hand first.
4. On npm, configure trusted publishing in the same way for `claveunica-server`, `claveunica-web` and each name in `claveunica-server`'s `optionalDependencies`.
   - npm configures only existing packages. Publish a missing name by hand first, from the account that owns `claveunica-server`.
   - A new configuration expires after 2 days without a publish. Create it within 2 days of pushing the tag, and recreate it if it expires.

**Each release**

1. Update the version in every package and add its entry to [RELEASES.md](../RELEASES.md). Merge to `main`.
2. Tag the reviewed commit and push the tag: `git tag v<version> && git push origin v<version>`.
3. The workflow checks the versions, runs the full CI matrix and assembles the candidate.
4. Approve the three `release` jobs in GitHub.

If a job fails, rerun only that job. PyPI and npm skip files they already have, and npm stops if a published version differs from the candidate. crates.io refuses a version that already exists.
