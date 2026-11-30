import { Client } from "../examples/javascript/node_modules/claveunica-server/index.js";
import { configuration, createHost } from "../examples/javascript/host.js";

const { serve } = await import(
  globalThis.Bun
    ? "../examples/javascript/bun.js"
    : "../examples/javascript/node.js"
);

const config = configuration();
const { origin } = config;
const client = Client.forTesting(
  {
    clientId: "synthetic-client",
    clientSecret: process.env.CU_CLIENT_SECRET,
    redirectUri: origin + "/auth/callback",
    postLogoutUri: origin + "/",
  },
  process.env.CU_TEST_PROVIDER,
);
const handle = createHost({
  ...config,
  client,
  authorize: (run) =>
    !process.env.CU_ALLOWED_RUN || run === process.env.CU_ALLOWED_RUN,
  identityOnly: process.env.CU_IDENTITY_ONLY === "1",
});
serve(handle, config.port);
