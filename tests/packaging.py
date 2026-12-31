"""Verify packaged Rust sources and rebuild/install the Python source distribution."""

import os
import json
import re
from email import message_from_string
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import zipfile

from verify import OUT, ROOT, exercise, run
from provider import CLIENT_ID, SECRET


def snippets(document, language):
    blocks = re.findall(rf"```{language}\n(.*?)\n```", document, re.DOTALL)
    assert blocks, f"Missing {language} quickstart"
    return "\n\n".join(blocks) + "\n"


def main():
    version = "0.2.3"
    javascript = OUT / "prod/consumer/node"
    shutil.copy2(ROOT / "tests/consumer.ts", javascript / "consumer.ts")
    js_readme = (javascript / "node_modules/claveunica-server/README.md").read_text()
    assert js_readme == (ROOT / "sdk-js/README.md").read_text()
    (javascript / "fetch-quickstart.ts").write_text(snippets(js_readme, "typescript"))
    run(
        [
            "node",
            ROOT / "node_modules/typescript/bin/tsc",
            "--noEmit",
            "--strict",
            "--module",
            "nodenext",
            "--target",
            "es2022",
            "consumer.ts",
            "fetch-quickstart.ts",
        ],
        cwd=javascript,
    )
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.update(CU_CLIENT_ID=CLIENT_ID, CU_CLIENT_SECRET=SECRET)
    (javascript / "quickstart.mjs").write_text(snippets(js_readme, "javascript"))
    for runtime in ("bun", "node"):
        run([runtime, "quickstart.mjs"], cwd=javascript, env=env)
    (native,) = (javascript / "node_modules").glob("claveunica-server-*")
    moved = javascript / "missing-native"
    shutil.move(native, moved)
    try:
        for runtime in ("node", "bun"):
            result = subprocess.run(
                [runtime, "--eval", "import('claveunica-server')"],
                cwd=javascript,
                capture_output=True,
                text=True,
            )
            assert result.returncode != 0 and "native binding" in result.stderr, (
                "missing prebuild must fail, not compile or download"
            )
    finally:
        shutil.move(moved, native)
    manifest = native / "package.json"
    original = manifest.read_text()
    unsupported = "Object.defineProperty(process, 'platform', { value: 'freebsd' });"
    try:
        for setup, content, expected in (
            ("", original.replace(version, "0.0.1"), "found 0.0.1"),
            (unsupported, original, "no native binding for freebsd-"),
        ):
            manifest.write_text(content)
            for runtime in ("node", "bun"):
                result = subprocess.run(
                    [runtime, "--eval", setup + "import('claveunica-server')"],
                    cwd=javascript,
                    capture_output=True,
                    text=True,
                )
                assert result.returncode != 0 and expected in result.stderr, result.stderr
    finally:
        manifest.write_text(original)
    (javascript / "browser-entry.js").write_text(
        'import "claveunica-server";\nimport "claveunica-server/fetch";\n'
    )
    run(
        [
            "bun",
            "build",
            "--target",
            "browser",
            "browser-entry.js",
            "--outfile",
            "browser-bundle.js",
        ],
        cwd=javascript,
    )
    bundle = (javascript / "browser-bundle.js").read_text()
    assert "backend-only" in bundle and ".node" not in bundle
    result = subprocess.run(
        ["node", "browser-bundle.js"], cwd=javascript, capture_output=True, text=True
    )
    assert result.returncode != 0 and "backend-only" in result.stderr
    run(["npm", "pack", "--ignore-scripts", "--pack-destination", OUT], cwd=ROOT / "web")
    with tarfile.open(OUT / f"claveunica-web-{version}.tgz") as archive:
        for name in (
            "claveunica.css",
            "claveunica.js",
            "index.html",
            "assets/cu-blanco.svg",
            "assets/roboto-latin-wght-normal.woff2",
            "assets/roboto-LICENSE.txt",
            "assets/gob-cl-LICENSE.txt",
        ):
            assert (
                archive.extractfile("package/" + name).read() == (ROOT / "web" / name).read_bytes()
            )
    print(
        "PASS npm: installed TypeScript API, missing, mismatched and unsupported prebuild rejection, browser guard, static assets and notices",
        flush=True,
    )
    mismatch = OUT / "mismatched-python"
    if mismatch.exists():
        shutil.rmtree(mismatch)
    with zipfile.ZipFile(next((OUT / "prod/wheels").glob("*.whl"))) as wheel:
        assert "claveunica/py.typed" in wheel.namelist()
        assert (
            wheel.read("claveunica/__init__.py")
            == (ROOT / "sdk-uniffi/python/claveunica/__init__.py").read_bytes()
        )
        metadata = next(name for name in wheel.namelist() if name.endswith(".dist-info/METADATA"))
        python_readme = message_from_string(wheel.read(metadata).decode("utf-8")).get_payload()
        assert python_readme.strip("\n") == (ROOT / "sdk-uniffi/README.md").read_text().strip("\n")
        wheel.extractall(mismatch)
    python = (
        OUT / "prod/consumer/venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    )
    python_consumer = OUT / "prod/consumer"
    (python_consumer / "quickstart.py").write_text(snippets(python_readme, "python"))
    run([python, "quickstart.py"], cwd=python_consumer, env=env)
    shutil.copy2(ROOT / "tests/consumer_types.py", python_consumer / "consumer_types.py")
    pyright = ["node", ROOT / "node_modules/pyright/index.js", "--pythonpath", python]
    run([*pyright, "consumer_types.py"], cwd=python_consumer, env=env)
    (python_consumer / "invalid_types.py").write_text(
        (python_consumer / "consumer_types.py")
        .read_text()
        .replace('client_secret="synthetic-secret"', "client_secret=42")
    )
    result = subprocess.run(
        [*map(str, pyright), "--outputjson", "invalid_types.py"],
        cwd=python_consumer,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    diagnostics = json.loads(result.stdout)["generalDiagnostics"]
    assert len(diagnostics) == 1 and diagnostics[0]["rule"] == "reportArgumentType", diagnostics
    print(
        "PASS installed quickstarts: Python, Bun, Node; Python annotations reject wrong credential type",
        flush=True,
    )
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env["PATH"] = ""
    run([python, "-B", "-c", "import claveunica"], cwd=mismatch, env=env)
    with zipfile.ZipFile(next((OUT / "test/wheels").glob("*.whl"))) as wheel:
        binding = "claveunica/claveunica/claveunica.py"
        (mismatch / binding).write_bytes(wheel.read(binding))
    result = subprocess.run(
        [python, "-B", "-c", "import claveunica"],
        cwd=mismatch,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0 and "for_testing" in result.stderr, (
        "mismatched generated bindings must not load a library with missing exports"
    )
    print("PASS Python: matching package imports; mismatched binding/library rejected", flush=True)
    (adapter_wheel,) = (OUT / "prod/adapters").glob("*.whl")
    with zipfile.ZipFile(adapter_wheel) as archive:
        assert "claveunica_asgi/py.typed" in archive.namelist()
        assert (
            archive.read("claveunica_asgi/__init__.py")
            == (ROOT / "adapters/asgi/claveunica_asgi/__init__.py").read_bytes()
        )
        license_path = next(name for name in archive.namelist() if name.endswith("/LICENSE"))
        assert archive.read(license_path) == (ROOT / "LICENSE").read_bytes()
        assert not any(name.endswith((".so", ".dll", ".dylib")) for name in archive.namelist())
    run(
        [python, "-c", "from claveunica_asgi import Handlers, FlowStore, LoginResult"],
        cwd=python_consumer,
        env=env,
    )
    print(
        "PASS ASGI wheel: installed public API, typing marker, license, no duplicate native library",
        flush=True,
    )
    sources = ROOT / "target/package"
    run(["cargo", "package", "--allow-dirty", "-p", "cu-common"])
    # Cargo treats registry versions as immutable, including its temporary package registry.
    # Verify against the freshly packaged dependency, not a cached earlier candidate.
    run(
        [
            "cargo",
            "package",
            "--allow-dirty",
            "-p",
            "cu-sdk",
            "--config",
            f'patch.crates-io.cu-common.path="{(sources / f"cu-common-{version}").as_posix()}"',
        ]
    )
    run(
        [
            "cargo",
            "package",
            "--allow-dirty",
            "-p",
            "cu-axum",
            "--config",
            f'patch.crates-io.cu-common.path="{(sources / f"cu-common-{version}").as_posix()}"',
            "--config",
            f'patch.crates-io.cu-sdk.path="{(sources / f"cu-sdk-{version}").as_posix()}"',
        ]
    )
    consumer = OUT / "packaged-rust"
    (consumer / "src").mkdir(parents=True, exist_ok=True)
    manifest = f'''[package]
name = "installed-cu-consumer"
version = "0.0.0"
edition = "2024"
[workspace]
[dependencies]
cu-sdk = "={version}"
tokio = {{ version = "1", features = ["rt-multi-thread", "macros"] }}
serde_json = "1"
[patch.crates-io]
cu-sdk = {{ path = "{(sources / f"cu-sdk-{version}").as_posix()}" }}
cu-common = {{ path = "{(sources / f"cu-common-{version}").as_posix()}" }}
'''
    (consumer / "Cargo.toml").write_text(manifest)
    shutil.copy2(
        sources / f"cu-sdk-{version}/examples/contract_driver.rs", consumer / "src/main.rs"
    )
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(ROOT / "target/packaged-consumer")
    run(["cargo", "build", "--manifest-path", consumer / "Cargo.toml"], env=env)
    suffix = ".exe" if os.name == "nt" else ""
    shutil.copy2(
        Path(env["CARGO_TARGET_DIR"]) / f"debug/installed-cu-consumer{suffix}",
        OUT / f"prod/rust-consumer{suffix}",
    )
    print("PASS packaged Rust:", exercise("prod", "rust"), flush=True)
    (consumer / "src/main.rs").write_text(
        snippets((sources / f"cu-sdk-{version}/README.md").read_text(), "rust")
    )
    run(
        ["cargo", "run", "--manifest-path", consumer / "Cargo.toml"],
        env={**env, "CU_CLIENT_ID": CLIENT_ID, "CU_CLIENT_SECRET": SECRET},
    )
    print("PASS packaged Rust quickstart", flush=True)
    run(["maturin", "sdist", "--manifest-path", "sdk-uniffi/Cargo.toml", "--out", OUT / "sdist"])
    run([sys.executable, "-m", "venv", OUT / "sdist/venv"])
    python = OUT / "sdist/venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    env["CARGO_TARGET_DIR"] = str(ROOT / "target/sdist-build")
    # Normalized sdist timestamps can leave both debug bindgen and the release library stale.
    for profile in ("dev", "release"):
        run(
            [
                "cargo",
                "clean",
                "--profile",
                profile,
                "--target-dir",
                env["CARGO_TARGET_DIR"],
                "-p",
                "cu-common",
                "-p",
                "cu-sdk",
                "-p",
                "cu-sdk-uniffi",
            ]
        )
    run(
        [
            python,
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            OUT / f"sdist/claveunica_sdk-{version}.tar.gz",
            "--wheel-dir",
            OUT / "sdist/wheels",
        ],
        env=env,
    )
    (wheel,) = (OUT / "sdist/wheels").glob("*.whl")
    with zipfile.ZipFile(wheel) as rebuilt:
        assert "claveunica/py.typed" in rebuilt.namelist()
        assert (
            rebuilt.read("claveunica/__init__.py")
            == (ROOT / "sdk-uniffi/python/claveunica/__init__.py").read_bytes()
        )
        metadata = next(name for name in rebuilt.namelist() if name.endswith(".dist-info/METADATA"))
        assert (
            message_from_string(rebuilt.read(metadata).decode("utf-8")).get_payload()
            == python_readme
        )
    installed = (
        OUT / "prod/consumer/venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    )
    run([installed, "-m", "pip", "install", "--no-index", "--force-reinstall", wheel])
    print("PASS Python source distribution:", exercise("prod", "python"), flush=True)


if __name__ == "__main__":
    main()
