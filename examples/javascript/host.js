import { Client, isSdkError, readCookie } from "claveunica-server";
import { createFetchHandlers } from "claveunica-server/fetch";
import { randomBytes, createHash, timingSafeEqual } from "node:crypto";
import { closeSync, openSync, readFileSync } from "node:fs";

const DB = globalThis.Bun
  ? (await import("bun:sqlite")).Database
  : (await import("node:sqlite")).DatabaseSync;
const digest = (value) =>
  createHash("sha256").update(value).digest("base64url");
const random = () => randomBytes(32).toString("base64url");
const now = () => Math.floor(Date.now() / 1000);
const profiles = ["development", "qa", "production"];
const levels = ["debug", "info", "warn", "error", "off"];

class SettingError extends Error {
  constructor(field, reason) {
    super("Invalid host configuration");
    this.field = field;
    this.reason = reason;
  }
}

export function configuration() {
  const profile = process.env.CU_PROFILE ?? "development";
  if (!profiles.includes(profile))
    throw new SettingError("CU_PROFILE", "UnknownProfile");
  let values = {};
  if (process.env.CU_PROFILES_FILE !== undefined) {
    let text;
    try {
      text = readFileSync(process.env.CU_PROFILES_FILE, "utf8");
    } catch {
      throw new SettingError("CU_PROFILES_FILE", "Unreadable");
    }
    let data;
    try {
      data = JSON.parse(text);
    } catch {
      throw new SettingError("CU_PROFILES_FILE", "InvalidProfileFile");
    }
    const fields = ["APP_ORIGIN", "CU_DATABASE", "PORT", "LOG_LEVEL"];
    if (
      !data ||
      typeof data !== "object" ||
      Array.isArray(data) ||
      !Object.hasOwn(data, profile) ||
      Object.entries(data).some(
        ([name, entry]) =>
          !profiles.includes(name) ||
          !entry ||
          typeof entry !== "object" ||
          Array.isArray(entry) ||
          Object.entries(entry).some(
            ([key, value]) =>
              !fields.includes(key) || typeof value !== "string",
          ),
      )
    )
      throw new SettingError("CU_PROFILES_FILE", "InvalidProfileFile");
    values = data[profile];
  }
  const get = (key, fallback) => process.env[key] ?? values[key] ?? fallback;
  const origin = get("APP_ORIGIN");
  const database = get("CU_DATABASE", `${profile}.sqlite`);
  const port = get("PORT", "3000");
  const logLevel = get("LOG_LEVEL", "info");
  if (!origin) throw new SettingError("APP_ORIGIN", "Required");
  try {
    if (new URL(origin).origin !== origin) throw new Error();
  } catch {
    throw new SettingError("APP_ORIGIN", "InvalidOrigin");
  }
  if (!database) throw new SettingError("CU_DATABASE", "Required");
  if (!/^[0-9]{1,5}$/.test(port) || Number(port) < 1 || Number(port) > 65535)
    throw new SettingError("PORT", "InvalidPort");
  if (!levels.includes(logLevel))
    throw new SettingError("LOG_LEVEL", "InvalidLogLevel");
  return { profile, origin, database, port: Number(port), logLevel };
}

export function startupFailure(error) {
  const known = error instanceof SettingError || isSdkError(error);
  process.stderr.write(
    JSON.stringify({
      timestamp_ms: Date.now(),
      level: "error",
      event: "cu.host.failed",
      code:
        error instanceof SettingError
          ? "InvalidHostConfiguration"
          : isSdkError(error)
            ? error.code
            : "StartupFailed",
      field: known ? error.field : null,
      reason: known ? error.reason : null,
    }) + "\n",
  );
}

function writeEvent(profile, logLevel, event) {
  if (levels.indexOf(event.level) < levels.indexOf(logLevel)) return;
  process.stderr.write(
    JSON.stringify({ ...event, environment: profile }) + "\n",
  );
}

function logRequest(profile, logLevel, status, requestId, started) {
  const code =
    status >= 500
      ? "HostUnavailable"
      : status >= 400
        ? "RequestRejected"
        : null;
  writeEvent(profile, logLevel, {
    timestamp_ms: Date.now(),
    level: status >= 500 ? "error" : "debug",
    event: "http.request",
    request_id: requestId,
    status,
    code,
    duration_ms: Math.round(performance.now() - started),
  });
}

const escape = (value) =>
  value.replace(
    /[&<>"']/g,
    (char) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        char
      ],
  );
const headers = {
  "Cache-Control": "no-store",
  "Referrer-Policy": "no-referrer",
  "Content-Security-Policy":
    "default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'",
  "X-Content-Type-Options": "nosniff",
};
const SESSION_SECONDS = 3600;
// The browser keeps the cookie after the session ends. A cookie without an active session
// shows that someone left without logging out, so ClaveÚnica may still be open for them.
const COOKIE_SECONDS = 86400;
const cookie = (value, age) =>
  `__Host-cu_session=${value}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=${age}`;

