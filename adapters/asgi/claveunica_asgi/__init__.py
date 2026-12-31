"""ASGI handlers for ClaveÚnica login, callback and logout."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import inspect
import secrets
import time
from types import MappingProxyType
from typing import Any, Generic, Literal, Protocol, TypeVar

from claveunica import Client, Identity, SdkError, _embedded_login, read_cookie

C = TypeVar("C")


@dataclass(repr=False)
class Request:
    scope: dict
    receive: Callable[[], Awaitable[dict]]

    def header(self, name: str) -> str | None:
        values = [v for k, v in self.scope["headers"] if k.lower() == name.lower().encode("ascii")]
        return values[0].decode("latin-1") if len(values) == 1 else None

    def cookie_header(self) -> bytes:
        return b"; ".join(v for k, v in self.scope["headers"] if k.lower() == b"cookie")

    def cookie(self, name: str) -> str:
        return read_cookie(self.cookie_header(), name) or ""

    async def body(self, limit: int) -> bytes:
        result = bytearray()
        while True:
            message = await self.receive()
            if message["type"] == "http.disconnect":
                raise ConnectionError("Disconnected")
            result.extend(message.get("body", b""))
            if len(result) > limit:
                raise BodyTooLarge()
            if not message.get("more_body", False):
                return bytes(result)


class BodyTooLarge(Exception):
    pass


@dataclass(frozen=True)
class PendingFlow:
    key: str = field(repr=False)
    record: str = field(repr=False)
    expires_at: int


@dataclass(frozen=True)
class StoredFlow(Generic[C]):
    record: str = field(repr=False)
    context: C = field(repr=False)


class FlowStore(Protocol[C]):
    async def insert(self, flow: PendingFlow, request: Request) -> bool:
        """Save without overwriting and commit. Return False when full or in conflict."""
        ...

    async def take(self, key: str, now: int) -> StoredFlow[C] | None:
        """Atomically delete an unexpired flow and its context. Return only after committing."""
        ...


@dataclass(frozen=True)
class LoginResult:
    kind: Literal["session", "identity-only", "denied"]
    cookies: tuple[str, ...] = field(default=(), repr=False)


@dataclass(frozen=True)
class LogoutResult:
    kind: Literal["logged-out", "rejected"]
    cookies: tuple[str, ...] = field(default=(), repr=False)
    status: Literal[403, 413] = 403


def _cookies(value) -> tuple[str, ...]:
    """Copy once and require strings: a str would otherwise become one header per character."""
    cookies = tuple(value) if isinstance(value, (tuple, list)) else None
    if cookies is None or not all(type(cookie) is str for cookie in cookies):
        raise ValueError("Invalid result cookies")
    return cookies


class Handlers(Generic[C]):
    """ASGI apps for login, callback and logout. Create them on the serving event loop.

    Hooks are async and commit before returning. on_event may be async, and must not block.
    """

    def __init__(
        self,
        *,
        client: Client,
        store: FlowStore[C],
        on_authenticated: Callable[[Identity, Request, C], Awaitable[LoginResult]],
        on_logout: Callable[[Request], Awaitable[LogoutResult]],
        max_concurrent_callbacks: int,
        on_event: Callable[[Any], Awaitable[None] | None] | None = None,
    ):
        if type(max_concurrent_callbacks) is not int or max_concurrent_callbacks < 1:
            raise ValueError("max_concurrent_callbacks must be a positive integer")
        self.client, self.store = client, store
        self.on_authenticated, self.on_logout = on_authenticated, on_logout
        self.on_event = on_event
        self.logging: set[asyncio.Future] = set()
        self.limit, self.in_flight = max_concurrent_callbacks, 0
        self.clear_cookie = client.clear_cookie()

    def _logged(self, task):
        self.logging.discard(task)
        if not task.cancelled():
            task.exception()  # Mark it as read, or asyncio prints it with its details.

    async def login(self, scope, receive, send):
        await self._handle("login", scope, receive, send)

    async def callback(self, scope, receive, send):
        await self._handle("callback", scope, receive, send)

    async def logout(self, scope, receive, send):
        await self._handle("logout", scope, receive, send)

    async def _handle(self, operation, scope, receive, send):
        if scope["type"] != "http":
            raise ValueError("Authentication handlers require an HTTP scope")
        started = time.monotonic()
        request_id = secrets.token_urlsafe(24)
        status, code = 503, None

        def response(result, cookies=(), location=None, allow=None):
            nonlocal status
            headers = [
                ("cache-control", "no-store"),
                ("referrer-policy", "no-referrer"),
                (
                    "content-security-policy",
                    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
                ),
                ("x-content-type-options", "nosniff"),
                ("x-request-id", request_id),
            ]
            # Servers such as uvicorn drop a response whose header has whitespace at an edge.
            headers += [("set-cookie", cookie.strip(" \t")) for cookie in cookies]
            if location is not None:
                headers.append(("location", location))
            if allow is not None:
                headers.append(("allow", allow))
            if any(c < " " and c != "\t" or c == "\x7f" for _, v in headers for c in v):
                raise ValueError("Invalid response header")
            encoded = [(k.encode("ascii"), v.encode("latin-1")) for k, v in headers]
            status = result
            return {"type": "http.response.start", "status": status, "headers": encoded}

        def logout():
            return response(303, (self.clear_cookie,), self.client.logout_url())

        async def route():
            nonlocal code
            method = "POST" if operation == "logout" else "GET"
            if scope["method"] != method:
                return response(405, allow=method)
            request = Request(scope, receive)
            if operation == "login":
                if _embedded_login(
                    request.header("sec-fetch-site"),
                    request.header("sec-fetch-mode"),
                    request.header("sec-fetch-dest"),
                ):
                    return response(403)
                login = self.client.begin_login()
                if not await self.store.insert(
                    PendingFlow(login.storage_key(), login.server_record(), login.expires_at()),
                    request,
                ):
                    code = "Busy"
                    return response(503)
                return response(303, (login.set_cookie(),), login.authorization_url())
            if operation == "logout":
                result = await self.on_logout(request)
                if result.kind == "rejected" and result.status in (403, 413):
                    return response(result.status)
                if result.kind != "logged-out":
                    raise ValueError("Invalid logout result")
                return response(
                    303, (*_cookies(result.cookies), self.clear_cookie), self.client.logout_url()
                )
            try:
                callback = self.client.bind_callback_from_cookies(
                    scope.get("query_string", b"").decode("ascii"), request.cookie_header()
                )
            except Exception as error:
                code = error.code_name if isinstance(error, SdkError.Refused) else "RequestRejected"
                return response(403)
            # No await between capacity check/increment; one ASGI serving event loop.
            if self.in_flight >= self.limit:
                code = "Busy"
                return response(503)
            self.in_flight += 1
            try:
                flow = await self.store.take(callback.storage_key(), int(time.time()))
                if flow is None:
                    code = "ExpiredOrUsedFlow"
                    return logout()
                try:
                    identity = await self.client.complete_login(callback, flow.record)
                except SdkError.Refused as error:
                    code = error.code_name
                    return logout()
                result = await self.on_authenticated(identity, request, flow.context)
                if result.kind == "session":
                    return response(303, (self.clear_cookie, *_cookies(result.cookies)), "/")
                if result.kind == "denied":
                    code = "AuthorizationDenied"
                elif result.kind != "identity-only":
                    raise ValueError("Invalid login result")
                return logout()
            finally:
                self.in_flight -= 1

        try:
            try:
                result = await route()
            except Exception as error:
                code = error.code_name if isinstance(error, SdkError.Refused) else "HostUnavailable"
                result = response(503)
            await send(result)
            await send({"type": "http.response.body", "body": b""})
        finally:
            if code is None and status >= 400:
                code = "HostUnavailable" if status >= 500 else "RequestRejected"
            event = {
                "timestamp_ms": int(time.time() * 1000),
                "level": "error" if status >= 500 else "warn" if code else "info",
                "event": f"cu.{'logout' if operation == 'logout' else 'login'}.{'failed' if code else 'started' if operation == 'login' else 'succeeded'}",
                "request_id": request_id,
                "status": status,
                "code": code,
                "duration_ms": int((time.monotonic() - started) * 1000),
            }
            try:
                if self.on_event:
                    result = self.on_event(MappingProxyType(event))
                    if inspect.isawaitable(result):
                        # The event loop only keeps weak references to its tasks.
                        task = asyncio.ensure_future(result)
                        self.logging.add(task)
                        task.add_done_callback(self._logged)
            except Exception:
                pass
