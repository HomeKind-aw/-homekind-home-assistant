"""The only inbound operation is exchanging a one-use ticket at the household broker."""
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import re
import time

if __package__:
    from .local_home import remaining, seconds
else:  # The offline cross-component simulator imports this file directly.
    from local_home import remaining, seconds

OPTIONS = Path("/data/options.json")
RECEIPT = Path("/data/last_airtouch_reload")
HEX = r"[a-f0-9]{64}"
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
FIELDS = {"project_ref": r"[a-z]{20}", "household_id": UUID, "pairing_key": HEX,
          "publishable_key": r"sb_publishable_[a-zA-Z0-9_-]{16,120}",
          "tunnel_token": r"[a-zA-Z0-9_+=/-]{60,2048}", "airtouch_entry_id": r"[a-zA-Z0-9_-]{0,64}"}


def options(*, enrol=False):
    from homekind_maintenance.maintenance import CLOUD, atomic, PAIR
    ref = CLOUD.split("://")[1].split(".")[0]
    full = json.loads(OPTIONS.read_text())
    cfg = full.get("support")
    if not isinstance(cfg, dict) or cfg.get("project_ref") not in (None, "", ref):
        raise ValueError()
    cfg["project_ref"] = ref
    if (cfg.get("enabled") is not True or type(cfg["allow_airtouch_reload"]) is not bool
            or set(cfg) != set(FIELDS) | {"enabled", "allow_airtouch_reload"}
            or any(not re.fullmatch(pattern, cfg[name]) for name, pattern in FIELDS.items())
            or (cfg["allow_airtouch_reload"] and not cfg["airtouch_entry_id"])):
        raise ValueError()
    # Bind support to an already paired local Care instance. Any re-pair,
    # even to the same link ID, requires a fresh local support key.
    directory = OPTIONS.parent / "homekind-maintenance"
    saved = json.loads((directory / "maintenance.json").read_text())
    code = full.get("pairing_code", "").strip()
    match = PAIR.fullmatch(code)
    if (not match or saved.get("pairing_hash") != sha256(code.encode()).hexdigest()
            or saved.get("credential", {}).get("id") != match[1]):
        raise ValueError()
    binding = directory / "remote-support-binding.json"
    identity = sha256((match[1] + saved["pairing_hash"] + cfg["household_id"]).encode()).hexdigest()
    fingerprint = sha256(cfg["pairing_key"].encode()).hexdigest()
    expected = {"identity": identity, "support_key_hash": fingerprint}
    prior = json.loads(binding.read_text()) if binding.exists() else None
    if prior != expected:
        if not enrol or prior is not None and prior["support_key_hash"] == fingerprint:
            raise ValueError()
        atomic(binding, expected)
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


def maintenance_idle():
    # Leave an in-flight backup, update or ambiguous recovery undisturbed.
    directory = OPTIONS.parent / "homekind-maintenance"
    journal = directory / "maintenance.json"
    system = directory / "system-update.json"
    try:
        if journal.exists():
            record = json.loads(journal.read_text())
            if record.get("active") and record["records"][record["active"]]["phase"] not in (
                    "healthy", "recovered", "failed"):
                return False
        return not system.exists() or json.loads(system.read_text())["phase"] in (
            "healthy", "failed", "cancelled")
    except (KeyError, OSError, TypeError, ValueError, AttributeError):
        return False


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
              and time.monotonic() - start < 6 and maintenance_idle() and before_dispatch()):
            since = time.time()
            if expires > since and options() == cfg and maintenance_idle():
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
