import {
  Client,
  ErrorCode,
  isSdkError,
  readCookie,
  validateRun,
} from "claveunica-server";
import assert from "node:assert/strict";
import { createInterface } from "node:readline";

const clients = new Map();
const callbacks = new Map();
let serial = 0;
const identity = (person) => ({
  run: person.run,
  nombres: person.nombres,
  apellidos: person.apellidos,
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

for (const value of [
  null,
  undefined,
  {},
  new Error("ordinary"),
  { code: "InvalidState" },
])
  assert.equal(isSdkError(value), false);

async function execute(input) {
  const client = clients.get(input.client);
  switch (input.op) {
    case "new": {
      const options = {
        clientId: input.clientId,
        clientSecret: input.secret,
        redirectUri: input.redirect,
        postLogoutUri: input.logout,
        additionalPostLogoutUris: input.additionalLogoutUris,
        cookieName: input.cookieName,
      };
      const value = input.origin
        ? Client.forTesting(options, input.origin, input.time)
        : new Client(options);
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
