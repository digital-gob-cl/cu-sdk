import { configuration, fromEnvironment, startupFailure } from "./host.js";

export function serve(handle, port) {
  return Bun.serve({
    hostname: "127.0.0.1",
    port,
    // Bun builds request.url from the Host header, so an invalid one gives an invalid URL.
    fetch: (request) =>
      URL.canParse(request.url)
        ? handle(request)
        : new Response(null, { status: 400 }),
  });
}

if (import.meta.main) {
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