const getCookie = (request, name) =>
  readCookie(request.headers.get("cookie"), name) ?? "";

function page(identity, csrf) {
  const content = identity
    ? `<p class="eyebrow">Sesión activa</p><h1>Hola, ${escape(identity.nombres.join(" ") || "persona autenticada")}</h1><p>Verificamos tu identidad en el servidor.</p><dl><dt>RUN</dt><dd>${escape(identity.run)}</dd></dl><form method="post" action="/auth/logout"><input type="hidden" name="csrf" value="${csrf}"><button class="secondary" type="submit">Cerrar sesión</button></form>`
    : `<p class="eyebrow">Ejemplo de integración</p><h1>Una identidad<br>para tu aplicación</h1><p>Ingresa con tu ClaveÚnica.<br>Tus datos viajan protegidos y las credenciales se quedan en el servidor.</p><a class="btn-cu" href="/auth/login" aria-label="Iniciar sesión con ClaveÚnica"><span class="cl-claveunica" aria-hidden="true"></span><span class="text">Iniciar sesión</span></a>`;
  return `<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>ClaveÚnica · SDK</title><link rel="stylesheet" href="/assets/cu/claveunica.css"><link rel="stylesheet" href="/example.css"></head><body><header><a href="/">cu<span> / sdk</span></a><span>Rust · Python · Bun · Node.js</span></header><main>${content}<footer>ClaveÚnica verifica tu identidad. Esta aplicación administra tu sesión.</footer></main></body></html>`;
}

