"""Launch the real Python example with a separately built test wheel."""

import importlib.util
import os
from pathlib import Path

from claveunica import Client

spec = importlib.util.spec_from_file_location(
    "host", Path(__file__).resolve().parents[1] / "examples/python/host.py"
)
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)
config = host.configuration()
origin = config["origin"]
client = Client.for_testing(
    "synthetic-client",
    os.environ["CU_CLIENT_SECRET"],
    origin + "/auth/callback",
    origin + "/",
    os.environ["CU_TEST_PROVIDER"],
    None,
)
host.serve(
    client,
    **config,
    authorize=lambda run: (
        not os.environ.get("CU_ALLOWED_RUN") or run == os.environ["CU_ALLOWED_RUN"]
    ),
    identity_only=os.environ.get("CU_IDENTITY_ONLY") == "1",
)
