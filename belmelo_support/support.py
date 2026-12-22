"""The only inbound operation is exchanging a one-use ticket at the household broker."""
import http.client
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from local_home import LocalHome, remaining, seconds

OPTIONS = Path("/data/options.json")
RECEIPT = Path("/data/last_airtouch_reload")
HEX = r"[a-f0-9]{64}"
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
FIELDS = {"project_ref": r"[a-z]{20}", "household_id": UUID, "pairing_key": HEX,
          "publishable_key": r"sb_publishable_[a-zA-Z0-9_-]{16,120}",
          "tunnel_token": r"[a-zA-Z0-9_+=/-]{60,2048}", "airtouch_entry_id": r"[a-zA-Z0-9_-]{0,64}"}


def options():
    cfg = json.loads(OPTIONS.read_text())
    if (cfg.get("enabled") is not True or type(cfg["allow_airtouch_reload"]) is not bool
            or set(cfg) != set(FIELDS) | {"enabled", "allow_airtouch_reload"}
            or any(not re.fullmatch(pattern, cfg[name]) for name, pattern in FIELDS.items())
            or (cfg["allow_airtouch_reload"] and not cfg["airtouch_entry_id"])):
        raise ValueError()
    return cfg


def rpc(cfg, method, **fields):
    # Fixed TLS endpoint. Never follow a redirect or send credentials to the Worker.
    c = http.client.HTTPSConnection(cfg["project_ref"] + ".supabase.co", timeout=3)
    try:
        data = dict(p_household_id=cfg["household_id"], p_key=cfg["pairing_key"], **fields)
        c.request("POST", "/rest/v1/rpc/hk_support_" + method, body=json.dumps(data),
                  headers={"apikey": cfg["publishable_key"], "Content-Type": "application/json"})
        r = c.getresponse()
        if r.status != 200:
            raise ValueError()
        body = r.read(1025)
        if len(body) > 1024:
            raise ValueError()
        return json.loads(body)
    finally:
        c.close()


def before_dispatch():
    # Single-threaded. Retain a cooldown across restarts and ambiguous outcomes.
    now = int(time.time())
    if RECEIPT.exists() and now - int(RECEIPT.read_text()) < 900:
        return False
    temporary = RECEIPT.with_suffix(".new")
    with temporary.open("w") as f:
        f.write(str(now))
        f.flush()
        os.fsync(f.fileno())
    os.replace(temporary, RECEIPT)
    directory = os.open(RECEIPT.parent, os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return True


def verified(home, before, since, deadline):
    until = min(deadline, time.monotonic() + 6)
    while time.monotonic() < until:
        time.sleep(0.4)
        try:
            after = home.snapshot(before.entry, until, since)
            if after.entry != before.entry or after.zones != before.zones:
                break
            if after.available == len(before.zones):
                return after
        except Exception:
            pass
    return None


def handle(home, cfg, ticket):
    if options() != cfg or not re.fullmatch(HEX, ticket):
        raise ValueError()
    # Preflight stays local. Redeem after preflight, immediately before any effect.
    start = time.monotonic()
    versions = home.versions(start + 1.5)
    local_id = cfg["airtouch_entry_id"]
    try:
        snap = home.snapshot(local_id, start + 4)
    except Exception:
        snap = None
    grant = rpc(cfg, "redeem", p_ticket=ticket)
    action, request_id = grant["action"], grant["request_id"]
    expires = seconds(grant["expires_at"])
    if (action not in ("health", "airtouch_reload") or not re.fullmatch(UUID, request_id)
            or not 0 < expires - time.time() <= 31 or options() != cfg):
        raise ValueError()
    deadline = min(time.monotonic() + expires - time.time(), start + 22)
    outcome = "unavailable"
    try:
        if action == "health":
            if snap or any(versions.values()):
                outcome = "ok"
        elif (cfg["allow_airtouch_reload"] and local_id and snap and snap.safe
              and snap.entry == local_id and remaining(deadline) > 5
              and time.monotonic() - start < 6 and before_dispatch()):
            since = time.time()
            if expires > since and options() == cfg:
                outcome = "unknown"
                home.reload(local_id, min(deadline, time.monotonic() + 8))
                snap = verified(home, snap, since, deadline)
                if snap:
                    outcome = "ok"
    except Exception:
        if outcome != "unknown":
            outcome = "failed"
        snap = None
    receipt = rpc(cfg, "result", p_request_id=request_id, p_outcome=outcome)
    if (receipt.get("recorded") is not True or receipt.get("may_return") is not True
            or options() != cfg
            or expires <= time.time() or remaining(deadline) <= 0):
        raise ValueError()
    return dict(request_id=request_id, action=action, outcome=outcome,
                zones_available=snap.available if snap else None,
                zones_total=len(snap.zones) if snap else None, **versions)


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError()
    return result


class Handler(BaseHTTPRequestHandler):
    timeout = 3

    def log_message(self, *args):
        pass

    def reply(self, status, body):
        self.close_connection = True
        data = json.dumps(body, separators=(",", ":")).encode()
        self.send_response_only(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def send_error(self, code, *args):
        self.reply(code, {"error": "unavailable"})

    def do_POST(self):
        if self.path != "/v1/support":
            return self.send_error(404)
        try:
            if ("Transfer-Encoding" in self.headers or len(self.headers.get_all("Content-Length", [])) != 1
                    or self.headers.get_content_type() != "application/json"
                    or not 1 <= int(self.headers["Content-Length"]) <= 160):
                raise ValueError()
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])), object_pairs_hook=unique)
            if set(data) != {"ticket"} or not re.fullmatch(HEX, data["ticket"]):
                raise ValueError()
        except Exception:
            return self.send_error(400)
        try:
            result = handle(self.server.home, self.server.cfg, data["ticket"])
        except Exception:
            return self.send_error(403)
        self.reply(200, result)


class Server(HTTPServer):
    def handle_error(self, *args):
        pass  # Never print bodies, options or exception details.


def tunnel(token):
    return subprocess.Popen(
        ["/usr/local/bin/cloudflared", "tunnel", "--no-autoupdate", "--metrics", "127.0.0.1:0", "run"],
        env={"TUNNEL_TOKEN": token, "HOME": "/nonexistent"}, cwd="/",
        user=65534, group=65534, extra_groups=[], close_fds=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def terminate(*args):
    raise SystemExit()


def main():
    signal.signal(signal.SIGTERM, terminate)
    cfg = options()
    os.chmod(OPTIONS.parent, 0o700)
    os.chmod(OPTIONS, 0o600)
    with Server(("127.0.0.1", 8099), Handler) as server:
        server.home, server.cfg = LocalHome(os.environ["SUPERVISOR_TOKEN"]), cfg
        server.timeout = 1
        child = tunnel(cfg["tunnel_token"])
        try:
            while child.poll() is None and options() == cfg:
                server.handle_request()
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("Support is unavailable. Check local enrolment and restart the app.")
        raise SystemExit(1) from None
