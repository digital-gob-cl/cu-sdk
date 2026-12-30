import { createServer } from "node:http";
import { Readable } from "node:stream";
import { configuration, fromEnvironment, startupFailure } from "./host.js";

export function serve(handle, port) {
  return createServer(async (incoming, outgoing) => {
    // Request throws on TRACE. Node answers CONNECT itself.
    if (incoming.method === "TRACE") {
      outgoing.writeHead(405, { Allow: "GET, POST" }).end();
      return;
    }
    try {
      // new URL(target, base) reads "//x" as a host and "\" as "/". Keep the path as
      // text so routing sees what the proxy matched, and keep the query raw for the SDK.
      const target = incoming.url.replace(/^\/?([^?]*)/, (_, path) =>
        path.replaceAll("\\", "%5C"),
      );
      const request = new Request("http://127.0.0.1/" + target, {
        method: incoming.method,
        headers: incoming.headers,
        ...(incoming.method !== "GET" && incoming.method !== "HEAD"
          ? { body: Readable.toWeb(incoming), duplex: "half" }
          : {}),
      });
      const response = await handle(request);
      const body = Buffer.from(await response.arrayBuffer());
      outgoing.writeHead(response.status, {
        ...Object.fromEntries(response.headers),
        // An unread body pauses the socket; close it instead of leaving it stuck.
        ...(incoming.complete ? {} : { connection: "close" }),
        "set-cookie": response.headers.getSetCookie(),
      });
      outgoing.end(body);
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
