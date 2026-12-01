FROM rockylinux:8.10
ARG NODE_ARCH=x64
RUN dnf install -y gcc gcc-c++ make curl git unzip tar gzip python3.11 python3.11-pip \
    && dnf clean all
ENV PATH="/root/.cargo/bin:/root/.bun/bin:/opt/tools/bin:$PATH"
RUN curl --proto '=https' --tlsv1.2 -fsSL https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain 1.94.0 \
    && curl -fsSL https://bun.com/install | bash -s 'bun-v1.4.4' \
    && curl -fsSL "https://nodejs.org/dist/v22.22.0/node-v22.22.0-linux-${NODE_ARCH}.tar.gz" | tar -xz --strip-components=1 -C /usr/local \
    && python3.11 -m venv /opt/tools \
    && pip install --no-cache-dir maturin==1.11.5 patchelf==0.17.2.4
WORKDIR /work
COPY . .
RUN npm ci --prefix sdk-js
CMD ["bash", "-ec", "cargo test --workspace --all-targets --locked; python tests/verify.py --release"]
