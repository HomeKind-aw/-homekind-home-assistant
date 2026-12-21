"""One authorised reconnection. Derive all HA operations and entry IDs locally."""
import json
import math
import re
import threading
import time

from bridge import (BridgeError, CLOUD_URL, ENTITY, HEALTH_UNITS, atomic_json,
                    reading_class, safe_reading, utc_timestamp)
from device_onboarding import LocalHome, uuid_ok

# An entry is only a candidate. Healthy siblings, critical devices and local
# registry/selection checks can still rule out an entry-wide reload.
RELOAD = frozenset("""
    airtouch5 airtouch4 airtouch tplink androidtv_remote cast sonos roborock
    homekit_controller esphome shelly wemo lifx daikin broadlink philips_js
    samsungtv webostv
""".split())
ORDINARY = frozenset("climate light switch fan media_player vacuum sensor binary_sensor cover".split())
REFRESH = ORDINARY | set("weather humidifier camera lock valve siren lawn_mower water_heater alarm_control_panel".split())
PROTECTED = {"smoke", "gas", "carbon_monoxide", "moisture", "safety", "tamper", "door", "garage_door",
             "lock", "opening", "window", "problem", "heat"}
FIELDS = {"protocol", "management_id", "request_id", "expires_at", "target_entity_id", "mode", "devices"}


def valid_job(job, options, now):
    if (not isinstance(job, dict) or set(job) != FIELDS or type(job["protocol"]) is not int
            or job["protocol"] != 1 or not uuid_ok(job["request_id"])
            or options.get("managed_settings") is not True or options.get("read_only") is not False
            or job["management_id"] != options.get("management_id")
            or not re.fullmatch("[0-9a-f]{32}", str(job["management_id"]))
            or job["mode"] not in ("reload", "refresh")
            or not now < utc_timestamp(job["expires_at"]) <= now + 130
            or not isinstance(job["devices"], list) or not 1 <= len(job["devices"]) <= 250):
        return False
    seen, platforms = set(), set()
    for d in job["devices"]:
        if not isinstance(d, dict) or set(d) != {"entity_id", "ha_device_id", "ha_unique_id", "ha_platform"}:
            return False
        entity, platform = d["entity_id"], d["ha_platform"]
        if (not all(isinstance(v, str) and 0 < len(v) <= 200 for v in d.values())
                or not ENTITY.fullmatch(entity) or entity not in options.get("entity_ids", [])
                or entity in seen or entity.startswith("sensor.homekind_health_")
                or not re.fullmatch("[0-9a-f]{32}", d["ha_device_id"])
                or not re.fullmatch("[a-z0-9_]{1,80}", platform)
                or entity.split(".")[0] not in REFRESH):
            return False
        seen.add(entity)
        platforms.add(platform)
    target = job["target_entity_id"]
    return (isinstance(target, str) and target in seen and len(platforms) == 1
            and (job["mode"] == "refresh" and len(seen) == 1 or
                 job["mode"] == "reload" and platforms <= RELOAD and target.split(".")[0] in ORDINARY))


def confirmed(state, since, now):
    """Use the HA observation, never the time the connector polled or uploaded."""
    if not isinstance(state, dict) or not isinstance(state.get("entity_id"), str):
        return False
    attrs = state.get("attributes", {})
    if (not isinstance(attrs, dict) or attrs.get("restored") or attrs.get("assumed_state")
            or state.get("state") in ("unknown", "unavailable", None, "")
            or not since <= utc_timestamp(state.get("last_updated")) <= now + 3
            or not safe_reading(state)):
        return False
    if state["entity_id"].startswith("climate."):
        temp = attrs.get("current_temperature")
        return type(temp) in (float, int) and math.isfinite(temp)
    return True


