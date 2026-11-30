"""Exercise the installed ASGI distribution from clean package consumers."""

import os
import shutil

from verify import OUT, ROOT, run


def exercise(kind):
    directory = OUT / kind / "consumer"
    for name in ("asgi_consumer.py", "provider.py", "fixtures/provider.json"):
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / "tests" / name, target)
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    python = directory / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    run([python, "asgi_consumer.py"], cwd=directory, env=env)


if __name__ == "__main__":
    for kind in ("prod", "test"):
        exercise(kind)
