// Installed-package consumer: its own SQLite schema, context, session policy and routes.
import { Client, readCookie } from "claveunica-server";
import { createFetchHandlers } from "claveunica-server/fetch";
import { createInterface } from "node:readline";
import { createHash, randomBytes, timingSafeEqual } from "node:crypto";

const DB = globalThis.Bun
  ? (await import("bun:sqlite")).Database
  : (await import("node:sqlite")).DatabaseSync;
const hash = (value) => createHash("sha256").update(value).digest("base64url");
const random = () => randomBytes(32).toString("base64url");
const pause = () => new Promise((resolve) => setTimeout(resolve, 20));
// Host hooks that violate the typed result contract; the adapter must never report success.
const MALFORMED_LOGIN = {
  "malformed-kind": { kind: "approved" },
  "malformed-cookies": { kind: "session", cookies: "__Host-app_session=x" },
  "cookie-hole": {
    kind: "session",
    cookies: ["__Host-app_session=x", , "y=1"],
  },
};
const MALFORMED_LOGOUT = {
  "rejected-without-status": { kind: "rejected" },
  "unknown-kind": { kind: "forbidden", cookies: [] },
  "malformed-cookies": { kind: "logged-out", cookies: "__Host-app_session=" },
  "cookie-hole": { kind: "logged-out", cookies: ["__Host-app_session=", ,] },
};
let handlers,
  db,
  origin,
  events = [],
  logMode = "ok";

async function transaction(operation) {
  db.exec("BEGIN IMMEDIATE");
  try {
    const result = operation();
    // Deliberately asynchronous commit: forgetting to await must fail these tests.
    await pause();
    db.exec("COMMIT");
    return result;
  } catch (error) {
    db.exec("ROLLBACK");
    throw error;
  }
}

const sessionCookie = (request) =>
  readCookie(request.headers.get("cookie"), "__Host-app_session") ?? "";

async function respond(input) {
  const response = await handlers[input.handler](
    new Request(origin + input.path, {
      method: input.method ?? "GET",
      headers: { "X-Request-ID": "PRIVATE_INBOUND_ID", ...input.headers },
      body: input.body,
    }),
  );
  return {
    status: response.status,
    headers: Object.fromEntries(response.headers),
    cookies: response.headers.getSetCookie(),
    body: await response.text(),
  };
}

async function run(input) {
  if (input.op === "new") {
    origin = "https://consumer.example.gob.cl";
    const options = {
      clientId: "synthetic-client",
      clientSecret: input.secret,
      redirectUri: origin + "/identity/return",
      postLogoutUri: origin + "/",
      cookieName: "__Host-consumer_flow",
    };
    const client = input.provider
      ? Client.forTesting(options, input.provider)
      : new Client(options);
    db = new DB(input.database);
    db.exec(`PRAGMA busy_timeout = 5000; PRAGMA journal_mode = WAL; PRAGMA foreign_keys = ON;
      CREATE TABLE IF NOT EXISTS pending(key TEXT PRIMARY KEY, record TEXT, expires_at INTEGER, context TEXT);
      CREATE TABLE IF NOT EXISTS sessions(key TEXT PRIMARY KEY, csrf TEXT, run TEXT, tag TEXT);
      CREATE TABLE IF NOT EXISTS audit(tag TEXT, run TEXT);
    `);
    handlers = createFetchHandlers({
      client,
      maxConcurrentCallbacks: 1,
      store: {
        insert(flow, request) {
          return transaction(() => {
            if (new URL(request.url).searchParams.has("full")) return false;
            // Not from the URL: any site can link to a login with a chosen query.
            const context = request.headers.get("x-workspace") ?? "accepted";
            db.prepare("INSERT INTO pending VALUES (?, ?, ?, ?)").run(
              flow.key,
              flow.record,
              flow.expiresAt,
              context,
            );
            return true;
          });
        },
        take(key, time) {
          return transaction(() => {
            const flow = db
              .prepare(
                "DELETE FROM pending WHERE key = ? AND expires_at > ? RETURNING record, context",
              )
              .get(key, time);
            if (flow?.context === "missing-record")
              return { context: flow.context };
            return flow ?? null;
          });
        },
      },
      async onAuthenticated(identity, request, context) {
        await pause();
        if (Object.hasOwn(MALFORMED_LOGIN, context))
          return MALFORMED_LOGIN[context];
        if (context === "denied") return { kind: "denied" };
        if (context === "identity-only") {
          await transaction(() =>
            db
              .prepare("INSERT INTO audit VALUES (?, ?)")
              .run(context, identity.run),
          );
          return { kind: "identity-only" };
        }
        const session = random();
        await transaction(() => {
          db.prepare("DELETE FROM sessions WHERE key = ?").run(
            hash(sessionCookie(request)),
          );
          db.prepare("INSERT INTO sessions VALUES (?, ?, ?, ?)").run(
            hash(session),
            random(),
            identity.run,
            context,
          );
          db.prepare("INSERT INTO audit VALUES (?, ?)").run(
            context,
            identity.run,
          );
        });
        return {
          kind: "session",
          cookies: [
            `__Host-app_session=${session}; Path=/; Secure; HttpOnly; SameSite=Lax`,
          ],
        };
      },
      async onLogout(request) {
        const malformed = request.headers.get("x-malformed-result");
        if (Object.hasOwn(MALFORMED_LOGOUT, malformed))
          return MALFORMED_LOGOUT[malformed];
        if (request.headers.get("origin") !== origin)
          return { kind: "rejected", status: 403 };
        const body = await request.text();
        if (body.length > 1024) return { kind: "rejected", status: 413 };
        const csrf = new URLSearchParams(body).getAll("csrf");
        const key = hash(sessionCookie(request));
        const session = db
          .prepare("SELECT * FROM sessions WHERE key = ?")
          .get(key);
        if (
          !session ||
          csrf.length !== 1 ||
          Buffer.byteLength(csrf[0]) !== Buffer.byteLength(session.csrf) ||
          !timingSafeEqual(Buffer.from(csrf[0]), Buffer.from(session.csrf))
        )
          return { kind: "rejected", status: 403 };
        await transaction(() =>
          db.prepare("DELETE FROM sessions WHERE key = ?").run(key),
        );
        return {
          kind: "logged-out",
          cookies: [
            "__Host-app_session=; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=0",
          ],
        };
      },
      onEvent(event) {
        events.push(event);
        if (logMode === "throw") throw new Error("PRIVATE_LOG_FAILURE");
        if (logMode === "reject")
          return Promise.reject(new Error("PRIVATE_LOG_FAILURE"));
        if (logMode === "pending") return new Promise(() => {});
      },
    });
    return { ready: true };
  }
  if (input.op === "log") {
    logMode = input.mode;
    return { ok: true };
  }
  if (input.op === "events") {
    const result = events;
    events = [];
    return { events: result };
  }
  if (input.op === "race")
    return { responses: await Promise.all(input.requests.map(respond)) };
  return respond(input);
}

for await (const line of createInterface({ input: process.stdin })) {
  const result = await run(JSON.parse(line));
  process.stdout.write(JSON.stringify(result) + "\n");
}
db?.close();
