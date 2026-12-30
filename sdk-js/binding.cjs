const { version } = require("./package.json");

// Name only packages that claveunica-server publishes. When a project has no node_modules, Bun
// downloads and runs the name it asks for, so anyone who registers an unowned name could run code
// here. tools/package.py checks the list. Bundlers need literal require calls.
const platforms = {
  "darwin-arm64": [
    [
      () => require("claveunica-server-darwin-arm64/package.json"),
      () => require("claveunica-server-darwin-arm64"),
    ],
  ],
  "darwin-x64": [
    [
      () => require("claveunica-server-darwin-x64/package.json"),
      () => require("claveunica-server-darwin-x64"),
    ],
  ],
  "linux-arm64": [
    [
      () => require("claveunica-server-linux-arm64-gnu/package.json"),
      () => require("claveunica-server-linux-arm64-gnu"),
    ],
    [
      () => require("claveunica-server-linux-arm64-musl/package.json"),
      () => require("claveunica-server-linux-arm64-musl"),
    ],
  ],
  "linux-x64": [
    [
      () => require("claveunica-server-linux-x64-gnu/package.json"),
      () => require("claveunica-server-linux-x64-gnu"),
    ],
    [
      () => require("claveunica-server-linux-x64-musl/package.json"),
      () => require("claveunica-server-linux-x64-musl"),
    ],
  ],
  "win32-x64": [
    [
      () => require("claveunica-server-win32-x64-msvc/package.json"),
      () => require("claveunica-server-win32-x64-msvc"),
    ],
  ],
};

function load() {
  const platform = `${process.platform}-${process.arch}`;
  if (!Object.hasOwn(platforms, platform))
    throw new Error(
      `claveunica-server has no native binding for ${platform}. Its README lists the supported platforms.`,
    );
  const reasons = [];
  for (const [manifest, binding] of platforms[platform]) {
    try {
      const found = manifest().version;
      if (found !== version)
        throw new Error(`Expected native binding ${version}, found ${found}`);
      return binding();
    } catch (error) {
      reasons.push(error.message.split("\n", 1)[0]);
    }
  }
  throw new Error(
    `Cannot load the native binding of claveunica-server for ${platform}. Install the project's dependencies again. ${reasons.join("; ")}`,
  );
}

module.exports = load();
