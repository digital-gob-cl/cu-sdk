"""Build the independent Rust consumer and prove the external-fixture CLI."""

import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile

from verify import ROOT, OUT, run
from smoke import Sandbox, ContractFailure, workers


def main():
    env = os.environ.copy()
    env.pop("CARGO_ENCODED_RUSTFLAGS", None)
    env.pop("CU_SMOKE_NONATOMIC_TAKE", None)
    env.pop("PYTHONOPTIMIZE", None)
    env["RUSTFLAGS"] = "--cfg cu_test"
    env["CARGO_TARGET_DIR"] = str(ROOT / "target/instrumented")
    run(
        ["cargo", "build", "--locked", "-p", "cu-host-example", "--example", "smoke_consumer"],
        env=env,
    )
    suffix = ".exe" if os.name == "nt" else ""
    env["CU_SMOKE_BINARY"] = str(
        ROOT / f"target/instrumented/debug/examples/smoke_consumer{suffix}"
    )
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="external-consumer-", dir=OUT) as directory:
        consumer = Path(directory)
        for partial in (False, True):
            origins = []

            def environment(addresses):
                origins.extend(addresses)
                return {"FAIL_PORT": addresses[-1].rsplit(":", 1)[1] if partial else "0"}

            try:
                with workers(
                    Sandbox(consumer, "http://127.0.0.1:1"),
                    [
                        sys.executable,
                        "-c",
                        "import os; from http.server import HTTPServer, SimpleHTTPRequestHandler; port = int(os.environ['PORT']); assert str(port) != os.environ['FAIL_PORT']; HTTPServer(('127.0.0.1', port), SimpleHTTPRequestHandler).serve_forever()",
                    ],
                    environment=environment,
                    count=2,
                ):
                    raise RuntimeError("fixture exit")
            except (RuntimeError, ContractFailure) as error:
                assert isinstance(error, ContractFailure if partial else RuntimeError)
            assert len(origins) == 2
            for origin in origins:
                with socket.socket() as sock:
                    assert sock.connect_ex(("127.0.0.1", int(origin.rsplit(":", 1)[1]))) != 0
        print("PASS workers: partial startup and fixture-exception cleanup", flush=True)
        fixture = consumer / "my_app_fixture.py"
        shutil.copy2(ROOT / "tests/fixtures/rust_app.py", fixture)
        command = [sys.executable, str(ROOT / "tests/smoke.py"), "--fixture", str(fixture)]
        # No repository imports or CWD in the consumer; only the documented smoke API.
        run(command, cwd=consumer, env=env)
        result = subprocess.run(
            [*command, "--case", "race"],
            cwd=consumer,
            env={**env, "CU_SMOKE_NONATOMIC_TAKE": "1"},
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 1 and "unexpected token exchange count" in result.stderr
        print("PASS smoke negative control: non-atomic take rejected", flush=True)
        for amendment, case, label in (
            (
                'RustApp.logs = lambda self: "SYNTHETIC_SECRET_SENTINEL_DO_NOT_LOG"',
                "race",
                "sensitive data in application telemetry",
            ),
            (
                'RustApp.pending = lambda *args: (_ for _ in ()).throw(RuntimeError("PRIVATE_ERROR_SENTINEL"))',
                "race",
                "fixture or contract failed",
            ),
        ):
            fixture.write_text(
                (ROOT / "tests/fixtures/rust_app.py").read_text() + "\n" + amendment + "\n"
            )
            result = subprocess.run(
                [*command, "--case", case],
                cwd=consumer,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert result.returncode == 1 and label in result.stderr
            assert "SENTINEL" not in result.stdout + result.stderr
        print(
            "PASS smoke failures: leaked telemetry rejected; fixture errors sanitized", flush=True
        )
        # The quick profile must not invoke the deliberately broken durable probe above.
        run([*command, "--profile", "quick"], cwd=consumer, env=env)
        result = subprocess.run(
            [sys.executable, "-O", *command[1:]],
            cwd=consumer,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == 2 and "omit -O" in result.stderr
    assert not list((OUT / "smoke").glob("consumer-*")), "smoke work directories leaked"
    # Normal builds cannot start the test-only consumer, even with provider variables.
    env.pop("RUSTFLAGS")
    env["CARGO_TARGET_DIR"] = str(ROOT / "target")
    run(
        ["cargo", "build", "--locked", "-p", "cu-host-example", "--example", "smoke_consumer"],
        env=env,
    )
    result = subprocess.run(
        [str(ROOT / f"target/debug/examples/smoke_consumer{suffix}")],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 1 and "separately instrumented test build" in result.stderr
    print(
        "PASS smoke isolation: production entry point refused; temporary stores removed", flush=True
    )


if __name__ == "__main__":
    main()
