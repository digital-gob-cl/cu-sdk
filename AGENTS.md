# AGENTS.md

- [docs/ADR.md](docs/ADR.md): architecture, scope and open decisions. Read the record before changing what it decides; a change of decision updates its record.
- [docs/CODESTYLE.md](docs/CODESTYLE.md): conventions, SDK additions and checks.

## SDK boundaries

- Implement ClaveÚnica behavior once in Rust. Python and Bun/Node bindings adapt the public SDK API; they do not implement a second authentication flow.
- Keep persistence, authorization and application sessions in the host. The SDK's atomic-store contract and browser/server boundary are defined in the ADR.
- Treat Bun as the primary JavaScript runtime and Node.js as a required compatibility target. Browser HTML/JavaScript uses the host backend; client secrets, PKCE verifiers and provider tokens stay server-side.

## Tests

- Prefer integration tests through the public interface: Rust APIs, installed Python/Bun/Node packages, host HTTP routes with a real store, and the browser. Add a `#[cfg(test)]` unit test only when the behavior cannot be reached that way.
- Use the ADR's acceptance cases for authentication and cross-language behavior. Exercise shared-contract changes through every affected binding.

## Performance

- Optimize only against a benchmark: measure the same workload before and after, at a stated scale, and report both numbers.

## Docs

- Less is more. Add a line only when it adds something the code and the other docs do not say, and say each thing in one place: link to it instead of repeating it.
- Keep architectural decisions in the single `docs/ADR.md`, not parallel decision records.

## Commits

- Agents are welcome; commits use the main user's Git identity for both author and committer. Confirm that identity rather than falling back to an agent account or inventing a name/email.
- Omit attribution metadata: no agent authors, `Co-authored-by`, `Amp-Thread-ID`, generated-by signatures or other trailers. Preserve legally required source/license notices; this rule concerns commit attribution. Dependabot is the exception: its pull requests keep its own author and trailers.
- Make each commit atomic: one independently reviewable change with its tests and necessary documentation. Separate behavior-preserving extraction/refactoring from behavior changes.
- Keep messages extremely concise and searchable: an imperative subject naming the behavior or component, such as `Reject replayed ClaveÚnica callbacks`. Add a short body only when the reason is not clear from the change.
- Commit only when the exact tree passes all required formatting, lint and test checks. Do not commit a known-red intermediate state, skip/weaken checks to get green, or call missing/skipped suites passing. Follow the documentation-only checks in CODESTYLE when no code changes.
