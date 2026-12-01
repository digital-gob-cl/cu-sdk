import { isSdkError, type Client, type Identity, ErrorCode } from "./index.js";

/** Sensitive server-only input. Insert without overwriting, then commit. */
export interface PendingFlow {
  key: string;
  record: string;
  /** Unix seconds, not JavaScript milliseconds. */
  expiresAt: number;
}

export interface FlowStore<Context> {
  /** Resolve true only after commit; false means capacity/conflict. Never log the input. */
  insert(flow: PendingFlow, request: Request): boolean | Promise<boolean>;
  /** Atomically take an unexpired record AND its application context; resolve only after commit. */
  take(
    key: string,
    now: number,
  ):
    | { record: string; context: Context }
    | null
    | Promise<{ record: string; context: Context } | null>;
}

/** Authorize first. Return session cookies only after the application's transaction commits. */
export type LoginResult =
  | { kind: "session"; cookies: string[] }
  | { kind: "identity-only" }
  | { kind: "denied" };

/** Validate exact Origin and session CSRF before invalidation; never report an uncertain commit. */
export type LogoutResult =
  | { kind: "logged-out"; cookies: string[] }
  | { kind: "rejected"; status: 403 | 413 };

export interface AuthEvent {
  timestamp_ms: number;
  level: "info" | "warn" | "error";
  event:
    | "cu.login.started"
    | "cu.login.succeeded"
    | "cu.login.failed"
    | "cu.logout.succeeded"
    | "cu.logout.failed";
  request_id: string;
  status: number;
  code:
    | ErrorCode
    | "Busy"
    | "AuthorizationDenied"
    | "RequestRejected"
    | "HostUnavailable"
    | null;
  duration_ms: number;
}

export interface FetchOptions<Context> {
  client: Client;
  store: FlowStore<Context>;
  onAuthenticated(
    identity: Identity,
    request: Request,
    context: Context,
  ): LoginResult | Promise<LoginResult>;
  onLogout(request: Request): LogoutResult | Promise<LogoutResult>;
  /** Per-handler-instance bound, with no waiting queue. The host also owns aggregate limits. */
  maxConcurrentCallbacks: number;
  /** Optional safe event sink. Throws/rejections never change an authentication result. */
  onEvent?(event: Readonly<AuthEvent>): void | Promise<void>;
}

/** Copy once, then check the copy: getters, holes and Array subclasses cannot change it. */
function cookieList(value: unknown): string[] {
  const cookies = Array.isArray(value) ? Array.from(value) : null;
  if (!cookies || !cookies.every((cookie) => typeof cookie === "string"))
    throw new TypeError("Invalid cookies");
  return cookies;
}

export interface FetchHandlers {
  login(request: Request): Promise<Response>;
  callback(request: Request): Promise<Response>;
  logout(request: Request): Promise<Response>;
}

/**
 * Mount login/callback as GET and logout as POST on the application's routes.
 * Mount callback at the client's exact registered URI. Session success returns to `/`;
 * denial, identity-only success and browser-bound protocol failures visit provider logout.
 * onLogout owns exact-Origin/CSRF checks and committed local invalidation.
 * No environment loading, session store, endpoint override or global logger is installed.
 */
