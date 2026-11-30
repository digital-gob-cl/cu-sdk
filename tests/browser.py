"""Browser regression: plain HTML login, session and protected logout in all hosts."""

import json
import shutil
import sqlite3
import subprocess
from urllib.parse import urlsplit

from hosts import Workers
from provider import Provider, SECRET
from verify import OUT


def browser(*arguments):
    result = subprocess.run(
        ["agent-browser", "--session", "cu-contract", *arguments, "--json"],
        check=True,
        capture_output=True,
        text=True,
    )
    data = json.loads(result.stdout)
    assert data["success"], data.get("error")
    return data["data"]


def main():
    for language in ("bun", "node", "python", "rust"):
        directory = OUT / "browser-contract" / language
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir(parents=True)
        database = directory / "host.sqlite"
        provider = Provider().start()
        workers = Workers(language, provider, database)
        try:
            browser("open", workers.origin)
            browser("network", "requests", "--clear")
            result = browser("eval", "document.scripts.length")
            assert result["result"] == 0, "default flow must work without page JavaScript"
            browser("press", "Tab")
            browser("press", "Tab")
            assert (
                browser("eval", "document.activeElement.getAttribute('aria-label')")["result"]
                == "Iniciar sesión con ClaveÚnica"
            )
            browser("press", "Enter")
            browser("wait", "--text", "Hola, María José")
            browser("reload")
            browser("wait", "--text", "Hola, María José")
            assert browser("eval", "document.cookie")["result"] == "", (
                "session cookie must be HttpOnly"
            )
            assert browser("eval", "localStorage.length + sessionStorage.length")["result"] == 0
            person = browser("eval", "import('/assets/cu/claveunica.js').then(m=>m.getSession())")[
                "result"
            ]
            assert person["run"] == "12345678-5"
            browser("click", "button.secondary")
            browser("wait", "a.btn-cu")
            assert (
                browser("eval", "import('/assets/cu/claveunica.js').then(m=>m.getSession())")[
                    "result"
                ]
                is None
            )
            requests = browser("network", "requests")["requests"]
            paths = [(request["method"], urlsplit(request["url"]).path) for request in requests]
            assert ("POST", "/auth/logout") in paths
            assert ("GET", "/api/v1/accounts/app/logout") in paths
            assert not any(path in ("/openid/token/", "/openid/userinfo/") for _, path in paths)
            assert SECRET not in json.dumps(requests) and "SYNTHETIC_TOKEN_" not in json.dumps(
                requests
            )
            assert sum(flow["token"] for flow in provider.flows.values()) == 1
            assert sum(flow["userinfo"] for flow in provider.flows.values()) == 1
            assert not provider.violations and provider.leaks == 0
            with sqlite3.connect(database) as db:
                assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
            print(
                f"PASS browser/{language}: keyboard login, reload, HttpOnly session, helper, POST logout, no browser token calls",
                flush=True,
            )
        finally:
            browser("close")
            workers.close()
            provider.close()


if __name__ == "__main__":
    main()
