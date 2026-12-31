# pyright: strict
"""Type-check the installed, Rust-generated Python API, not repository sources."""

from typing import assert_type

from claveunica import Callback, Client, ErrorCode, Identity, Login, read_cookie, validate_run

client = Client(
    client_id="synthetic-client",
    client_secret="synthetic-secret",
    redirect_uri="https://example.gob.cl/auth/callback",
    post_logout_uri="https://example.gob.cl/",
    additional_post_logout_uris=["https://example.gob.cl/auth/denied"],
    provider_origin="https://accounts.example.gob.cl",
    flow_lifetime_seconds=1800,
    provider_timeout_seconds=2,
)
assert_type(client.logout_url_to("https://example.gob.cl/auth/denied"), str)
login = assert_type(client.begin_login(), Login)
assert_type(login.expires_at(), int)
assert_type(login.server_record(), str)
assert_type(validate_run("12345678-5"), str)
callback = assert_type(client.bind_callback_from_cookies("", b""), Callback)
assert_type(client.complete_login_sync(callback, login.server_record()), Identity)
assert_type(read_cookie(b"__Host-app=value", "__Host-app"), str | None)


async def complete() -> Identity:
    identity = assert_type(await client.complete_login(callback, login.server_record()), Identity)
    assert_type(identity.run, str)
    assert_type(identity.nombres, list[str])
    assert_type(identity.password_update_required, bool)
    return identity


def category(code: ErrorCode) -> bool:
    return code == ErrorCode.PROVIDER_REJECTED
