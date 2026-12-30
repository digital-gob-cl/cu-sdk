"""Install independent starters, run their smoke command and prove safe doctor output."""

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile

from provider import CLIENT_ID, SECRET
from verify import OUT, ROOT, run


def doctor(runtime, directory, python, env, *, passed, field=None):
    result = subprocess.run(
        [str(python), str(directory / "tools/doctor.py"), runtime],
        cwd=directory,
        env=env,
        capture_output=True,
        text=True,
        timeout=25,
    )
    assert result.returncode == (0 if passed else 1), result.stdout
    output = result.stdout + result.stderr
    assert SECRET not in output and "SENTINEL" not in output and CLIENT_ID not in output
    data = json.loads(result.stdout)
    assert data["status"] == ("passed" if passed else "failed")
    if field:
        assert data["field"] == field and data["remedy"]
    return data


def exercise(runtime, directory):
    run([sys.executable, ROOT / "tools/starter.py", runtime, directory])
    base = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("CU_")
        and key not in ("PYTHONPATH", "RUSTFLAGS", "CARGO_TARGET_DIR", "CARGO_ENCODED_RUSTFLAGS")
    }
    python = Path(sys.executable)
    if runtime == "rust":
        run(["cargo", "build", "-p", "cu-host-example"], cwd=directory, env=base)
    elif runtime == "python":
        run([sys.executable, "-m", "venv", directory / ".venv"])
        python = directory / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        assert (
            doctor(runtime, directory, python, base, passed=False)["code"]
            == "RuntimeOrPackageUnavailable"
        )
        run([python, "-m", "pip", "install", "-r", "requirements.txt"], cwd=directory, env=base)
    else:
        if runtime == "bun":
            # Bun must not download the missing package and run it. It only tries outside this
            # repository, where no parent directory has a node_modules.
            with tempfile.TemporaryDirectory() as outside:
                project = Path(outside) / "application"
                shutil.copytree(directory, project)
                assert (
                    doctor(runtime, project, python, base, passed=False)["code"]
                    == "RuntimeOrPackageUnavailable"
                )
        run(
            ["bun", "install", "--cwd", "examples/javascript", "--ignore-scripts"]
            if runtime == "bun"
            else ["npm", "install", "--prefix", "examples/javascript", "--ignore-scripts"],
            cwd=directory,
            env=base,
        )
    # A diagnostic must succeed without opening a database or binding its configured port.
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        profile = directory / "profiles.json"
        profile.write_text(
            json.dumps(
                {
                    "qa": {
                        "APP_ORIGIN": "https://wrong.example.gob.cl",
                        "CU_DATABASE": str(directory / "MISSING_DIR_SENTINEL/db.sqlite"),
                        "PORT": str(occupied.getsockname()[1]),
                    }
                }
            )
        )
        env = {
            **base,
            "CU_PROFILE": "qa",
            "CU_PROFILES_FILE": str(profile),
            "APP_ORIGIN": "https://qa.example.gob.cl",
            "CU_CLIENT_ID": CLIENT_ID,
            "CU_CLIENT_SECRET": SECRET,
            "CU_TEST_PROVIDER": "http://127.0.0.1:1",
        }
        valid = doctor(runtime, directory, python, env, passed=True)
        assert valid["environment"] == "qa" and len(valid["not_checked"]) == 4
        for overrides, field in (
            ({"CU_CLIENT_SECRET": ""}, "client_secret"),
            ({"CU_CLIENT_ID": ""}, "client_id"),
            ({"CU_PROFILE": "UNKNOWN_SENTINEL"}, "CU_PROFILE"),
            ({"LOG_LEVEL": "UNKNOWN_SENTINEL"}, "LOG_LEVEL"),
            ({"APP_ORIGIN": "http://example.gob.cl"}, "redirect_uri"),
            ({"APP_ORIGIN": "http://127.0.0.1:3000"}, "redirect_uri"),
            ({"CU_PROFILES_FILE": str(directory / "MISSING_SENTINEL")}, "CU_PROFILES_FILE"),
        ):
            doctor(runtime, directory, python, {**env, **overrides}, passed=False, field=field)
        profile.write_text(json.dumps({"qa": {"CU_CLIENT_SECRET": SECRET}}))
        doctor(runtime, directory, python, env, passed=False, field="CU_PROFILES_FILE")
        assert (
            not list(directory.glob("*.sqlite*"))
            and not (directory / "MISSING_DIR_SENTINEL").exists()
        )
    # The exported command installs tests separately; original production package stays intact.
    run([python, "tests/check.py"], cwd=directory, env=base)
    fixture = directory / "tests/fixtures/quick_app.py"
    fixture.write_text(
        fixture.read_text() + "\nApp.session = lambda self, cookie, worker=0: None\n"
    )
    result = subprocess.run(
        [str(python), "tests/check.py"],
        cwd=directory,
        env=base,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode != 0 and "authenticated identity missing" in result.stderr
    # A production dependency cannot be replaced by running smoke.
    if runtime == "python":
        run(
            [
                python,
                "-c",
                "from claveunica import Client; assert not hasattr(Client, 'for_testing')",
            ],
            cwd=directory,
            env=base,
        )
    elif runtime != "rust":
        run(
            [
                runtime,
                "--eval",
                "import('./examples/javascript/node_modules/claveunica-server/index.js').then(({Client}) => { if (Client.forTesting) throw Error('instrumented production dependency'); })",
            ],
            cwd=directory,
            env=base,
        )
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools/starter.py"), runtime, str(directory)],
        capture_output=True,
    )
    assert result.returncode != 0 and "App.session = lambda" in fixture.read_text()
    print(
        f"PASS {runtime} starter: standalone install, safe doctor, HTTP smoke, broken-session control, isolated test artifacts, no overwrite",
        flush=True,
    )


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for runtime in ("rust", "python", "bun", "node"):
        with tempfile.TemporaryDirectory(prefix="standalone-", dir=OUT) as parent:
            exercise(runtime, Path(parent) / "application")


if __name__ == "__main__":
    main()
