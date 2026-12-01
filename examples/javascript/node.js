import { createServer } from "node:http";
import { Readable } from "node:stream";
import { configuration, fromEnvironment, startupFailure } from "./host.js";

export function serve(handle, port) {
  return createServer(async (incoming, outgoing) => {
    try {
      const request = new Request(new URL(incoming.url, "http://127.0.0.1"), {
        method: incoming.method,
        headers: incoming.headers,
        ...(incoming.method !== "GET" && incoming.method !== "HEAD"
          ? { body: Readable.toWeb(incoming), duplex: "half" }
          : {}),
      });
      const response = await handle(request);
      outgoing.writeHead(response.status, {
        ...Object.fromEntries(response.headers),
        "set-cookie": response.headers.getSetCookie(),
      });
      outgoing.end(Buffer.from(await response.arrayBuffer()));
    } catch {
      outgoing.writeHead(503);
      outgoing.end();
    }
  })
    .on("error", () => {
      startupFailure();
      process.exitCode = 1;
    })
    .listen(port, "127.0.0.1");
}

if (import.meta.url === new URL(process.argv[1], "file:").href) {
  try {
    const args = process.argv.slice(2);
    if (args.length && !(args.length === 1 && args[0] === "--check-config"))
      throw new Error("Unknown argument");
    const config = configuration();
    const handle = fromEnvironment(config, args.length === 1);
    if (handle) serve(handle, config.port);
  } catch (error) {
    startupFailure(error);
    process.exitCode = 1;
  }
}
