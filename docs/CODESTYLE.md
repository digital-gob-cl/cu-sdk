# Code style

## Conventions

- **Rust:** edition 2024, default stable `rustfmt`, four-space indentation and normal Rust naming. Use `cargo fmt` rather than hand-maintaining wrapping or adding a custom formatter profile.
- **JavaScript:** two spaces, double-quoted strings, semicolons, `const` unless reassigned, camelCase functions/variables and uppercase constants. Use plain JavaScript for browser helpers.
- **HTML/CSS:** two spaces, double-quoted HTML attributes, semantic elements and one CSS declaration per line. Keep styles and scripts in their own files.
- **Python:** four spaces, snake_case functions/variables, uppercase constants and double-quoted strings.
- **Comments:** English, plain language describing the module's responsibility, behavior or a constraint that is not evident from the code. Preserve Spanish user-facing ClaveÚnica labels and accents.

Use each language's default formatter settings; Prettier and Ruff are pinned for the files listed under [Checks](#checks).

## SDK additions

- Use ESM for handwritten JavaScript/TypeScript packages and examples; Bun is the primary development runtime. Keep Bun-only APIs out of the shared Bun/Node binding package.
- Regenerate bindings and declarations from Rust; do not hand-edit or reformat generated output. Apply style rules to handwritten wrappers, examples and tests.
- Pin formatter/linter versions when adding each language's build tooling, and make its checks reproducible in CI. Keep generated and vendored files out of handwritten-code formatting.

## Checks

Run these gates from the repository root with the pinned toolchain and installed development tools:

```sh
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --all-targets --locked
npm run format:check
ruff check tests tools examples/python adapters
ruff format --check tests tools examples/python adapters
python tests/verify.py --release
python tests/hosts.py
python tests/smoke_check.py
python tests/starters.py
python tests/browser.py
python tests/packaging.py
```

Prettier 3.10.1 formats handwritten JavaScript/HTML/CSS; Ruff 0.15.7 checks/formats Python. Generated bindings and vendored assets are excluded. [Setup and test responsibilities](../README.md#build-and-verify-without-provider-credentials) describe the commands; the [ADR's acceptance cases](ADR.md#acceptance-cases) define their contract. A shared Rust change requires every affected binding; native platform claims also require the corresponding CI target to execute.

For documentation-only changes, check whitespace, Markdown fences, reference definitions and local links, and verify examples and technical claims against their sources. Document checks are not evidence of green SDK tests. Commit policy lives in [AGENTS.md](../AGENTS.md#commits).
