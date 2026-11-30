"""Loopback-only browser fixture: real Bun host/SQLite/SDK, synthetic provider."""

import os
from pathlib import Path
import signal
import subprocess
import json

from provider import CLIENT_ID, SECRET, Provider

ROOT = Path(__file__).resolve().parents[1]


def main():
    provider = Provider().start()
    port = int(os.environ.get("PORT", "3210"))
    directory = ROOT / "target/proof/browser"
    directory.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(
        APP_ORIGIN=f"http://127.0.0.1:{port}",
        CU_DATABASE=str(directory / "host.sqlite"),
        CU_CLIENT_ID=CLIENT_ID,
        CU_CLIENT_SECRET=SECRET,
        CU_TEST_PROVIDER=provider.origin,
        PORT=str(port),
    )
    worker = subprocess.Popen(["bun", ROOT / "tests/host.mjs"], env=env)

    def stop(*_):
        worker.terminate()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    print(f"Synthetic provider fixture; host on port {port}", flush=True)
    try:
        worker.wait()
    finally:
        provider.close()
        result = {
            "flows": len(provider.flows),
            "token_requests": sum(flow["token"] for flow in provider.flows.values()),
            "userinfo_requests": sum(flow["userinfo"] for flow in provider.flows.values()),
            "violations": provider.violations,
            "credential_forwarding": provider.leaks,
        }
        (directory / "provider-results.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
