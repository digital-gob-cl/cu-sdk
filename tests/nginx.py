"""Run the nginx configuration of examples/README.md, as written, in front of every host."""

import os
import re
import shutil
import socket
import subprocess
import time

from hosts import Workers, flow, port, request
from provider import Provider
from verify import OUT, ROOT

OTHER_SPELLINGS = (
    "/auth//../login",
    "//auth/login",
    "/auth/./login",
    "/x/%2e%2e/auth/login",
    "/auth%2flogin",
    "/%61uth/login",
    "/auth\\login",
    "/x\\..\\auth/login",
)


def replace(text, old, new):
    assert old in text, f"examples/README.md no longer contains {old}"
    return text.replace(old, new)


def configuration(directory, listen, host):
    document = (ROOT / "examples/README.md").read_text(encoding="utf-8")
    blocks = re.findall(
        r"```nginx\n# In http:\n(.*?)# In your [^\n]*\n(.*?)```", document, re.DOTALL
    )
    assert len(blocks) == 2, "expected the limits and the logs"
    http = "".join(block[0] for block in blocks)
    server = "".join(block[1] for block in blocks)
    # One login per minute, so the result does not depend on the speed of the machine.
    http = replace(http, "rate=5r/s", "rate=1r/m")
    server = replace(server, "127.0.0.1:3000", f"127.0.0.1:{host}")
    server = replace(server, "/var/log/nginx/", f"{directory}/")
    temporary = "".join(
        f"{name}_temp_path {directory}/{name};\n"
        for name in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi")
    )
    return (
        f"daemon off;\npid {directory}/nginx.pid;\nevents {{}}\n"
        f"http {{\n{temporary}{http}server {{\nlisten 127.0.0.1:{listen};\n{server}}}\n}}\n"
    )


def start(directory, host):
    listen = port()
    path = directory / "nginx.conf"
    path.write_text(configuration(directory, listen, host), encoding="utf-8")
    # Debian installs nginx outside the PATH of ordinary users.
    command = shutil.which("nginx", path=os.environ["PATH"] + os.pathsep + "/usr/sbin")
    assert command, "install nginx"
    process = subprocess.Popen([command, "-e", directory / "startup.log", "-c", path])
    for _ in range(100):
        assert process.poll() is None, (directory / "startup.log").read_text()
        try:
            socket.create_connection(("127.0.0.1", listen), 1).close()
            return process, listen
        except OSError:
            time.sleep(0.05)
    raise AssertionError("nginx not ready")


def exercise(language):
    directory = OUT / "nginx" / language
    if directory.exists():
        shutil.rmtree(directory)
    directory.mkdir(parents=True)
    provider = Provider().start()
    workers = Workers(language, provider, directory / "host.sqlite")
    nginx = None
    try:
        nginx, proxy = start(directory, workers.ports[0])
        cookie, callback, code, state = flow(workers, provider)
        status, headers, _ = request(proxy, callback, cookie)
        assert status == 303 and headers["Location"] == "/"
        (session,) = [
            value.split(";", 1)[0]
            for value in headers.get_all("Set-Cookie")
            if value.startswith("__Host-cu_session=")
        ]
        csrf = re.search(r'name="csrf" value="([^"]+)"', request(proxy, "/", session)[2])[1]
        logout = request(proxy, "/auth/logout", session, "POST", f"csrf={csrf}", workers.origin)
        assert logout[0] == 303
        assert request(proxy, callback, method="POST", body="a" * 2000)[0] == 413

        logins = [request(proxy, "/auth/login")[0] for _ in range(8)]
        assert logins == [303] * 6 + [503] * 2, logins
        for spelling in OTHER_SPELLINGS:
            status = request(proxy, spelling)[0]
            assert status == 400 if "\\" in spelling else status in (404, 503), (spelling, status)

        workers.close()
        assert request(proxy, callback, cookie)[0] == 502
        logs = "".join((directory / name).read_text() for name in ("access.log", "error.log"))
        assert '"GET /auth/callback HTTP/1.1" 502' in logs
        assert code not in logs and state not in logs
    finally:
        for process in (nginx, *workers.processes):
            if process and process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
        provider.close()
    print(
        f"PASS nginx/{language}: login, logout, login limit, other spellings, body limit, no codes in logs",
        flush=True,
    )


if __name__ == "__main__":
    for language in ("bun", "node", "python", "rust"):
        exercise(language)
