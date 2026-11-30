"""Run the exported starter's quick HTTP smoke using isolated test artifacts."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def run(command, **kwargs):
    subprocess.run(list(map(str, command)), cwd=ROOT, check=True, **kwargs)


def main():
    runtime = json.loads((ROOT / "starter.json").read_text())["runtime"]
    env = {
        key: value
        for key, value in os.environ.items()
        if key
        not in (
            "PYTHONPATH",
            "CU_PROFILES_FILE",
            "CU_ALLOWED_RUN",
            "CU_IDENTITY_ONLY",
            "CARGO_ENCODED_RUSTFLAGS",
            "RUSTFLAGS",
            "CU_TEST_PROVIDER",
        )
    }
    consumer = ROOT / "target/smoke-consumer"
    consumer.mkdir(parents=True, exist_ok=True)
    if runtime == "rust":
        build_env = {
            **env,
            "RUSTFLAGS": "--cfg cu_test",
            "CARGO_TARGET_DIR": str(ROOT / "target/instrumented"),
        }
        run(["cargo", "build", "-p", "cu-host-example"], env=build_env)
        command = [
            str(
                ROOT
                / "target/instrumented/debug"
                / ("cu-host-example.exe" if os.name == "nt" else "cu-host-example")
            )
        ]
    elif runtime == "python":
        run([sys.executable, "-m", "venv", consumer / "venv"])
        python = consumer / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        (wheel,) = (ROOT / "tests/packages").glob("claveunica_sdk-*.whl")
        (adapter,) = (ROOT / "packages").glob("claveunica_asgi-*.whl")
        run([python, "-m", "pip", "install", wheel, adapter, "uvicorn==0.34.3"])
        command = [str(python), str(ROOT / "tests/host.py")]
    else:
        for directory in ("examples/javascript", "web"):
            shutil.copytree(
                ROOT / directory,
                consumer / directory,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("node_modules", "package-lock.json", "bun.lock"),
            )
        for name in ("schema.sql", "example.css"):
            shutil.copy2(ROOT / "examples" / name, consumer / "examples" / name)
        (consumer / "tests").mkdir(exist_ok=True)
        shutil.copy2(ROOT / "tests/host.mjs", consumer / "tests/host.mjs")
        # No production dependencies are overwritten by a test installation.
        (consumer / "examples/javascript/package.json").write_text(
            '{"private":true,"type":"module"}\n'
        )
        packages = sorted((ROOT / "tests/packages").glob("*.tgz"))
        run(
            ["bun", "add", "--cwd", consumer / "examples/javascript", "--ignore-scripts", *packages]
            if runtime == "bun"
            else [
                "npm",
                "install",
                "--prefix",
                consumer / "examples/javascript",
                "--ignore-scripts",
                *packages,
            ]
        )
        command = [shutil.which(runtime), str(consumer / "tests/host.mjs")]
    env["CU_SMOKE_COMMAND"] = json.dumps(command)
    run(
        [
            sys.executable,
            ROOT / "tests/smoke.py",
            "--profile",
            "quick",
            "--fixture",
            ROOT / "tests/fixtures/quick_app.py",
        ],
        env=env,
    )


if __name__ == "__main__":
    main()
