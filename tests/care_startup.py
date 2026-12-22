"""Smoke test the combined app's default Docker command with synthetic options."""
import http.client
import json
import os
from pathlib import Path
import socket
import stat
import sys
import time


def assert_local_defaults(fixture):
    # The installer UI must stay available to Supervisor even when support is
    # unconfigured. Requests outside the approved Ingress origin receive 403.
    deadline = time.monotonic() + 45
    while True:
        connection = http.client.HTTPConnection("127.0.0.1", 8101, timeout=2)
        try:
            connection.request("GET", "/")
            status = connection.getresponse().status
            assert status == 403, status
            break
        except (OSError, http.client.HTTPException):
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.5)
        finally:
            connection.close()
    probe = http.client.HTTPConnection("127.0.0.1", 8101, timeout=2)
    probe.request("GET", "/watchdog")
    response = probe.getresponse()
    assert response.status == 200 and not response.read()
    probe.close()
    for _ in range(3):
        with socket.socket() as sock:
            sock.settimeout(1)
            assert sock.connect_ex(("127.0.0.1", 8099)) != 0
        time.sleep(0.4)
    expected = {"pairing_code": "", "allow_updates": False, "allow_system_updates": False}
    if fixture == "incomplete":
        expected["support"] = {"enabled": True}
    assert json.loads(Path("/data/options.json").read_text()) == expected
    assert stat.S_IMODE(Path("/data/homekind-maintenance").stat().st_mode) == 0o700
    for target in ("/opt/homekind", "/opt/care", "/usr/local/bin/cloudflared"):
        path = Path(target)
        assert path.stat().st_uid == 0 and not path.stat().st_mode & 0o022
    assert os.access("/usr/local/bin/cloudflared", os.X_OK)
    print("Care started independently with", fixture, "options. Remote support stayed off.")


def verify_listener():
    # Launch the real restricted child in a network-disabled throwaway container.
    # The peer in this test is a fixture. No manager or cloud service is called.
    sys.path.insert(0, "/opt/homekind")
    from homekind_maintenance.support import broker
    local, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    with local, peer:
        local.settimeout(10)
        child = broker.listener(peer.fileno())
        peer.close()
        try:
            deadline = time.monotonic() + 45
            while True:
                assert child.poll() is None, "The restricted listener did not start"
                c = http.client.HTTPConnection("127.0.0.1", 8099, timeout=10)
                try:
                    c.connect()
                    break
                except ConnectionRefusedError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.5)
            try:
                c.request("POST", "/v1/support", json.dumps({"ticket": "f" * 64}),
                          {"Content-Type": "application/json"})
                assert local.recv(65) == b"f" * 64
                local.send(b'{"fixture":true}')
                response = c.getresponse()
                assert response.status == 200
                assert json.loads(response.read()) == {"fixture": True}
            finally:
                c.close()
        finally:
            broker.close(child)
    print("Restricted child responded over the local ticket socket.")


if __name__ == "__main__":
    if sys.argv[1] == "listener":
        verify_listener()
    else:
        assert_local_defaults(sys.argv[1])
