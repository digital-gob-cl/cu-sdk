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
                    dependencies[package.name.removesuffix("-0.1.0.tgz")] = (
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
        install = (
            "bun install --cwd examples/javascript --ignore-scripts"
            if runtime == "bun"
            else "npm install --prefix examples/javascript --ignore-scripts"
        )
        start = f"{runtime} examples/javascript/{runtime}.js"
    (destination / "README.md").write_text(f"""# ClaveÚnica {runtime} starter

Standalone snapshot of the tested example. No imports or absolute paths into the SDK checkout.
The SDK is not published yet: Rust uses vendored source crates; other runtimes use local candidates.
`packages/` contains production dependencies. **`tests/packages/` is instrumented test-only code: never deploy it.**
Select only the application, assets and production dependencies when building a deployment image.

## Install

```sh
{install}
```

## Check configuration, then start

Set `CU_PROFILE=development|qa|production`, `CU_PROFILES_FILE` to your copy of
`examples/profiles.example.json`, and inject `CU_CLIENT_ID`/`CU_CLIENT_SECRET`
through the process environment or secret store. Process settings override profiles.
Register the exact HTTPS `APP_ORIGIN/auth/callback` and logout destination `APP_ORIGIN/`.

```sh
python tools/doctor.py {runtime}
{start}
```

Doctor opens no database/listener and makes no provider call; it cannot certify credentials,
registered URLs, database connectivity or your reverse proxy. Output contains labels/remedies only.
Terminate HTTPS at your trusted proxy; keep callback URLs, cookies and bodies out of access logs.
Hosts emit safe structured JSON on stderr at `LOG_LEVEL=debug|info|warn|error|off`.

## Credential-free integration smoke

```sh
python tests/check.py
```

This builds/installs an isolated test consumer and runs login, authenticated access and logout
against the synthetic provider with real SQLite. It uses no real credentials. Python 3.11+ is
required by the runner; Rust needs its pinned toolchain, and Bun/Node need their supported runtime.
Test stores/workers are disposed; cached builds and isolated test dependencies remain in `target/`.
It does not prove commit ordering, multi-worker races, rollback, browser enforcement or real-provider behavior.
Use the SDK repository's full fixture suite and your browser/provider acceptance checks for those claims.

## Application ownership

Replace the example's allow-all authorization before deployment. Keep your sessions, CSRF,
memberships, business audit and committed store operations in the application hooks.
Do not implement take as GET then DELETE or log sensitive records. The adapter owns only HTTP orchestration.
The example keeps only the newest 1,000 pending flows; rate-limit `/auth/login` per client at your
proxy, or an anonymous flood can evict real users' logins.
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
