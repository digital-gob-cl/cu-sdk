"""Copy/adapt this fixture in the consuming application; no example-host imports."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
from urllib.parse import urlencode

from smoke import Pending, Request, send, workers


class RustApp:
    callback_path = "/return"
    success_path = "/"
    logout_return_path = "/signed-out"
    state_cookie = "__Host-workspace_flow"
    session_cookie = "__Host-workspace_session"

    def __init__(self, directory, origins):
        self.directory = directory
        self.origins = origins
        self.database = directory / "application.sqlite"

    def login(self, context, *, allow=True):
        with sqlite3.connect(self.database) as db:
            db.execute("INSERT OR REPLACE INTO workspaces VALUES (?, ?)", (context, allow))
        return Request("/signin", headers={"X-Workspace": context})

    def logout(self, cookie, *, valid_csrf=True):
        response = send(self.origins[0], Request("/me", headers={"Cookie": cookie}))
        csrf = json.loads(response.body)["csrf"] if valid_csrf else "INVALID_CSRF"
        return Request(
            "/signout",
            "POST",
            {
                "Cookie": cookie,
                "Origin": self.origins[0],
                "Content-Type": "application/x-www-form-urlencoded",
            },
            urlencode({"csrf": csrf}),
        )

    def session(self, cookie, worker=0):
        response = send(self.origins[worker], Request("/me", headers={"Cookie": cookie}))
        if response.status == 401:
            return None
        assert response.status == 200
        data = json.loads(response.body)
        return data["actor"], data["workspace"]

    def pending(self, key):
        # A fresh connection observes durable state, not the host's transaction.
        with sqlite3.connect(self.database) as db:
            row = db.execute(
                "SELECT record, workspace, deadline FROM login_transactions WHERE lookup = ?",
                (key,),
            ).fetchone()
        return Pending(*row) if row else None

    def session_count(self):
        with sqlite3.connect(self.database) as db:
            return db.execute("SELECT count(*) FROM app_sessions").fetchone()[0]

    def expire(self, key):
        with sqlite3.connect(self.database) as db:
            db.execute("UPDATE login_transactions SET deadline = 0 WHERE lookup = ?", (key,))

    @contextmanager
    def fail_commit(self, operation):
        table, action = {
            "insert": ("login_transactions", "INSERT"),
            "take": ("login_transactions", "DELETE"),
            "session": ("audit_log", "INSERT"),
            "logout": ("app_sessions", "DELETE"),
        }[operation]
        with sqlite3.connect(self.database) as db:
            audit_count = db.execute("SELECT count(*) FROM audit_log").fetchone()[0]
            # A deferred FK fails COMMIT, not the SQL statement preceding it.
            db.executescript(f"""
                CREATE TRIGGER fail_commit AFTER {action} ON {table}
                BEGIN INSERT INTO invalid_reference VALUES (987); END;
            """)
        try:
            yield
        finally:
            with sqlite3.connect(self.database) as db:
                db.execute("DROP TRIGGER fail_commit")
                assert db.execute("SELECT count(*) FROM invalid_reference").fetchone()[0] == 0
                if operation == "session":
                    assert db.execute("SELECT count(*) FROM audit_log").fetchone()[0] == audit_count

    def logs(self):
        return "\n".join(path.read_text() for path in self.directory.glob("worker-*.log"))


@contextmanager
def fixture(sandbox):
    binary = Path(os.environ["CU_SMOKE_BINARY"]).resolve()
    database = sandbox.directory / "application.sqlite"
    with sqlite3.connect(database) as db:
        db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE workspaces(name TEXT PRIMARY KEY, allowed INTEGER NOT NULL);
                CREATE TABLE login_transactions(lookup TEXT PRIMARY KEY, record TEXT NOT NULL, deadline INTEGER NOT NULL, workspace TEXT NOT NULL);
                CREATE TABLE app_sessions(hash TEXT PRIMARY KEY, actor TEXT NOT NULL, workspace TEXT NOT NULL, csrf TEXT NOT NULL, deadline INTEGER NOT NULL);
                CREATE TABLE audit_log(actor TEXT NOT NULL, workspace TEXT NOT NULL);
                CREATE TABLE parent(id INTEGER PRIMARY KEY);
                CREATE TABLE invalid_reference(id INTEGER REFERENCES parent(id) DEFERRABLE INITIALLY DEFERRED);
                CREATE TABLE readers(lookup TEXT PRIMARY KEY, count INTEGER NOT NULL);
            """)
    with workers(
        sandbox,
        [str(binary)],
        count=2,
        ready_path="/ready",
        environment=lambda origins: {
            "CU_CLIENT_ID": sandbox.client_id,
            "CU_CLIENT_SECRET": sandbox.client_secret,
            "CU_TEST_PROVIDER": sandbox.provider_origin,
            "SMOKE_ORIGIN": origins[0],
            "SMOKE_DATABASE": str(database),
        },
    ) as running:
        yield RustApp(sandbox.directory, running.origins)