/** The test harness injects a client from a separately built test addon; production reads no override. */
export function createHost({
  client,
  origin,
  database,
  authorize = () => true,
  identityOnly = false,
  profile = "development",
  logLevel = "info",
}) {
  if (!profiles.includes(profile) || !levels.includes(logLevel))
    throw new Error("Invalid logging configuration");
  // SQLite gives its -wal and -shm files the permissions of the database.
  closeSync(openSync(database, "a", 0o600));
  const db = new DB(database);
  db.exec("PRAGMA busy_timeout = 5000");
  db.exec(readFileSync(new URL("../schema.sql", import.meta.url), "utf8"));
  const securityHeaders = {
    ...headers,
    "Content-Security-Policy": `default-src 'self'; frame-ancestors 'none'; form-action 'self' ${new URL(client.logoutUrl()).origin}; base-uri 'none'`,
  };
  const prepare = (sql) => db.prepare(sql);
  const transaction = (operation) => {
    db.exec("BEGIN IMMEDIATE");
    try {
      const result = operation();
      db.exec("COMMIT");
      return result;
    } catch (error) {
      db.exec("ROLLBACK");
      throw error;
    }
  };
  const activeSession = (value) =>
    prepare("SELECT * FROM sessions WHERE key = ? AND expires_at > ?").get(
      digest(value),
      now(),
    );
  const auth = createFetchHandlers({
    client,
    maxConcurrentCallbacks: 32,
    store: {
      insert(flow) {
        return transaction(() => {
          prepare("DELETE FROM flows WHERE expires_at <= ?").run(now());
          // Evict the oldest flows instead of refusing: a global refusal lets
          // anonymous logins lock everyone out. Rate-limit /auth/login upstream.
          prepare(
            "DELETE FROM flows WHERE rowid IN (SELECT rowid FROM flows ORDER BY expires_at, rowid LIMIT max(0, (SELECT count(*) FROM flows) - 999))",
          ).run();
          prepare("INSERT INTO flows VALUES (?, ?, ?)").run(
            flow.key,
            flow.record,
            flow.expiresAt,
          );
          return true;
        });
      },
      take(key, time) {
        const flow = transaction(() =>
          prepare(
            "DELETE FROM flows WHERE key = ? AND expires_at > ? RETURNING record",
          ).get(key, time),
        );
        return flow ? { record: flow.record, context: null } : null;
      },
    },
    async onAuthenticated(identity, request) {
      if (!(await authorize(identity.run))) return { kind: "denied" };
      if (identityOnly) return { kind: "identity-only" };
      const session = random();
      transaction(() => {
        prepare("DELETE FROM sessions WHERE key = ? OR expires_at <= ?").run(
          digest(getCookie(request, "__Host-cu_session")),
          now(),
        );
        prepare("INSERT INTO sessions VALUES (?, ?, ?, ?)").run(
          digest(session),
          JSON.stringify(identity),
          random(),
          now() + SESSION_SECONDS,
        );
      });
      return { kind: "session", cookies: [cookie(session, COOKIE_SECONDS)] };
    },
    async onLogout(request) {
      if (
        request.headers.get("origin") !== origin ||
        !request.headers
          .get("content-type")
          ?.startsWith("application/x-www-form-urlencoded")
      )
        return { kind: "rejected", status: 403 };
      const chunks = [];
      let length = 0;
      for await (const chunk of request.body ?? []) {
        length += chunk.length;
        if (length > 1024) return { kind: "rejected", status: 413 };
        chunks.push(chunk);
      }
      const supplied = new URLSearchParams(
        Buffer.concat(chunks).toString("utf8"),
      ).getAll("csrf");
      const value = getCookie(request, "__Host-cu_session");
      const session = activeSession(value);
      // The local session has ended. CSRF has nothing left to protect.
      if (value && !session)
        return { kind: "logged-out", cookies: [cookie("", 0)] };
      if (
        !session ||
        supplied.length !== 1 ||
        Buffer.byteLength(supplied[0]) !== Buffer.byteLength(session.csrf) ||
        !timingSafeEqual(Buffer.from(supplied[0]), Buffer.from(session.csrf))
      )
        return { kind: "rejected", status: 403 };
      transaction(() =>
        prepare("DELETE FROM sessions WHERE key = ?").run(digest(value)),
      );
      return { kind: "logged-out", cookies: [cookie("", 0)] };
    },
    onEvent: (event) => writeEvent(profile, logLevel, event),
  });
  return async function handle(request) {
    const url = new URL(request.url);
    const authHandler = {
      "/auth/login": auth.login,
      "/auth/callback": auth.callback,
      "/auth/logout": auth.logout,
    }[url.pathname];
    if (authHandler && url.pathname !== "/auth/login")
      return authHandler(request);
    const started = performance.now();
    const requestId = random();
    let status = 503;
    let delegated = false;
    const respond = (body, result = 200, extra = {}) => {
      status = result;
      return new Response(body, {
        status,
        headers: { ...securityHeaders, ...extra, "X-Request-ID": requestId },
      });
    };
    const redirect = (destination, cookies = []) => {
      const response = respond(null, 303, { Location: destination });
      for (const value of cookies) response.headers.append("Set-Cookie", value);
      return response;
    };
    try {
      if (request.method === "GET" && url.pathname.startsWith("/assets/cu/")) {
        const name = url.pathname.slice("/assets/cu/".length);
        const types = {
          "claveunica.css": "text/css",
          "claveunica.js": "text/javascript",
          "assets/cu-blanco.svg": "image/svg+xml",
          "assets/roboto-latin-wght-normal.woff2": "font/woff2",
        };
        if (!Object.hasOwn(types, name))
          return respond("No encontramos esta página.", 404);
        return respond(
          readFileSync(new URL(`../../web/${name}`, import.meta.url)),
          200,
          { "Content-Type": types[name] },
        );
      }
      if (request.method === "GET" && url.pathname === "/example.css") {
        return respond(
          readFileSync(new URL("../example.css", import.meta.url)),
          200,
          { "Content-Type": "text/css" },
        );
      }
      const sessionValue = getCookie(request, "__Host-cu_session");
      const active = activeSession(sessionValue);
      if (
        request.method === "GET" &&
        ["/", "/auth/login"].includes(url.pathname) &&
        sessionValue &&
        !active
      )
        return redirect(client.logoutUrl(), [cookie("", 0)]);
      if (authHandler) {
        delegated = true;
        return authHandler(request);
      }
      if (request.method === "GET" && url.pathname === "/auth/session")
        return respond(active ? active.identity : "null", active ? 200 : 401, {
          "Content-Type": "application/json",
        });
      if (request.method === "GET" && url.pathname === "/")
        return respond(
          page(active ? JSON.parse(active.identity) : null, active?.csrf),
          200,
          {
            "Content-Type": "text/html; charset=utf-8",
            "Referrer-Policy": "same-origin",
          },
        );
      return respond("No encontramos esta página.", 404);
    } catch {
      return respond(
        "El servicio no está disponible. Inténtalo de nuevo en unos minutos.",
        503,
      );
    } finally {
      if (!delegated) logRequest(profile, logLevel, status, requestId, started);
    }
  };
}

export function fromEnvironment(config = configuration(), checkOnly = false) {
  const { origin } = config;
  const client = new Client({
    clientId: process.env.CU_CLIENT_ID ?? "",
    clientSecret: process.env.CU_CLIENT_SECRET ?? "",
    redirectUri: origin + "/auth/callback",
    postLogoutUri: origin + "/",
  });
  if (checkOnly) {
    process.stdout.write(
      JSON.stringify({
        event: "cu.config.valid",
        environment: config.profile,
      }) + "\n",
    );
    return null;
  }
  return createHost({
    ...config,
    client,
    identityOnly: process.env.CU_IDENTITY_ONLY === "1",
  });
}
