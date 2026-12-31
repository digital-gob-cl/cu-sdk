#!/usr/bin/env bash
# Install the pinned tools of a release image. The argument is gnu or musl.
# SHA256SUMS covers x64 and ARM64. An update changes the version here and its sums there.
set -euo pipefail
cd "$(dirname "$0")"
libc=$1
arch=$(uname -m)

download() {
  curl --proto '=https' --tlsv1.2 -fsSL "$2" -o "$1"
  grep "  $1\$" SHA256SUMS | sha256sum -c -
}

rustup=rustup-init-$arch-$libc
download "$rustup" "https://static.rust-lang.org/rustup/archive/1.29.4/$arch-unknown-linux-$libc/rustup-init"
chmod +x "$rustup"
"./$rustup" -y --profile minimal --default-toolchain 1.94.0

bun=bun-linux-${arch/x86_64/x64}
if [[ $libc == musl ]]; then bun+=-musl; fi
download "$bun.zip" "https://github.com/oven-sh/bun/releases/download/bun-v1.4.4/$bun.zip"
unzip -q "$bun.zip"
install -D "$bun/bun" /root/.bun/bin/bun

# Alpine has its own Node.js package. Node.js publishes no official musl build.
if [[ $libc == gnu ]]; then
  node=node-v22.22.0-linux-$([[ $arch == x86_64 ]] && echo x64 || echo arm64).tar.gz
  download "$node" "https://nodejs.org/dist/v22.22.0/$node"
  tar -xzf "$node" --strip-components=1 -C /usr/local
fi
