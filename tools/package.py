"""Assemble npm prebuilds without publishing. Missing targets fail a release build."""

import argparse
import hashlib
import json
import re
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "sdk-js/node_modules/@napi-rs/cli/dist/cli.js"


def run(command, cwd):
    command = list(map(str, command))
    command[0] = shutil.which(command[0]) or command[0]
    subprocess.run(command, cwd=cwd, check=True)


def pack_npm(native_dir, output, require_all=True):
    output = Path(output).resolve()
    wrapper = output / "wrapper"
    wrapper.mkdir(parents=True, exist_ok=True)
    for name in ("index.js", "binding.cjs", "browser.js", "LICENSE", "README.md"):
        shutil.copy2(ROOT / "sdk-js" / name, wrapper / name)
    shutil.copy2(native_dir / "index.d.ts", wrapper / "index.d.ts")
    package = json.loads((ROOT / "sdk-js/package.json").read_text())
    package["files"].remove("*.node")
    (wrapper / "package.json").write_text(json.dumps(package, indent=2) + "\n")
    shutil.copy2(ROOT / "sdk-js/fetch.ts", wrapper / "fetch.ts")
    run(
        [
            "node",
            ROOT / "sdk-js/node_modules/typescript/bin/tsc",
            "fetch.ts",
            "--strict",
            "--target",
            "es2022",
            "--module",
            "nodenext",
            "--declaration",
        ],
        wrapper,
    )
    run(["node", CLI, "create-npm-dirs", "--npm-dir", "npm"], wrapper)
    natives = []
    dependencies = {}
    manifests = sorted((wrapper / "npm").glob("*/package.json"))
    published = {json.loads(manifest.read_text())["name"] for manifest in manifests}
    loader = (wrapper / "binding.cjs").read_text()
    requested = set(re.findall(r'require\("([^"./][^"/]*)', loader))
    if requested != published:
        raise ValueError(f"The loader and the published packages differ: {requested ^ published}")
    for manifest in manifests:
        metadata = json.loads(manifest.read_text())
        binary = native_dir / metadata["main"]
        if not binary.exists():
            if require_all:
                raise FileNotFoundError(f"Required release prebuild missing: {binary.name}")
            continue
        dependencies[metadata["name"]] = package["version"]
        shutil.copy2(binary, manifest.parent / binary.name)
        shutil.copy2(ROOT / "LICENSE", manifest.parent / "LICENSE")
        run(["npm", "pack", "--ignore-scripts", "--pack-destination", output], manifest.parent)
        natives.append(output / f"{metadata['name']}-{metadata['version']}.tgz")
    if not natives:
        raise ValueError("No native prebuilds found")
    # Registry specs suit only the complete release. Local candidates install their native
    # tgz directly; a registry spec would let npm/bun fetch an unowned name (bun nests it).
    if require_all:
        package["optionalDependencies"] = dependencies
    (wrapper / "package.json").write_text(json.dumps(package, indent=2) + "\n")
    run(["npm", "pack", "--ignore-scripts", "--pack-destination", output], wrapper)
    return natives


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "native_dir", type=Path, help="All seven production .node files and index.d.ts"
    )
    parser.add_argument("--output", type=Path, default=ROOT / "dist/npm")
    args = parser.parse_args()
    version = json.loads((ROOT / "sdk-js/package.json").read_text())["version"]
    import tomllib

    # Python removes assert statements under -O, so these raise.
    versions = {
        version,
        tomllib.loads((ROOT / "Cargo.toml").read_text())["workspace"]["package"]["version"],
        tomllib.loads((ROOT / "sdk-uniffi/pyproject.toml").read_text())["project"]["version"],
        json.loads((ROOT / "web/package.json").read_text())["version"],
    }
    if len(versions) != 1:
        raise ValueError(f"Package versions differ: {versions}")
    for file in (args.native_dir / "index.d.ts", *args.native_dir.glob("*.node")):
        if b"forTesting" in file.read_bytes():
            raise ValueError(f"Test bindings cannot ship: {file.name}")
    # An earlier package left here would get a checksum and ship.
    args.output.mkdir(parents=True)
    pack_npm(args.native_dir, args.output)
    run(
        ["npm", "pack", "--ignore-scripts", "--pack-destination", args.output.resolve()],
        ROOT / "web",
    )
    files = sorted(args.output.glob("*.tgz"))
    (args.output / "SHA256SUMS").write_text(
        "".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in files)
    )


if __name__ == "__main__":
    main()
