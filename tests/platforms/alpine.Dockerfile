FROM alpine:3.23.2@sha256:865b95f46d98cf867a156fe4a135ad3fe50d2056aa3f25ed31662dff6da4eb62
RUN apk add --no-cache bash build-base curl nodejs npm python3 py3-pip unzip libstdc++ patchelf
ENV PATH="/root/.cargo/bin:/root/.bun/bin:/opt/tools/bin:$PATH"
COPY tests/platforms/install.sh tests/platforms/SHA256SUMS tools/requirements/build.txt /tmp/tools/
RUN bash /tmp/tools/install.sh musl \
    && python3 -m venv /opt/tools \
    && pip install --no-cache-dir -r /tmp/tools/build.txt
ENV RUSTFLAGS="-C target-feature=-crt-static"
# NAPI-RS otherwise selects a cross-linker even on native ARM64 Alpine.
ENV CARGO_TARGET_AARCH64_UNKNOWN_LINUX_MUSL_LINKER=cc
WORKDIR /work
COPY . .
RUN npm ci --prefix sdk-js
CMD ["bash", "-ec", "cargo test --workspace --all-targets --locked; python3 tests/verify.py --release"]