export function createFetchHandlers<Context>(
  options: FetchOptions<Context>,
): FetchHandlers {
  const {
    client,
    store,
    onAuthenticated,
    onLogout,
    maxConcurrentCallbacks,
    onEvent,
  } = options;
  if (
    !Number.isSafeInteger(maxConcurrentCallbacks) ||
    maxConcurrentCallbacks < 1
  ) {
    throw new TypeError(
      "maxConcurrentCallbacks must be a positive safe integer",
    );
  }
  const clearCookie = client.clearCookie();
  const cookieName = clearCookie.slice(0, clearCookie.indexOf("="));
  const logoutUrl = client.logoutUrl();
  let inFlight = 0;

  async function handle(
    operation: "login" | "callback" | "logout",
    request: Request,
  ): Promise<Response> {
    const started = performance.now();
    const requestId = crypto.randomUUID();
    let code: AuthEvent["code"] = null;
    let status = 503;
    const respond = (
      body: string | null,
      result: number,
      cookies: string[] = [],
      location?: string,
    ) => {
      status = result;
      const response = new Response(body, {
        status,
        headers: {
          "Cache-Control": "no-store",
          "Referrer-Policy": "no-referrer",
          "Content-Security-Policy":
            "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
          "X-Content-Type-Options": "nosniff",
          "X-Request-ID": requestId,
          ...(location ? { Location: location } : {}),
        },
      });
      for (const cookie of cookies)
        response.headers.append("Set-Cookie", cookie);
      return response;
    };
    const providerLogout = () => respond(null, 303, [clearCookie], logoutUrl);
    try {
      const method = operation === "logout" ? "POST" : "GET";
      if (request.method !== method) {
        const response = respond("Method not allowed", 405);
        response.headers.set("Allow", method);
        return response;
      }
      if (operation === "login") {
        const login = client.beginLogin();
        const inserted = await store.insert(
          {
            key: login.storageKey(),
            record: login.serverRecord(),
            expiresAt: login.expiresAt(),
          },
          request,
        );
        if (!inserted) {
          code = "Busy";
          return respond("Try again later", 503);
        }
        return respond(
          null,
          303,
          [login.setCookie()],
          login.authorizationUrl(),
        );
      }
      if (operation === "logout") {
        const result = await onLogout(request);
        const kind = result.kind;
        if (kind === "rejected") {
          const rejected = result.status;
          if (rejected === 403 || rejected === 413)
            return respond("Forbidden", rejected);
        }
        // Anything else is a host contract violation: never claim logout.
        if (kind !== "logged-out") throw new TypeError("Invalid logout result");
        const cookies = cookieList(result.cookies);
        return respond(null, 303, [...cookies, clearCookie], logoutUrl);
      }

      let callback;
      try {
        const cookies = (request.headers.get("cookie") ?? "")
          .split(";")
          .map((value) => value.trim())
          .filter((value) => value.startsWith(cookieName + "="));
        callback = client.bindCallback(
          new URL(request.url).search.slice(1),
          cookies.length === 1 ? cookies[0].slice(cookieName.length + 1) : "",
        );
      } catch (error) {
        code = isSdkError(error) ? error.code : "RequestRejected";
        return respond("Invalid callback", 403);
      }
      if (inFlight >= maxConcurrentCallbacks) {
        code = "Busy";
        return respond("Try again later", 503);
      }
      inFlight++;
      try {
        const flow = await store.take(
          callback.storageKey(),
          Math.floor(Date.now() / 1000),
        );
        if (!flow) {
          code = ErrorCode.ExpiredOrUsedFlow;
          return providerLogout();
        }
        let identity;
        try {
          identity = await client.completeLogin(callback, flow.record);
        } catch (error) {
          code = isSdkError(error) ? error.code : "HostUnavailable";
          return providerLogout();
        }
        const result = await onAuthenticated(identity, request, flow.context);
        const kind = result.kind;
        if (kind === "session") {
          const cookies = cookieList(result.cookies);
          return respond(null, 303, [clearCookie, ...cookies], "/");
        }
        if (kind === "denied") code = "AuthorizationDenied";
        else if (kind !== "identity-only")
          throw new TypeError("Invalid login result");
        return providerLogout();
      } finally {
        inFlight--;
      }
    } catch (error) {
      // Only SDK errors carry safe categories. Arbitrary host exceptions remain private.
      code = isSdkError(error) ? error.code : "HostUnavailable";
      return respond("Service unavailable", 503);
    } finally {
      code ??= status >= 400 ? "RequestRejected" : null;
      const event: AuthEvent = {
        timestamp_ms: Date.now(),
        level: status >= 500 ? "error" : code ? "warn" : "info",
        event:
          operation === "logout"
            ? code
              ? "cu.logout.failed"
              : "cu.logout.succeeded"
            : code
              ? "cu.login.failed"
              : operation === "login"
                ? "cu.login.started"
                : "cu.login.succeeded",
        request_id: requestId,
        status,
        code,
        duration_ms: Math.round(performance.now() - started),
      };
      try {
        void Promise.resolve(onEvent?.(Object.freeze(event))).catch(() => {});
      } catch {
        // Observability must not undo committed operations or hide their responses.
      }
    }
  }
  return {
    login: (request) => handle("login", request),
    callback: (request) => handle("callback", request),
    logout: (request) => handle("logout", request),
  };
}
