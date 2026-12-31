FROM rockylinux:8.10@sha256:bb506c7fb739275cb4af329f8ff21c558af43b4398bf1bb3d93ae417dac92732
RUN dnf install -y gcc gcc-c++ make curl git unzip tar gzip python3.11 python3.11-pip \
    && dnf clean all
ENV PATH="/root/.cargo/bin:/root/.bun/bin:/opt/tools/bin:$PATH"
COPY tests/platforms/install.sh tests/platforms/SHA256SUMS tools/requirements/build.txt tools/requirements/glibc.txt /tmp/tools/
RUN bash /tmp/tools/install.sh gnu \
    && python3.11 -m venv /opt/tools \
    && pip install --no-cache-dir -r /tmp/tools/build.txt -r /tmp/tools/glibc.txt
WORKDIR /work
COPY . .
RUN npm ci --prefix sdk-js
CMD ["bash", "-ec", "cargo test --workspace --all-targets --locked; python tests/verify.py --release"]