class RecoveryHome(LocalHome):
    def snapshot(self, job, selected, verifying=False):
        with self.socket() as ws:
            self.auth(ws)
            registry = self.query(ws, 1, "config/entity_registry/list")
            entries = self.query(ws, 2, "config_entries/get")
        states = self.c.ha("states")
        if not all(isinstance(v, list) and 0 < len(v) <= 20000 for v in (registry, entries, states)):
            raise BridgeError("Home information is unavailable.")
        target = job["target_entity_id"]
        expected = {d["entity_id"]: d for d in job["devices"]}
        index = {d["entity_id"]: d for d in registry}
        actual = {s["entity_id"]: s for s in states}
        if (len(index) != len(registry) or len(actual) != len(states)
                or target not in index or target not in expected or not expected.keys() <= selected):
            raise BridgeError("Check the selected devices.")
        entry_id = index[target].get("config_entry_id")
        matches = [e for e in entries if e.get("entry_id") == entry_id]
        platform = expected[target]["ha_platform"]
        if (not isinstance(entry_id, str) or not re.fullmatch("[a-zA-Z0-9_-]{1,64}", entry_id)
                or len(matches) != 1 or matches[0].get("domain") != platform or matches[0].get("disabled_by")
                or matches[0].get("state") not in ("loaded", "setup_retry", "setup_error")):
            raise BridgeError("This connection is busy or unavailable.")
        entry = matches[0]
        reload_ok = (job["mode"] == "reload" and platform in RELOAD and entry.get("supports_unload") is True)
        affected = {}
        for entity, row in index.items():
            if row.get("config_entry_id") != entry_id or row.get("disabled_by"):
                continue
            s = actual.get(entity, {})
            domain = entity.split(".")[0]
            # A live or unknown sibling means a whole-entry reload could interrupt it.
            # During verification, evaluate the original scope even after it recovers.
            companion = (platform == "airtouch5" and
                         (domain == "cover" or (domain == "climate" and
                          re.fullmatch(r"ac_[0-9]+", str(row.get("unique_id"))))))
            if (domain not in ORDINARY or row.get("platform") != platform
                    or s.get("attributes", {}).get("device_class") in PROTECTED
                    or (entity not in expected and not companion)
                    or (not verifying and entity != target and s.get("state") != "unavailable")):
                reload_ok = False
            if entity not in expected:
                continue
            d = expected[entity]
            if (row.get("platform") != d["ha_platform"] or row.get("device_id") != d["ha_device_id"]
                    or row.get("unique_id") != d["ha_unique_id"] or not s
                    or reading_class(s) in HEALTH_UNITS or reading_class(s) == "unsupported_health"):
                raise BridgeError("The selected device changed.")
            affected[entity] = s
        if target not in affected:
            raise BridgeError("This device is no longer active.")
        if verifying and entry["state"] != "loaded":
            raise BridgeError("Waiting for the integration.")
        if reload_ok:
            return entry_id, "reload", affected
        if entry.get("state") != "loaded":
            raise BridgeError("Home Assistant is already reconnecting.")
        return entry_id, "refresh", {target: affected[target]}


