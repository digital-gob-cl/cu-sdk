"""ASGI host with application-owned SQLite transactions and sessions.

Run behind an HTTPS proxy with request/concurrency limits. Create the SDK client
after forking, not in a pre-fork server's parent process.
"""

import asyncio
from contextlib import closing
import hashlib
import hmac
from html import escape
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import sys
import time
from urllib.parse import parse_qs, urlsplit

from claveunica import Client, SdkError
from claveunica_asgi import BodyTooLarge, Handlers, LoginResult, LogoutResult, Request, StoredFlow

EXAMPLES = Path(__file__).resolve().parents[1]
WEB = EXAMPLES.parent / "web"
PROFILES = ("development", "qa", "production")
LEVELS = ("debug", "info", "warn", "error", "off")
SESSION_SECONDS = 3600
# The browser keeps the cookie after the session ends. A cookie without an active session
# shows that someone left without logging out, so ClaveÚnica may still be open for them.
COOKIE_SECONDS = 86400


class SettingError(ValueError):
    def __init__(self, field, reason):
        super().__init__("Invalid host configuration")
        self.field = field
        self.reason = reason


def configuration():
    profile = os.environ.get("CU_PROFILE", "development")
    if profile not in PROFILES:
        raise SettingError("CU_PROFILE", "UnknownProfile")
    values = {}
    if "CU_PROFILES_FILE" in os.environ:
        try:
            text = Path(os.environ["CU_PROFILES_FILE"]).read_text()
        except (OSError, ValueError):
            raise SettingError("CU_PROFILES_FILE", "Unreadable") from None
        try:
            data = json.loads(text)
        except ValueError:
            raise SettingError("CU_PROFILES_FILE", "InvalidProfileFile") from None
        fields = {"APP_ORIGIN", "CU_DATABASE", "PORT", "LOG_LEVEL"}
        if (
            not isinstance(data, dict)
            or profile not in data
            or any(
                name not in PROFILES
                or not isinstance(entry, dict)
                or any(
                    key not in fields or not isinstance(value, str) for key, value in entry.items()
                )
                for name, entry in data.items()
            )
        ):
            raise SettingError("CU_PROFILES_FILE", "InvalidProfileFile")
        values = data[profile]

    def get(key, fallback=None):
        return os.environ.get(key, values.get(key, fallback))

    origin = get("APP_ORIGIN")
    if not origin:
        raise SettingError("APP_ORIGIN", "Required")
    try:
        url = urlsplit(origin)
        if (
            origin != f"{url.scheme}://{url.netloc}"
            or not url.hostname
            or url.username
            or url.password
        ):
            raise ValueError()
    except ValueError:
        raise SettingError("APP_ORIGIN", "InvalidOrigin") from None
    database = get("CU_DATABASE", f"{profile}.sqlite")
    port = get("PORT", "3000")
    log_level = get("LOG_LEVEL", "info")
    if not database:
        raise SettingError("CU_DATABASE", "Required")
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
        raise SettingError("PORT", "InvalidPort")
    if log_level not in LEVELS:
        raise SettingError("LOG_LEVEL", "InvalidLogLevel")
    return dict(
        profile=profile, origin=origin, database=database, port=int(port), log_level=log_level
    )


def startup_failure(error):
    known = isinstance(error, (SettingError, SdkError.Refused))
    print(
        json.dumps(
            dict(
                timestamp_ms=int(time.time() * 1000),
                level="error",
                event="cu.host.failed",
                code=(
                    "InvalidHostConfiguration"
                    if isinstance(error, SettingError)
                    else error.code_name
                    if isinstance(error, SdkError.Refused)
                    else "StartupFailed"
                ),
                field=error.field if known else None,
                reason=error.reason if known else None,
            )
        ),
        file=sys.stderr,
        flush=True,
    )


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def session_cookie(value, age):
    return f"__Host-cu_session={value}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age={age}"


def active_session(db, value):
    return db.execute(
        "SELECT * FROM sessions WHERE key = ? AND expires_at > ?", (digest(value), int(time.time()))
    ).fetchone()


