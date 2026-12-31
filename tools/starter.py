"""Export one standalone developer starter from the tested hosts, never overwrite.

Candidates must be built with tests/verify.py first for Python/Bun/Node. Test-only
packages are kept under tests/packages, separate from production dependencies.
"""

import argparse
import json
from pathlib import Path
import re
import shutil

ROOT = Path(__file__).resolve().parents[1]


def copy(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def export(runtime, destination, candidates):
    # Never overwrite a developer's application, even when export was interrupted.
    destination.mkdir(parents=True, exist_ok=False)
    for name in (
        "LICENSE",
        "examples/schema.sql",
        "examples/example.css",
        "examples/profiles.example.json",
        "tools/doctor.py",
        "tests/smoke.py",
        "tests/provider.py",
        "tests/fixtures/provider.json",
        "tests/fixtures/quick_app.py",
    ):
        copy(ROOT / name, destination / name)
    copy(ROOT / "tools/starter_check.py", destination / "tests/check.py")
    shutil.copytree(
        ROOT / "web",
        destination / "web",
        ignore=shutil.ignore_patterns("node_modules", "package.json", "index.html", "README.md"),
    )
    (destination / "starter.json").write_text(json.dumps({"runtime": runtime}) + "\n")
    (destination / ".gitignore").write_text(
        "target/\nnode_modules/\n.venv/\n__pycache__/\n*.sqlite*\n.env\n"
    )
    # The image must not contain the test packages, the profile's database or its secrets.
    (destination / ".dockerignore").write_text(
        ".git\ntests/\ntarget/\n**/node_modules\n**/.venv\n**/__pycache__\n**/*.sqlite*\n**/.env\n"
    )
    if runtime == "rust":
        for crate in ("cu-common", "cu-sdk", "cu-axum", "examples/rust"):
            for name in ("Cargo.toml", "README.md"):
                if (ROOT / crate / name).exists():
                    copy(ROOT / crate / name, destination / crate / name)
            shutil.copytree(ROOT / crate / "src", destination / crate / "src")
        manifest = (ROOT / "Cargo.toml").read_text()
        manifest = re.sub(
            r"^members = .*",
            'members = ["cu-common", "cu-sdk", "cu-axum", "examples/rust"]',
            manifest,
            count=1,
            flags=re.MULTILINE,
        )
        (destination / "Cargo.toml").write_text(manifest)
        for name in ("Cargo.lock", "rust-toolchain.toml"):
            copy(ROOT / name, destination / name)
        install = "cargo build -p cu-host-example"
        start = "cargo run -p cu-host-example"
    elif runtime == "python":
        copy(ROOT / "examples/python/host.py", destination / "examples/python/host.py")
        copy(ROOT / "tests/host.py", destination / "tests/host.py")
        (adapter,) = (candidates / "prod/adapters").glob("*.whl")
        copy(adapter, destination / "packages" / adapter.name)
        wheels = []
        for kind, folder in (("prod", "packages"), ("test", "tests/packages")):
            (wheel,) = (candidates / kind / "wheels").glob("*.whl")
            copy(wheel, destination / folder / wheel.name)
            if kind == "prod":
                wheels.append("./packages/" + wheel.name)
        wheels += [
            "./packages/" + p.name for p in (destination / "packages").glob("claveunica_asgi-*.whl")
        ]
        (destination / "requirements.txt").write_text(
            "\n".join([*wheels, "uvicorn==0.34.3"]) + "\n"
        )
        install = "python -m venv .venv\n. .venv/bin/activate  # Windows: .venv\\Scripts\\activate\npython -m pip install -r requirements.txt"
        start = "python examples/python/host.py"
    else:
        for name in ("host.js", "bun.js", "node.js"):
            copy(ROOT / "examples/javascript" / name, destination / "examples/javascript" / name)
        copy(ROOT / "tests/host.mjs", destination / "tests/host.mjs")
        dependencies = {}
        for kind, folder in (("prod", "packages"), ("test", "tests/packages")):
            packages = sorted((candidates / kind).glob("claveunica-server*.tgz"))
            if len(packages) < 2:
                raise ValueError("Build native SDK candidates first")
            for package in packages:
                copy(package, destination / folder / package.name)
                if kind == "prod":
                    dependencies[package.name.removesuffix("-0.2.3.tgz")] = (
                        "file:../../packages/" + package.name
                    )
        (destination / "examples/javascript/package.json").write_text(
            json.dumps(
                {
                    "name": "cu-starter",
                    "private": True,
                    "type": "module",
                    "dependencies": dependencies,
                },
                indent=2,
            )
            + "\n"
        )
        if runtime == "bun":
            copy(ROOT / "bunfig.toml", destination / "bunfig.toml")
        install = (
            "bun install --cwd examples/javascript --ignore-scripts"
            if runtime == "bun"
            else "npm install --prefix examples/javascript --ignore-scripts"
        )
        start = f"{runtime} examples/javascript/{runtime}.js"
    (destination / "README.md").write_text(f"""# ClaveÚnica {runtime} starter

Start your ClaveÚnica integration from this tested example. It runs on its own, with no imports
from the SDK repository. Rust starters include the SDK source crates; the others include the
packages built for this platform.

- `packages/` holds the production dependencies.
- `tests/packages/` holds test-only code with a simulated provider. **Leave it out of every deployment.**
  The `.dockerignore` file already excludes it from Docker images.

Build your deployment image from the application, its assets and the production dependencies.

## Install

```sh
{install}
```

## Check your configuration, then start

1. Set `CU_PROFILE` to `development`, `qa` or `production`.
2. Point `CU_PROFILES_FILE` to your copy of `examples/profiles.example.json`.
3. Provide `CU_CLIENT_ID` and `CU_CLIENT_SECRET` through the environment or your secret store.
4. Register `APP_ORIGIN/auth/callback` and `APP_ORIGIN/` with ClaveÚnica, using HTTPS.

Process variables override the profile file.

```sh
python tools/doctor.py {runtime}
{start}
```

The configuration check opens no database or port and contacts no provider. It shows field, reason
and fix labels, never your values. It does not verify your credentials, registered addresses,
database or proxy.

Serve HTTPS from a trusted proxy, and keep callback addresses, cookies and bodies out of its logs.
The host writes JSON logs to stderr. Choose the level with `LOG_LEVEL`: `debug`, `info`,
`warn`, `error` or `off`.

## Test without credentials

```sh
python tests/check.py
```

The check installs an isolated test version of the application. It then tests login, the
signed-in page and logout against a simulated provider with real SQLite. It uses no real
credentials.

- **Requirements:** Python 3.11 or later, plus the Rust toolchain or your Bun or Node.js runtime.
- **Cleanup:** it removes test databases and workers; builds and test dependencies stay in `target/`.
- **Scope:** it does not test commit order, races between workers, rollback, browsers or the real
  ClaveÚnica. Use the SDK repository's full test suite and your own acceptance tests for those.

## What your application owns

- **Authorization:** the example accepts every person. Add your own rules before you deploy.
- **Hooks:** keep sessions, CSRF, memberships, audit records and committed store operations in your
  application's hooks. The adapter only handles HTTP.
- **One-time use:** delete each flow in one atomic operation. A read followed by a delete is not
  atomic. Keep flow records out of your logs.
- **Rate limits:** the example keeps the newest 1,000 pending flows. Rate-limit `/auth/login` per
  client at your proxy. Refuse paths with a backslash, and forward the path the proxy normalized.
""")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", choices=("rust", "python", "bun", "node"))
    parser.add_argument("destination", type=Path)
    parser.add_argument("--candidates", type=Path, default=ROOT / "target/proof")
    args = parser.parse_args()
    export(args.runtime, args.destination.resolve(), args.candidates.resolve())
    print("Starter exported. Follow its README; test packages must never deploy.")


if __name__ == "__main__":
    main()