class DeviceRecovery:
    def __init__(self, manager, home_factory=RecoveryHome, clock=time.time):
        self.manager, self.home_factory, self.clock = manager, home_factory, clock
        self.path = manager.directory / "device_recovery.json"
        self.busy = threading.Lock()
        self.saved = {}
        if self.path.exists():
            if self.path.stat().st_size > 4096:
                raise BridgeError("Check the connection receipt.")
            self.saved = json.loads(self.path.read_text())
            if not isinstance(self.saved, dict) or not uuid_ok(self.saved.get("request_id")):
                raise BridgeError("Check the connection receipt.")

    def report(self, options, credentials):
        if (not options.get("managed_settings") or options.get("read_only") is not False
                or not any(e.split(".")[0] in REFRESH for e in options.get("entity_ids", []))):
            return None
        receipt = None
        saved = self.saved
        if (not self.busy.locked() and saved.get("management_id") == options["management_id"]
                and saved.get("bridge_id") == credentials["bridge_id"]
                and 0 <= self.clock() - saved["at"] <= 240):
            receipt = {"request_id": saved["request_id"], "status": saved.get("status", "unavailable")}
        return {"protocol": 1, "management_id": options["management_id"], "receipt": receipt}

    def current(self, client, options, credentials):
        m = self.manager
        with m.lock:
            return (client is not None and m.connector is client and not m.stopped.is_set()
                    and not m.changed.is_set() and not client.stopping() and client.stream_connected
                    and not client.read_only and m.options() == options and client.credentials == credentials
                    and json.loads(m.credentials.read_text()) == credentials)

    def accept(self, job, options, credentials):
        if not valid_job(job, options, self.clock()) or not self.busy.acquire(False):
            return
        try:
            if job["request_id"] == self.saved.get("request_id"):
                self.busy.release()
                return
            threading.Thread(target=self.run, args=(self.manager.connector, job, options, credentials),
                             daemon=True, name="belmelo-device-recovery").start()
        except Exception:
            self.busy.release()
            raise

    def run(self, client, job, options, credentials):
        try:
            status = "blocked"
            receipt = dict(bridge_id=credentials["bridge_id"], management_id=options["management_id"],
                           request_id=job["request_id"], at=self.clock(),
                           last_dispatch=self.saved.get("last_dispatch", 0))
            try:
                if self.current(client, options, credentials):
                    status = self.attempt(client, job, options, credentials, receipt)
            except Exception:
                # An interrupted dispatch has an uncertain outcome. Never retry it.
                status = "unavailable" if receipt.get("dispatched") else "blocked"
            receipt["status"] = status
            atomic_json(self.path, receipt)
            self.saved = receipt
        except Exception:
            pass  # A local receipt failure must not interrupt home readings.
        finally:
            self.busy.release()

    def attempt(self, client, job, options, credentials, receipt):
        home = self.home_factory(client)
        entry, mode, readings = home.snapshot(job, client.allowlist)
        target = job["target_entity_id"]
        if any(s.get("state") != "unavailable" for s in readings.values()):
            return "partial" if any(s.get("state") == "unavailable" for s in readings.values()) else "blocked"
        if (not self.current(client, options, credentials) or not valid_job(job, options, self.clock())
                or self.clock() - self.saved.get("last_dispatch", 0) < 60):
            return "blocked"
        client._check_window()
        auth = self.manager.request(CLOUD_URL + "/device-recovery-authorize", credentials["token"],
            {"bridge_id": credentials["bridge_id"], "protocol": 1,
             "management_id": options["management_id"], "request_id": job["request_id"]}, timeout=5)
        if (not isinstance(auth, dict) or auth.get("authorized") is not True
                or auth.get("request_id") != job["request_id"]):
            return "blocked"
        granted = time.monotonic()
        key, action, before = home.snapshot(job, client.allowlist)
        if (key != entry or action != mode or before.keys() != readings.keys()
                or any(s.get("state") != "unavailable" for s in before.values())):
            return "blocked"
        # Persist before the only allowed HA write. Crash and timeout recovery
        # can report the result but can never replay the action.
        receipt.update(dispatched=True, last_dispatch=self.clock())
        atomic_json(self.path, receipt)
        self.saved = receipt.copy()
        if (not self.current(client, options, credentials) or not valid_job(job, options, self.clock())
                or time.monotonic() - granted > 8):
            return "blocked"
        client._check_window()
        start = self.clock()
        if mode == "reload":
            client.ha("services/homeassistant/reload_config_entry", {"entry_id": entry}, timeout=20)
        else:
            client.ha("services/homeassistant/update_entity", {"entity_id": target}, timeout=12)
        # Query HA directly. A successful service call or cached state proves nothing.
        result = "unavailable"
        for _ in range(8):
            if self.manager.stopped.wait(3) or not self.current(client, options, credentials):
                return "unavailable"
            client._check_window()
            try:
                key, _, after = home.snapshot(dict(job, mode=mode), client.allowlist, verifying=True)
            except BridgeError:
                continue
            if key != entry or after.keys() != before.keys():
                return "unavailable"
            ready = sum(confirmed(s, start, self.clock()) for s in after.values())
            if ready == len(before):
                return "recovered"
            result = "partial" if ready else "unavailable"
        return result
