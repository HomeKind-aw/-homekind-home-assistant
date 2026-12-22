"""Local privileged task process. No network server, no general command protocol."""
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys

from . import support
from .local_home import LocalHome


def protect_files():
    # No child may see Care settings, backup journal or the Supervisor's
    # token. Do not start either network process on a permissions error.
    os.chmod(support.OPTIONS.parent, 0o700)
    os.chmod(support.OPTIONS, 0o600)
    for base in (Path("/run/s6/container_environment"), Path("/var/run/s6/container_environment")):
        for name in ("SUPERVISOR_TOKEN", "HASSIO_TOKEN"):
            path = base / name
            if path.exists():
                os.chmod(path, 0o600)


def unprivileged(command, uid, *, env=None, fds=()):
    return subprocess.Popen(command, cwd="/", user=uid, group=uid, extra_groups=[],
                            env={"HOME": "/nonexistent", **(env or {})}, umask=0o077,
                            close_fds=True, pass_fds=fds, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def listener(fd):
    path = Path(__file__).resolve().with_name("listener.py")
    return unprivileged([sys.executable, "-I", "-B", str(path), str(fd)], 65533, fds=(fd,))


def tunnel(token):
    return unprivileged(["/usr/local/bin/cloudflared", "tunnel", "--no-autoupdate",
                         "--metrics", "127.0.0.1:49312", "run"], 65534, env={"TUNNEL_TOKEN": token})


def dispatch(home, cfg, packet):
    # A single 64-byte ticket, never an action, service, household ID or URL.
    if not re.fullmatch(rb"[a-f0-9]{64}", packet):
        return b"null"
    try:
        result = support.handle(home, cfg, packet.decode("ascii"))
        return json.dumps(result, separators=(",", ":")).encode()
    except Exception:
        return b"null"


def close(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def main():
    def halt(*args):
        raise SystemExit()

    signal.signal(signal.SIGTERM, halt)
    protect_files()
    home = LocalHome(os.environ.pop("SUPERVISOR_TOKEN"))
    cfg = support.options(enrol=True)
    local, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    with local, peer:
        local.settimeout(1)
        web = listener(peer.fileno())
        peer.close()
        try:
            link = tunnel(cfg["tunnel_token"])
            try:
                while web.poll() is None and link.poll() is None and support.options() == cfg:
                    try:
                        packet = local.recv(65)
                    except TimeoutError:
                        continue
                    if not packet:
                        break
                    local.send(dispatch(home, cfg, packet))
            finally:
                close(link)
        finally:
            close(web)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit(1) from None
