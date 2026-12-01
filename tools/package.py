"""Assemble npm prebuilds without publishing. Missing targets fail a release build."""

import argparse
import hashlib
import json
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
    for name in ("index.js", "browser.js", "LICENSE", "README.md"):
        shutil.copy2(ROOT / "sdk-js" / name, wrapper / name)
    for name in ("index.d.ts", "binding.cjs"):
        shutil.copy2(native_dir / name, wrapper / name)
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
    for manifest in sorted((wrapper / "npm").glob("*/package.json")):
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
        "native_dir", type=Path, help="All seven production .node files, binding.cjs and index.d.ts"
    )
    parser.add_argument("--output", type=Path, default=ROOT / "dist/npm")
    args = parser.parse_args()
    version = json.loads((ROOT / "sdk-js/package.json").read_text())["version"]
    import tomllib

    assert (
        tomllib.loads((ROOT / "Cargo.toml").read_text())["workspace"]["package"]["version"]
        == version
    )
    assert (
        tomllib.loads((ROOT / "sdk-uniffi/pyproject.toml").read_text())["project"]["version"]
        == version
    )
    assert json.loads((ROOT / "web/package.json").read_text())["version"] == version
    assert "forTesting" not in (args.native_dir / "index.d.ts").read_text(), (
        "test bindings cannot ship"
    )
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
