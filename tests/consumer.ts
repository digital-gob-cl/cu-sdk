import {
  Client,
  ErrorCode,
  isSdkError,
  readCookie,
  type Identity,
  type ClientOptions,
  type SdkError,
} from "claveunica-server";
import {
  createFetchHandlers,
  type FlowStore,
  type LoginResult,
} from "claveunica-server/fetch";

const options: ClientOptions = {
  clientId: "synthetic-client",
  clientSecret: "synthetic-secret",
  redirectUri: "https://example.gob.cl/auth/callback",
  postLogoutUri: "https://example.gob.cl/",
  additionalPostLogoutUris: ["https://example.gob.cl/auth/denied"],
  providerOrigin: "https://accounts.example.gob.cl",
  flowLifetimeSeconds: 1800,
  providerTimeoutSeconds: 2,
};
const client = new Client(options);
const deniedLogout: string = client.logoutUrlTo("https://example.gob.cl/auth/denied");
void deniedLogout;
// @ts-expect-error Positional credentials must not silently remain accepted.
new Client("id", "secret", options.redirectUri, options.postLogoutUri);
// @ts-expect-error A secret is required.
new Client({
  clientId: "id",
  redirectUri: options.redirectUri,
  postLogoutUri: options.postLogoutUri,
});
const login = client.beginLogin();
const stored: string = login.serverRecord();
const bound = client.bindCallbackFromCookies(
  "state=untrusted&code=untrusted",
  new Headers().get("cookie"),
);
const session: string | null = readCookie("__Host-app=value", "__Host-app");
void session;
const existingIdentity: Identity = { run: "12345678-5", nombres: [], apellidos: [] };
void existingIdentity;
const identity: Promise<Identity> = client.completeLogin(bound, stored);
void identity.then((person) => person.run);
void identity.then((person): boolean | undefined => person.passwordUpdateRequired);

function handleFailure(error: unknown) {
  if (isSdkError(error) && error.code === ErrorCode.InvalidConfiguration) {
    const field: string | null | undefined = error.field;
    const reason: string | null | undefined = error.reason;
    return { field, reason };
  }
  throw error;
}
void identity.catch(handleFailure);

const diagnostic: SdkError = {
  code: ErrorCode.ProviderRejected,
  message: "provider rejected the request",
  field: null,
  reason: null,
};
void diagnostic;

declare const store: FlowStore<{ membership: string }>;
const auth = createFetchHandlers({
  client,
  store,
  maxConcurrentCallbacks: 16,
  async onAuthenticated(person, request, context) {
    const run: string = person.run;
    const membership: string = context.membership;
    void [run, membership, request.headers];
    // @ts-expect-error Context must retain the application's type.
    const missing: number = context.membership;
    void missing;
    return { kind: "denied" };
  },
  onLogout: () => ({ kind: "rejected", status: 403 }),
  onEvent: (event) => {
    // @ts-expect-error Event sinks cannot mutate the supplied record.
    event.code = "HostUnavailable";
    // @ts-expect-error No raw request, identity or token is in telemetry.
    void event.identity;
  },
});
const response: Promise<Response> = auth.login(
  new Request("https://example.gob.cl/auth/login"),
);
void response;
// @ts-expect-error Successful session creation must explicitly return its cookies.
const incomplete: LoginResult = { kind: "session" };
void incomplete;
