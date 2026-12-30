"""Check an example/starter's real configuration without starting its server.

The child loads its installed SDK and uses the production constructor. All child
output is captured: missing native libraries cannot disclose loader paths/causes.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

FIELDS = {
    "CU_PROFILE",
    "CU_PROFILES_FILE",
    "APP_ORIGIN",
    "CU_DATABASE",
    "PORT",
    "LOG_LEVEL",
    "client_id",
    "client_secret",
    "redirect_uri",
    "post_logout_uris",
    "cookie_name",
    "client",
    "transport",
}
REMEDIES = {
    "Required": "Supply the named setting through the selected profile or process secret store.",
    "UnknownProfile": "Select development, qa or production.",
    "Unreadable": "Check that the profile file exists and is readable by this process.",
    "InvalidProfileFile": "Use the documented JSON profile fields with string values; keep credentials outside profiles.",
    "InvalidOrigin": "Use only the exact registered HTTPS origin, without a path or trailing slash.",
    "InvalidPort": "Set PORT to an integer from 1 to 65535.",
    "InvalidLogLevel": "Select debug, info, warn, error or off.",
    "TooLong": "Check credential injection against the documented size limit.",
    "ControlCharacter": "Remove the line break or other control character from the credential.",
    "SurroundingSpace": "Remove the space or byte order mark at the start or end of the credential.",
    "TooMany": "Configure at most eight logout destinations, including the default.",
    "InvalidUrl": "Use an absolute registered HTTPS URL.",
    "NonCanonicalUrl": "Use the exact canonical registered URL; the SDK does not normalize it.",
    "ForbiddenUrlComponent": "Remove userinfo, query and fragment from the configured URL.",
    "HttpsRequired": "Use the registered HTTPS origin, including for development.",
    "LoopbackNotAllowed": "Use a registered non-loopback HTTPS origin; smoke testing uses a separate test build.",
    "OriginMismatch": "Keep callback and logout destinations on the same origin.",
    "InvalidCookieName": "Use the documented __Host- cookie-name format.",
    "InitializationFailed": "Check the runtime and SDK installation; no raw transport cause is reported.",
}


def inspect(runtime, project):
    if runtime == "rust":
        command = [
            str(
                project
                / "target/debug"
                / ("cu-host-example.exe" if os.name == "nt" else "cu-host-example")
            )
        ]
    elif runtime == "python":
        command = [sys.executable, str(project / "examples/python/host.py")]
    else:
        command = [
            shutil.which(runtime) or runtime,
            str(project / f"examples/javascript/{runtime}.js"),
        ]
    failure = dict(
        status="failed",
        code="RuntimeOrPackageUnavailable",
        field=None,
        reason=None,
        remedy="Install this starter's dependencies and build its Rust binary if applicable, using a supported runtime.",
    )
    try:
        result = subprocess.run(
            [*command, "--check-config"], cwd=project, capture_output=True, timeout=20
        )
    except (OSError, subprocess.TimeoutExpired):
        return failure
    for line in (result.stdout + result.stderr).decode("utf-8", errors="replace").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if (
            result.returncode == 0
            and event.get("event") == "cu.config.valid"
            and event.get("environment") in ("development", "qa", "production")
        ):
            return dict(
                status="passed",
                environment=event["environment"],
                checks=[
                    "runtime/native load",
                    "profile and process overrides",
                    "SDK URL/credential/cookie validation",
                ],
                not_checked=[
                    "credential validity or provider registration",
                    "database connectivity",
                    "proxy/TLS deployment",
                    "real-provider authentication",
                ],
            )
        if (
            result.returncode != 0
            and event.get("event") == "cu.host.failed"
            and event.get("code") in ("InvalidConfiguration", "InvalidHostConfiguration")
            and event.get("field") in FIELDS
            and event.get("reason") in REMEDIES
        ):
            return dict(
                status="failed",
                code=event["code"],
                field=event["field"],
                reason=event["reason"],
                remedy=REMEDIES[event["reason"]],
            )
    return failure


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", choices=("rust", "python", "bun", "node"))
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    result = inspect(args.runtime, args.project.resolve())
    print(json.dumps(result))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
