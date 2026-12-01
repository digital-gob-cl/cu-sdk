"""Minimal HTTP-only mapping for the standalone starters; no database probes."""

from contextlib import contextmanager
import json
import os
import re
from urllib.parse import urlencode

from smoke import Request, check, send, workers


class App:
    callback_path = "/auth/callback"
    success_path = logout_return_path = "/"
    state_cookie, session_cookie = "__Host-cu_state", "__Host-cu_session"

    def __init__(self, running):
        self.origins, self.logs = running.origins, running.logs

    def login(self, context, *, allow=True):
        return Request("/auth/login")

    def session(self, cookie, worker=0):
        response = send(self.origins[worker], Request("/auth/session", headers={"Cookie": cookie}))
        if response.status == 401:
            return None
        check(response.status == 200, "session endpoint failed")
        return json.loads(response.body)["run"], ""

    def logout(self, cookie, *, valid_csrf=True):
        page = send(self.origins[0], Request("/", headers={"Cookie": cookie}))
        csrf = re.search(r'name="csrf" value="([^"]+)"', page.body)
        check(page.status == 200 and csrf, "logout form missing")
        return Request(
            "/auth/logout",
            "POST",
            {
                "Cookie": cookie,
                "Origin": self.origins[0],
                "Content-Type": "application/x-www-form-urlencoded",
            },
            urlencode({"csrf": csrf.group(1) if valid_csrf else "invalid"}),
        )


@contextmanager
def fixture(sandbox):
    with workers(
        sandbox,
        json.loads(os.environ["CU_SMOKE_COMMAND"]),
        environment=lambda origins: {
            "APP_ORIGIN": origins[0],
            "CU_DATABASE": str(sandbox.directory / "app.sqlite"),
            "CU_CLIENT_ID": sandbox.client_id,
            "CU_CLIENT_SECRET": sandbox.client_secret,
            "CU_TEST_PROVIDER": sandbox.provider_origin,
            "CU_PROFILE": "development",
            "LOG_LEVEL": "info",
        },
    ) as running:
        yield App(running)