def page(identity=None, csrf=""):
    content = (
        f'<p class="eyebrow">Sesión activa</p><h1>Hola, {escape(" ".join(identity["nombres"]) or "persona autenticada")}</h1><p>Verificamos tu identidad en el servidor.</p><dl><dt>RUN</dt><dd>{escape(identity["run"])}</dd></dl><form method="post" action="/auth/logout"><input type="hidden" name="csrf" value="{csrf}"><button class="secondary" type="submit">Cerrar sesión</button></form>'
        if identity
        else '<p class="eyebrow">Ejemplo de integración</p><h1>Una identidad<br>para tu aplicación</h1><p>Ingresa con tu ClaveÚnica.<br>Tus datos viajan protegidos y las credenciales se quedan en el servidor.</p><a class="btn-cu" href="/auth/login" aria-label="Iniciar sesión con ClaveÚnica"><span class="cl-claveunica" aria-hidden="true"></span><span class="text">Iniciar sesión</span></a>'
    )
    return f'<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>ClaveÚnica · SDK</title><link rel="stylesheet" href="/assets/cu/claveunica.css"><link rel="stylesheet" href="/example.css"></head><body><header><a href="/">cu<span> / sdk</span></a><span>Rust · Python · Bun · Node.js</span></header><main>{content}<footer>ClaveÚnica verifica tu identidad. Esta aplicación administra tu sesión.</footer></main></body></html>'


