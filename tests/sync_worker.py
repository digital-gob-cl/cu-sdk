import os
from urllib.parse import parse_qs, urlsplit

from claveunica import Client, ErrorCode, SdkError
from provider import CLIENT_ID, SECRET, Provider


def worker():
    provider = Provider().start()
    try:
        client = Client.for_testing(
            CLIENT_ID,
            SECRET,
            "https://portal.example/callback",
            "https://portal.example/",
            provider.origin,
            None,
            flow_lifetime_seconds=1800,
            provider_timeout_seconds=2,
        )
        for denied in (False, True, False):
            login = client.begin_login()
            state = parse_qs(urlsplit(login.authorization_url()).query)["state"][0]
            code = provider.register(login.authorization_url(), "password-required")
            query = "error=access_denied" if denied else f"code={code}"
            callback = client.bind_callback_from_cookies(
                f"state={state}&{query}", login.set_cookie().split(";", 1)[0].encode()
            )
            try:
                identity = client.complete_login_sync(callback, login.server_record())
            except SdkError as error:
                assert denied and error.code == ErrorCode.ACCESS_DENIED
            else:
                assert (
                    not denied
                    and identity.run == "12345678-5"
                    and identity.password_update_required
                )
            try:
                client.complete_login_sync(callback, login.server_record())
            except SdkError as error:
                assert error.code == ErrorCode.EXPIRED_OR_USED_FLOW
            else:
                raise AssertionError("callback reused")
            flow = provider.flows[code]
            assert flow["token"] == flow["userinfo"] == int(not denied)
        assert not provider.violations
    finally:
        provider.close()


if __name__ == "__main__":
    if hasattr(os, "fork"):
        for _ in range(2):
            pid = os.fork()
            if not pid:
                worker()
                raise SystemExit(0)
            assert os.waitpid(pid, 0)[1] == 0
    else:
        worker()
    print("PASS synchronous workers: repeated logins, denial and replay")
