import {
  Client,
  ErrorCode,
  isSdkError,
  readCookie,
  validateRun,
} from "claveunica-server";
import * as sdk from "claveunica-server";
import assert from "node:assert/strict";
import { createInterface } from "node:readline";

const clients = new Map();
const callbacks = new Map();
let serial = 0;
const identity = (person) => ({
  run: person.run,
  nombres: person.nombres,
  apellidos: person.apellidos,
  password_update_required: person.passwordUpdateRequired,
});
const failure = (error) => {
  assert(isSdkError(error));
  assert.equal(ErrorCode[error.code], error.code);
  return {
    error: error.code,
    message: error.message,
    field: error.field,
    reason: error.reason,
  };
};

const hostile = new Error("ordinary");
Object.defineProperty(hostile, "name", {
  get() {
    throw new Error("getter");
  },
});
for (const value of [
  hostile,
  null,
  undefined,
  {},
  new Error("ordinary"),
  { code: "InvalidState" },
])
  assert.equal(isSdkError(value), false);

const options = {
  clientId: "id",
  clientSecret: "secret",
  redirectUri: "https://example.gob.cl/auth/callback",
  postLogoutUri: "https://example.gob.cl/",
};
const typed = new Client(options);
const login = typed.beginLogin();
const bound = typed.bindCallbackFromCookies(
  new URL(login.authorizationUrl()).search.slice(1) + "&error=denied",
  login.setCookie().split(";", 1)[0],
);
const wrong = { value: "WRONG_TYPE_SENTINEL" };
for (const call of [
  ...Object.keys(options).map(
    (name) => () => new Client({ ...options, [name]: wrong }),
  ),
  () => new Client({ ...options, clientSecret: ["WRONG_TYPE_SENTINEL"] }),
  () =>
    new Client({
      ...options,
      clientSecret: Buffer.from("WRONG_TYPE_SENTINEL"),
    }),
  () => new Client({ ...options, cookieName: wrong }),
  () => new Client({ ...options, providerOrigin: wrong }),
  () => new Client({ ...options, flowLifetimeSeconds: 600.5 }),
  () => new Client({ ...options, providerTimeoutSeconds: "2" }),
  () => new Client({ ...options, providerTimeoutSeconds: 2 ** 32 + 1 }),
  () => new Client({ ...options, additionalPostLogoutUris: [wrong] }),
  () =>
    new Client({
      ...options,
      additionalPostLogoutUris: "WRONG_TYPE_SENTINEL",
    }),
  () => new Client("WRONG_TYPE_SENTINEL"),
  () => typed.bindCallbackFromCookies(wrong, null),
  () => typed.bindCallbackFromCookies("", wrong),
  () => typed.completeLogin(wrong, "record"),
  () => typed.completeLogin(bound, wrong),
  () => typed.logoutUrlTo(wrong),
  () => readCookie(wrong, "name"),
  () => readCookie("a=1", wrong),
  () => validateRun(wrong),
])
  assert.throws(
    call,
    (error) =>
      error instanceof Error && !/WRONG_TYPE|87,82,79/.test(String(error)),
  );
assert.equal(readCookie(null, "name"), null);
// Cover every exported function, so a new one cannot repeat a rejected value either.
const functions = [
  ...Object.values(sdk).filter((value) => typeof value === "function"),
  ...[typed, login, bound].flatMap((object) =>
    Object.getOwnPropertyNames(Object.getPrototypeOf(object))
      .filter((name) => name !== "constructor")
      .map((name) => object[name].bind(object)),
  ),
];
assert(functions.length > 10);
const values = ["", null, wrong, bound];
for (const call of functions)
  for (const first of values)
    for (const second of values)
      for (const third of values)
        try {
          await call(first, second, third);
        } catch (error) {
          assert(!String(error).includes("WRONG_TYPE"), String(error));
        }

async function execute(input) {
  const client = clients.get(input.client);
  switch (input.op) {
    case "new": {
      const settings = {
        clientId: input.clientId,
        clientSecret: input.secret,
        redirectUri: input.redirect,
        postLogoutUri: input.logout,
        additionalPostLogoutUris: input.additionalLogoutUris,
        cookieName: input.cookieName,
        providerOrigin: input.providerOrigin,
        flowLifetimeSeconds: input.flowLifetimeSeconds,
        providerTimeoutSeconds: input.providerTimeoutSeconds,
      };
      const value = input.origin
        ? Client.forTesting(settings, input.origin, input.time)
        : new Client(settings);
      clients.set(++serial, value);
      return {
        client: serial,
        testApi: typeof Client.forTesting === "function",
      };
    }
    case "cookie":
      return { value: readCookie(input.header, "__Host-cu_state") };
    case "run":
      return { run: validateRun(input.value) };
    case "begin": {
      const login = client.beginLogin();
      return {
        url: login.authorizationUrl(),
        cookie: login.setCookie(),
        key: login.storageKey(),
        expiry: login.expiresAt(),
        record: login.serverRecord(),
        implicit: JSON.stringify(login),
      };
    }
    case "bind": {
      const value = client.bindCallbackFromCookies(input.query, input.cookie);
      callbacks.set(++serial, value);
      return {
        callback: serial,
        key: value.storageKey(),
        implicit: JSON.stringify(value),
      };
    }
    case "complete":
      return identity(
        await client.completeLogin(callbacks.get(input.callback), input.record),
      );
    case "race":
      return {
        results: await Promise.all(
          [0, 1].map(() =>
            client
              .completeLogin(callbacks.get(input.callback), input.record)
              .then(identity, failure),
          ),
        ),
      };
    case "responsive": {
      let ticks = 0;
      const interval = setInterval(() => ticks++, 5);
      try {
        const pending = client.completeLogin(
          callbacks.get(input.callback),
          input.record,
        );
        callbacks.delete(input.callback);
        clients.delete(input.client);
        globalThis.gc?.();
        return { ...identity(await pending), ticks };
      } finally {
        clearInterval(interval);
      }
    }
    case "logout":
      return { url: client.logoutUrl(), cookie: client.clearCookie() };
    case "logoutTo":
      return { url: client.logoutUrlTo(input.destination) };
    default:
      throw new Error("Unknown test operation");
  }
}

for await (const line of createInterface({ input: process.stdin })) {
  try {
    console.log(JSON.stringify(await execute(JSON.parse(line))));
  } catch (error) {
    console.log(JSON.stringify(failure(error)));
  }
}