def create_app(
    client,
    origin,
    database,
    authorize=lambda run: True,
    identity_only=False,
    profile="development",
    log_level="info",
):
    if profile not in PROFILES or log_level not in LEVELS:
        raise ValueError("Invalid logging configuration")
    # SQLite gives its -wal and -shm files the permissions of the database.
    os.close(os.open(database, os.O_CREAT | os.O_WRONLY, 0o600))
    with closing(sqlite3.connect(database)) as db, db:
        db.executescript((EXAMPLES / "schema.sql").read_text())

    def transaction(operation):
        with closing(sqlite3.connect(database, timeout=5)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.row_factory = sqlite3.Row
            return operation(db)

    def event(record):
        if LEVELS.index(record["level"]) >= LEVELS.index(log_level):
            print(json.dumps({**record, "environment": profile}), file=sys.stderr, flush=True)

    class Store:
        async def insert(self, flow, request):
            def insert(db):
                db.execute("BEGIN IMMEDIATE")
                db.execute("DELETE FROM flows WHERE expires_at <= ?", (int(time.time()),))
                # Evict the oldest flows instead of refusing: a global refusal lets
                # anonymous logins lock everyone out. Rate-limit /auth/login upstream.
                db.execute(
                    "DELETE FROM flows WHERE rowid IN (SELECT rowid FROM flows"
                    " ORDER BY expires_at, rowid LIMIT max(0, (SELECT count(*) FROM flows) - 999))"
                )
                db.execute(
                    "INSERT INTO flows VALUES (?, ?, ?)", (flow.key, flow.record, flow.expires_at)
                )
                db.commit()
                return True

            return await asyncio.to_thread(transaction, insert)

        async def take(self, key, now):
            def take(db):
                # Lock before reading: Rocky 8's SQLite has no DELETE RETURNING.
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT record FROM flows WHERE key = ? AND expires_at > ?",
                    (key, now),
                ).fetchone()
                db.execute("DELETE FROM flows WHERE key = ? AND expires_at > ?", (key, now))
                db.commit()
                return StoredFlow(row[0], None) if row else None

            return await asyncio.to_thread(transaction, take)

    async def authenticated(person, request, context):
        if not authorize(person.run):
            return LoginResult("denied")
        if identity_only:
            return LoginResult("identity-only")

        def create(db):
            now = int(time.time())
            value = secrets.token_urlsafe(32)
            identity = dict(run=person.run, nombres=person.nombres, apellidos=person.apellidos)
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "DELETE FROM sessions WHERE key = ? OR expires_at <= ?",
                (digest(request.cookie("__Host-cu_session")), now),
            )
            db.execute(
                "INSERT INTO sessions VALUES (?, ?, ?, ?)",
                (
                    digest(value),
                    json.dumps(identity),
                    secrets.token_urlsafe(32),
                    now + SESSION_SECONDS,
                ),
            )
            db.commit()
            return LoginResult("session", (session_cookie(value, COOKIE_SECONDS),))

        return await asyncio.to_thread(transaction, create)

    async def logout(request):
        if (
            request.header("origin") != origin
            or (request.header("content-type") or "").split(";", 1)[0]
            != "application/x-www-form-urlencoded"
        ):
            return LogoutResult("rejected")
        try:
            body = await request.body(1024)
        except BodyTooLarge:
            return LogoutResult("rejected", status=413)
        supplied = parse_qs(body.decode(errors="replace"), keep_blank_values=True).get("csrf", [])

        def invalidate(db):
            value = request.cookie("__Host-cu_session")
            session = active_session(db, value)
            if value and not session:
                # The local session has ended. CSRF has nothing left to protect.
                return LogoutResult("logged-out", (session_cookie("", 0),))
            if (
                session is None
                or len(supplied) != 1
                or not hmac.compare_digest(supplied[0].encode(), session["csrf"].encode())
            ):
                return LogoutResult("rejected")
            db.execute("DELETE FROM sessions WHERE key = ?", (digest(value),))
            db.commit()
            return LogoutResult("logged-out", (session_cookie("", 0),))

        return await asyncio.to_thread(transaction, invalidate)

    auth = Handlers(
        client=client,
        store=Store(),
        on_authenticated=authenticated,
        on_logout=logout,
        max_concurrent_callbacks=32,
        on_event=event,
    )
    routes = {
        "/auth/login": auth.login,
        "/auth/callback": auth.callback,
        "/auth/logout": auth.logout,
    }

    def ordinary(request):
        path, method = request.scope["path"], request.scope["method"]
        if method == "GET" and path.startswith("/assets/cu/"):
            name = path[len("/assets/cu/") :]
            types = {
                "claveunica.css": "text/css",
                "claveunica.js": "text/javascript",
                "assets/cu-blanco.svg": "image/svg+xml",
                "assets/roboto-latin-wght-normal.woff2": "font/woff2",
            }
            if name in types:
                return 200, (WEB / name).read_bytes(), [("content-type", types[name])]
            return 404, "", []
        if method == "GET" and path == "/example.css":
            return 200, (EXAMPLES / "example.css").read_bytes(), [("content-type", "text/css")]

        def read(db):
            value = request.cookie("__Host-cu_session")
            session = active_session(db, value)
            if method == "GET" and path in ("/", "/auth/login") and value and not session:
                return (
                    303,
                    "",
                    [("location", client.logout_url()), ("set-cookie", session_cookie("", 0))],
                )
            if path == "/auth/login":
                return None
            if method == "GET" and path == "/auth/session":
                return (
                    (200 if session else 401),
                    (session["identity"] if session else "null"),
                    [("content-type", "application/json")],
                )
            if method == "GET" and path == "/":
                return (
                    200,
                    page(
                        json.loads(session["identity"]) if session else None,
                        session["csrf"] if session else "",
                    ),
                    [("content-type", "text/html; charset=utf-8")],
                )
            return 404, "", []

        return transaction(read)

    async def app(scope, receive, send):
        if scope["type"] != "http":
            raise ValueError("HTTP only; disable ASGI lifespan")
        if scope["path"] in routes and scope["path"] != "/auth/login":
            return await routes[scope["path"]](scope, receive, send)
        started, request_id = time.monotonic(), secrets.token_urlsafe(32)
        try:
            answer = await asyncio.to_thread(ordinary, Request(scope, receive))
        except Exception:
            answer = (
                503,
                "El servicio no está disponible. Inténtalo de nuevo en unos minutos.",
                [("content-type", "text/plain; charset=utf-8")],
            )
        if answer is None:
            return await auth.login(scope, receive, send)
        status, body, headers = answer
        body = body.encode() if isinstance(body, str) else body
        provider = urlsplit(client.logout_url())
        policy = (
            "same-origin"
            if dict(headers).get("content-type", "").startswith("text/html")
            else "no-referrer"
        )
        headers += [
            ("cache-control", "no-store"),
            ("referrer-policy", policy),
            ("x-request-id", request_id),
            ("x-content-type-options", "nosniff"),
            (
                "content-security-policy",
                f"default-src 'self'; frame-ancestors 'none'; form-action 'self' {provider.scheme}://{provider.netloc}; base-uri 'none'",
            ),
        ]
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [(k.encode(), v.encode()) for k, v in headers],
            }
        )
        await send({"type": "http.response.body", "body": body})
        event(
            dict(
                timestamp_ms=int(time.time() * 1000),
                level="error" if status >= 500 else "debug",
                event="http.request",
                request_id=request_id,
                status=status,
                code="HostUnavailable"
                if status >= 500
                else "RequestRejected"
                if status >= 400
                else None,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
        )

    return app


def serve(client, *, port=3000, **settings):
    import uvicorn

    app = create_app(client, **settings)
    uvicorn.run(app, host="127.0.0.1", port=port, lifespan="off", access_log=False, log_config=None)


if __name__ == "__main__":
    try:
        config = configuration()
        client = Client(
            client_id=os.environ.get("CU_CLIENT_ID", ""),
            client_secret=os.environ.get("CU_CLIENT_SECRET", ""),
            redirect_uri=config["origin"] + "/auth/callback",
            post_logout_uri=config["origin"] + "/",
        )
        if sys.argv[1:] == ["--check-config"]:
            print(json.dumps(dict(event="cu.config.valid", environment=config["profile"])))
        elif sys.argv[1:]:
            raise SettingError("arguments", "UnknownArgument")
        else:
            serve(client, **config, identity_only=os.environ.get("CU_IDENTITY_ONLY") == "1")
    except Exception as error:
        startup_failure(error)
        sys.exit(1)
