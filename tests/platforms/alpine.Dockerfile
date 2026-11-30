FROM alpine:3.23.2
RUN apk add --no-cache bash build-base curl nodejs npm python3 py3-pip unzip libstdc++ patchelf
ENV PATH="/root/.cargo/bin:/root/.bun/bin:/opt/tools/bin:$PATH"
RUN curl --proto '=https' --tlsv1.2 -fsSL https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain 1.94.0 \
    && curl -fsSL https://bun.com/install | bash -s 'bun-v1.4.4' \
    && python3 -m venv /opt/tools \
    && pip install --no-cache-dir maturin==1.11.5
ENV RUSTFLAGS="-C target-feature=-crt-static"
# NAPI-RS otherwise selects a cross-linker even on native ARM64 Alpine.
ENV CARGO_TARGET_AARCH64_UNKNOWN_LINUX_MUSL_LINKER=cc
WORKDIR /work
COPY . .
RUN npm ci --prefix sdk-js
CMD ["bash", "-ec", "cargo test --workspace --all-targets --locked; python3 tests/verify.py --release"]
