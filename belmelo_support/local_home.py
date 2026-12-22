"""Local-only technical checks. No cloud input selects a device, entry or service."""
import datetime
import http.client
import json
import math
import re
import time
from dataclasses import dataclass


def seconds(value):
    parsed = datetime.datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError()
    return parsed.timestamp()


def remaining(until):
    t = until - time.monotonic()
    if t <= 0:
        raise TimeoutError()
    return t


def version(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,4}\.[0-9]{1,3}\.[0-9]{1,3}", value):
        return value
    return None


@dataclass(frozen=True)
class Snapshot:
    entry: str
    zones: tuple
    available: int
    safe: bool


def evaluate(entry, rows, states, since=0):
    """Accept a reload only when every affected, enabled entity has gone quiet."""
    entry_id = entry["entry_id"]
    valid = (entry.get("domain") == "airtouch5" and not entry.get("disabled_by")
             and entry.get("supports_unload") is True
             and entry.get("state") in {"loaded", "setup_retry", "setup_error"})
    zones, available = [], 0
    now = time.time()
    for row in rows:
        entity = row["entity_id"]
        state = states[entity]
        if (row.get("platform") != "airtouch5" or row.get("config_entry_id") != entry_id
                or state.get("entity_id") != entity or row.get("disabled_by")):
            raise ValueError()
        attributes = state["attributes"]
        if (state.get("state") != "unavailable" or attributes.get("restored")
                or attributes.get("assumed_state") or seconds(state["last_changed"]) > now - 120):
            valid = False
        if not entity.startswith("climate."):
            if not entity.startswith("cover."):
                valid = False
            continue
        if re.fullmatch(r"ac_[0-9]+", row["unique_id"]):
            continue
        if not re.fullmatch(r"zone_[0-9]+", row["unique_id"]):
            valid = False
            continue
        zones.append((entity, row["unique_id"], row["device_id"]))
        current = attributes.get("current_temperature")
        if (entry.get("state") == "loaded" and state.get("state") not in
                (None, "", "unavailable", "unknown") and not attributes.get("restored")
                and not attributes.get("assumed_state") and type(current) in (int, float)
                and math.isfinite(current) and -50 <= current <= 150
                and since <= seconds(state["last_updated"]) <= now + 2):
            available += 1
    if (not zones or len({z[1] for z in zones}) != len(zones)
            or any(not z[2] for z in zones) or len(states) != len(rows)):
        raise ValueError()
    return Snapshot(entry_id, tuple(sorted(zones)), available, valid)


class LocalHome:
    def __init__(self, token):
        self.token = token

    def request(self, path, until, payload=None):
        c = http.client.HTTPConnection("supervisor", timeout=remaining(until))
        try:
            c.request("GET" if payload is None else "POST", path,
                      body=None if payload is None else json.dumps(payload),
                      headers={"Authorization": "Bearer " + self.token,
                               "Content-Type": "application/json"})
            response = c.getresponse()
            if response.status != 200:
                raise ValueError()
            if payload is None:
                data = response.read(512001)
                if len(data) > 512000:
                    raise ValueError()
                return json.loads(data)
            # Do not collect HA service call results, which can include other devices.
        finally:
            c.close()

    def versions(self, until):
        result = dict(core_version=None, connector_version=None, companion_version=None)
        try:
            info = self.request("/info", until)["data"]
            result["core_version"] = version(info.get("homeassistant"))
            own = self.request("/addons/self/info", until)["data"]
            repo = re.fullmatch(r"([a-f0-9]{8})_belmelo_support", own["slug"])[1]
            for app in self.request("/supervisor/info", until)["data"].get("addons", []):
                for name, slug in (("connector", "homekind_bridge"), ("companion", "homekind_maintenance")):
                    if app.get("slug") == repo + "_" + slug:
                        result[name + "_version"] = version(app.get("version"))
        except Exception:
            pass
        return result

    def registry(self, until):
        from websockets.sync.client import connect

        with connect("ws://supervisor/core/websocket", proxy=None, compression=None,
                     open_timeout=remaining(until), close_timeout=0.3, max_size=8388608) as ws:
            def receive():
                return json.loads(ws.recv(timeout=remaining(until)))

            if receive().get("type") != "auth_required":
                raise ValueError()
            ws.send(json.dumps({"type": "auth", "access_token": self.token}))
            if receive().get("type") != "auth_ok":
                raise ValueError()

            def read(ident, command, **filter_args):
                ws.send(json.dumps({"id": ident, "type": command, **filter_args}))
                reply = receive()
                if (reply.get("success") is not True or reply.get("id") != ident
                        or reply.get("type") != "result" or not isinstance(reply["result"], list)):
                    raise ValueError()
                return reply["result"]

            return read(1, "config_entries/get", domain="airtouch5"), read(2, "config/entity_registry/list")

    def snapshot(self, local_id, until, since=0):
        entries, registry = self.registry(until)
        matches = [e for e in entries if e.get("domain") == "airtouch5"
                   and not e.get("disabled_by") and (not local_id or local_id == e["entry_id"])]
        if len(matches) != 1:
            raise ValueError()
        entry = matches[0]
        rows = [r for r in registry if r.get("config_entry_id") == entry["entry_id"]
                and not r.get("disabled_by")]
        if len(rows) > 64:
            raise ValueError()
        states = {}
        for row in rows:
            entity = row["entity_id"]
            if not re.fullmatch(r"(climate|cover)\.[a-z0-9_]{1,200}", entity):
                raise ValueError()
            states[entity] = self.request("/core/api/states/" + entity, until)
        return evaluate(entry, rows, states, since)

    def reload(self, local_id, until):
        self.request("/core/api/services/homeassistant/reload_config_entry", until, {"entry_id": local_id})
