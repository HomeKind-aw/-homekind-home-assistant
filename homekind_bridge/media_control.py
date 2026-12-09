"""Optional media controls. Content addresses and artwork always stay in HA."""
import hashlib
import logging
import math
import re
import threading
from concurrent.futures import ThreadPoolExecutor
import time
from radio_directory import RadioDirectory

FEATURES = {"pause": 1, "volume": 4, "play": 16384}
TV_POWER_FEATURES = {"on": 128, "off": 256}  # MediaPlayerEntityFeature.TURN_ON and TURN_OFF
TV_ON_STATES = {"on", "idle", "playing", "paused", "buffering"}
TV_OFF_STATES = {"off", "standby"}
TV_POWER_TEMPLATE = """{% if player in integration_entities('androidtv_remote')
   and device_id(player) == selected_device and state_attr(player, 'device_class') == 'tv' %}
{{ {'state': states(player), 'features': state_attr(player, 'supported_features'),
    'assumed': state_attr(player, 'assumed_state') | default(false, true)} | to_json }}
{% else %}{}{% endif %}"""


TV_KEYS = {"up": "DPAD_UP", "down": "DPAD_DOWN", "left": "DPAD_LEFT",
           "right": "DPAD_RIGHT", "ok": "DPAD_CENTER"}
TV_MEDIA_KEYS = {"quieter": "VOLUME_DOWN", "louder": "VOLUME_UP", "mute": "VOLUME_MUTE",
                 "play": "MEDIA_PLAY", "pause": "MEDIA_PAUSE", "back": "BACK", "home": "HOME"}
# HA resolves registry relationships locally. Remote IDs never leave the home.
TV_REMOTE_TEMPLATE = """{% set android = integration_entities('androidtv_remote') %}
{% set candidates = device_entities(selected_device) | select('match', '^remote[.]')
   | select('in', android) | list if player in android and device_id(player) == selected_device else [] %}
{{ (candidates if candidates | length == 1 and has_value(candidates[0]) else []) | to_json }}"""


def short_text(value, limit):
    if not isinstance(value, str) or re.search(r"[a-z][a-z0-9+.-]*://|[\x00-\x08\x0b-\x1f]", value, re.I):
        return ""
    return value.strip()[:limit]


def context_text(value):
    return short_text(value, 80) if isinstance(value, str) and not re.search(r"[\x00-\x1f\x7f]", value) else ""


def playback(state, choices):
    attrs = state.get("attributes", {})
    features = attrs.get("supported_features", 0)
    features = features if isinstance(features, int) and not isinstance(features, bool) else 0
    result = {"entity_id": state["entity_id"], "state": state.get("state", "unknown"),
              "features": [name for name, flag in FEATURES.items() if features & flag],
              "choices": [{"key": key, "label": item["label"]} for key, item in choices.items()]}
    if choices and features & (512 | 2048):
        result["features"].append("favourite")
    if features & 1048576 and features & 512:
        result["features"].append("voice")
    if features & 512:
        result["features"].append("radio")
    if result["state"] in ("playing", "paused", "buffering"):
        result.update(title=short_text(attrs.get("media_title"), 160), artist=short_text(attrs.get("media_artist"), 120))
    # A foreground app or an input is context, never evidence of playback.
    # Use the same explicitly selected media lane as track sharing; content
    # addresses, artwork and arbitrary integration attributes remain local.
    result["assumed_state"] = attrs.get("assumed_state") is True
    if result["state"] in ("on", "idle", "playing", "paused", "buffering"):
        for field in ("app_name", "source"):
            value = context_text(attrs.get(field))
            if value:
                result[field] = value
        app_id = attrs.get("app_id")
        if isinstance(app_id, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+){1,12}", app_id) and len(app_id) <= 160:
            result["app_id"] = app_id
        if not result.get("source"):
            channel = context_text(attrs.get("media_channel"))
            if channel:
                result["source"] = channel
    volume = attrs.get("volume_level")
    if isinstance(volume, (int, float)) and not isinstance(volume, bool) and math.isfinite(volume) and 0 <= volume <= 1:
        result["volume"] = round(volume, 3)
    return result


class MediaControls(threading.Thread):
    def __init__(self, connector):
        super().__init__(name="homekind-media", daemon=True)
        self.connector = connector
        self.selected = set(connector.options.get("media_control_entity_ids", []))
        self.choices = {}
        self.tv_remotes = {}
        self.remote_checked = {}
        self.tv_sessions = {}
        self.remote_active_until = 0
        self.browsed_at = {}
        self.next_sync = 0
        self.last_payload = None
        self.wake = threading.Event()
        self.sync_lock = threading.Lock()
        self.radio = RadioDirectory(connector, self.selected)

    def browse(self, entity, state):
        """Keep playable IDs locally; share only opaque references and short names."""
        attrs = state.get("attributes", {})
        found = {}

        def add(label, action, value):
            label = short_text(label, 80)
            if not label or len(found) >= 24 or not isinstance(value, dict):
                return
            import json
            key = hashlib.sha256((entity + ":" + action + ":" + json.dumps(value, sort_keys=True)).encode()).hexdigest()
            found[key] = {"label": label, "action": action, "value": value}

        if isinstance(attrs.get("source_list"), list) and attrs.get("supported_features", 0) & 2048:
            for source in attrs["source_list"][:24]:
                if isinstance(source, str):
                    add(source, "select_source", {"source": source})
        if attrs.get("supported_features", 0) & 131072 and attrs.get("supported_features", 0) & 512:
            try:
                root = self.connector.ha("services/media_player/browse_media?return_response", {"entity_id": entity})
                root = root.get("service_response", {}).get(entity, {})
                nodes = root.get("children", []) if isinstance(root, dict) else []
                # Browse only an explicitly named favourites branch; never crawl a library.
                branches = [n for n in nodes if isinstance(n, dict) and re.search(r"favou?rites|my sonos", str(n.get("title", "")), re.I)]
                if branches:
                    n = branches[0]
                    response = self.connector.ha("services/media_player/browse_media?return_response", {"entity_id": entity, "media_content_id": n.get("media_content_id"), "media_content_type": n.get("media_content_type")})
                    nodes = response.get("service_response", {}).get(entity, {}).get("children", [])
                for n in nodes[:100]:
                    if isinstance(n, dict) and n.get("can_play") is True and isinstance(n.get("media_content_id"), str) and len(n["media_content_id"]) <= 2000 and isinstance(n.get("media_content_type"), str):
                        add(n.get("title"), "play_media", {"media_content_id": n["media_content_id"], "media_content_type": n["media_content_type"][:100]})
            except Exception:
                # Basic media controls remain available when browsing is unsupported.
                pass
        self.choices[entity] = found
        self.browsed_at[entity] = time.monotonic()

    def tv_power_device(self, entity):
        # Caller holds the connector lock. The local HA device ID never leaves the home.
        c = self.connector
        entry = c.registry.get(entity, {})
        if (entity in self.selected and entity in c.allowlist and entity.startswith("media_player.")
                and c.stream_connected and entry.get("ha_platform") == "androidtv_remote"):
            return entry.get("ha_device_id")
        return None

    def execute_tv_power(self, entity, action, times):
        c = self.connector
        with c.lock:
            device = self.tv_power_device(entity)
            epoch = c.tv_registry_epoch
        if not device:
            return "failed"

        def read():
            return c.ha("template", {"template": TV_POWER_TEMPLATE,
                                     "variables": {"player": entity, "selected_device": device}}, timeout=3)

        def matches(report):
            return (report.get("assumed") is False
                    and report.get("state") in (TV_ON_STATES if action == "on" else TV_OFF_STATES))

        try:
            before = read()
        except Exception:
            return "failed"  # No service call yet.
        if (not isinstance(before, dict) or type(before.get("features")) is not int
                or not before["features"] & TV_POWER_FEATURES[action]
                or before.get("state") not in TV_ON_STATES | TV_OFF_STATES):
            return "failed"
        with c.lock:
            if c.stopping() or self.tv_power_device(entity) != device or c.tv_registry_epoch != epoch:
                return "failed"
        if matches(before):
            return "confirmed"
        start = time.monotonic()
        try:
            # Use HA's directional service. Never emit a POWER button press or retry a timeout.
            c.ha("services/media_player/turn_" + action, {"entity_id": entity}, timeout=3)
        except Exception:
            return "unknown"
        times["ha_dispatch_ms"] = (time.monotonic() - start) * 1000
        try:
            after = read()
            if isinstance(after, dict) and matches(after):
                return "confirmed"
        except Exception:
            pass  # HA accepted the service; later observations can show the physical outcome.
        return "reported"

    def resolve_tv_remote(self, entity):
        c = self.connector
        with c.lock:
            details = c.registry.get(entity, {})
            device = details.get("ha_device_id")
            if (entity not in self.selected or entity not in c.allowlist or not c.stream_connected
                    or details.get("ha_platform") != "androidtv_remote" or not device):
                return None
        result = c.ha("template", {"template": TV_REMOTE_TEMPLATE,
                                   "variables": {"player": entity, "selected_device": device}}, timeout=3)
        if (isinstance(result, list) and len(result) == 1 and isinstance(result[0], str)
                and re.fullmatch(r"remote\.[a-z0-9_]{1,150}", result[0])):
            return result[0]
        return None

    def session_target(self, entity):
        c = self.connector
        now = time.monotonic()
        with c.lock:
            details = c.registry.get(entity, {})
            if (not c.stream_connected or entity not in c.allowlist or entity not in self.selected
                    or details.get("ha_platform") != "androidtv_remote"):
                self.tv_sessions.pop(entity, None)
                return None
            binding = (c.tv_registry_epoch, details.get("ha_device_id"))
            session = self.tv_sessions.get(entity)
            if c.tv_registry_live and session and session[0] == binding and now < session[1]:
                return session[2]
        target = self.resolve_tv_remote(entity)
        with c.lock:
            if binding[0] != c.tv_registry_epoch or not c.stream_connected:
                return None
            if c.tv_registry_live and target:
                self.tv_sessions[entity] = (binding, now + 3, target)
        return target

    def refresh_tv_remote(self, entity):
        if time.monotonic() - self.remote_checked.get(entity, -60) < 15:
            return
        try:
            remote = self.resolve_tv_remote(entity)
        except Exception:
            remote = None
        with self.connector.lock:
            self.tv_remotes[entity] = remote
        self.remote_checked[entity] = time.monotonic()
        self.wake.set()

    def sync(self, force=False):
        with self.sync_lock:
            self._sync(force)

    def _sync(self, force=False):
        c = self.connector
        with c.lock:
            states = {key: dict(value) for key, value in c.current.items() if key in self.selected and key in c.allowlist}
            connected = c.stream_connected
            remotes = dict(self.tv_remotes)
            tvs = {entity for entity in states if self.tv_power_device(entity)}
        rows = []
        if connected:
            for entity, state in states.items():
                row = playback(state, self.choices.get(entity, {}))
                if remotes.get(entity):
                    row["features"].extend(("navigate", "tv_media"))
                if entity in tvs and row["state"] in TV_ON_STATES | TV_OFF_STATES:
                    attrs = state.get("attributes", {})
                    flags = attrs.get("supported_features")
                    if attrs.get("device_class") == "tv" and type(flags) is int:
                        row["features"].extend(name for name, flag in TV_POWER_FEATURES.items() if flags & flag)
                rows.append(row)
        payload = {"players": rows, "radio": self.radio.catalogue() if connected else {"status": "unavailable", "country": "AU", "stations": []}}
        if c.stopping():
            return
        if force or payload != self.last_payload or (self.selected and time.monotonic() >= self.next_sync):
            try:
                c.cloud("media-sync", payload)
            except Exception as exc:
                # Servers before TV power accept at most eight feature names per player.
                if str(exc) != "HTTP 400" or not any(len(row["features"]) > 8 for row in rows):
                    raise
                legacy = [{**row, "features": [f for f in row["features"] if f not in TV_POWER_FEATURES]}
                          for row in rows]
                c.cloud("media-sync", {**payload, "players": legacy})
            self.last_payload = payload
            self.next_sync = time.monotonic() + 10

    def execute(self, claim):
        c = self.connector
        started = time.monotonic()
        times = {}
        token = {"command_id": claim["id"], "lease_id": claim["lease_id"]}
        authorised = c.cloud("media-authorize", token)
        times["authorize_ms"] = (time.monotonic()-started)*1000
        entity, action, value = authorised.get("entity_id"), authorised.get("action"), authorised.get("value")
        if not authorised.get("authorised") or entity not in self.selected or entity not in c.allowlist or c.stopping():
            return
        with c.lock:
            current = c.current.get(entity, {})
        caps = playback(current, self.choices.get(entity, {})) if current else {"features": []}
        status = "failed"
        service = None
        data = {"entity_id": entity}
        keymap = TV_KEYS if action == "navigate" else TV_MEDIA_KEYS if action == "tv_media" else {}
        if action in TV_POWER_FEATURES and value is None:
            status = self.execute_tv_power(entity, action, times)
        elif isinstance(value, str) and value in keymap:
            with c.lock:
                advertised = self.tv_remotes.get(entity)
            if advertised and current.get("state") not in (None, "unknown", "unavailable", "off", "standby"):
                try:
                    target = self.session_target(entity)
                except Exception:
                    target = None
                if target == advertised and not c.stopping():
                    try:
                        self.remote_active_until = time.monotonic() + 3
                        dispatch_start = time.monotonic()
                        c.ha("services/remote/send_command", {"entity_id": target, "command": keymap[value]})
                        times["ha_dispatch_ms"] = (time.monotonic() - dispatch_start) * 1000
                        status = "reported"
                    except Exception:
                        status = "unknown"  # A key press cannot be safely replayed.
        elif action in caps["features"]:
            if action in ("play", "pause") and value is None:
                service = "media_play" if action == "play" else "media_pause"
            elif action == "volume" and isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0 <= value <= 1:
                service = "volume_set"
                data["volume_level"] = value
            elif action == "favourite" and isinstance(value, str):
                target = self.choices.get(entity, {}).get(value)
                if target:
                    service = target["action"]
                    data.update(target["value"])
            elif action == "voice" and isinstance(value, str):
                message = re.fullmatch(r"[0-9a-f-]{36}:(100|[1-9]?[0-9])", value)
                if message and all(re.fullmatch(r"[0-9a-f-]{36}", str(token[k])) for k in token):
                    service = "play_media"
                    stream = "https://saixlksmjzbakopvbsqv.supabase.co/functions/v1/routine-voice-audio"
                    data.update(media_content_type="music", announce=True,
                                media_content_id=stream + "?command=" + token["command_id"] + "&lease=" + token["lease_id"],
                                extra={"volume": int(message.group(1))})
            elif action == "radio" and isinstance(value, str):
                target = self.radio.resolve(value)
                if target:
                    service = "play_media"
                    data.update(target)
        if service in ("media_play", "media_pause", "volume_set", "play_media", "select_source"):
            try:
                dispatch_start = time.monotonic()
                c.ha("services/media_player/" + service, data)
                times["ha_dispatch_ms"] = (time.monotonic()-dispatch_start)*1000
                status = "reported"
                # Confirm only a fresh read from HA, never an optimistic state.
                observed = c.ha("states/" + entity)
                c.accept_state(observed)
                attrs = observed.get("attributes", {})
                matches = (action == "play" and observed.get("state") == "playing" or action == "pause" and observed.get("state") == "paused"
                           or action == "volume" and isinstance(attrs.get("volume_level"), (int, float)) and abs(attrs["volume_level"] - value) <= .015)
                if matches and attrs.get("assumed_state") is not True:
                    status = "confirmed"
            except Exception:
                # A timeout can follow an accepted command. It must never be replayed.
                status = "unknown"
        c.cloud("media-ack", {**token, "status": status})
        if keymap and c.command_wake:
            c.command_wake.signal("media")
        times["connector_total_ms"] = (time.monotonic()-started)*1000
        c.timing("media", claim, times)
        self.wake.set()

    def publish_loop(self):
        c = self.connector
        delay = .5
        while not c.stopping():
            if not c.ready.wait(.2):
                continue
            self.wake.clear()
            try:
                self.sync()
                delay = .5
            except Exception:
                logging.warning("Media readings are waiting for a connection; home readings continue.")
                delay = min(max(delay * 2, 2), 30)
            # HA changes wake this lane; neither commands nor favourite browsing block it.
            if delay == .5:
                # Bound bursts while retaining an event wake after each upload.
                c.halt.wait(.25)
                self.wake.wait(delay)
            else:
                c.halt.wait(delay)

    def browse_loop(self):
        c = self.connector
        while not c.stopping():
            if not c.ready.wait(.2):
                continue
            with c.lock:
                states = {key: dict(value) for key, value in c.current.items()
                          if key in self.selected and key in c.allowlist and c.stream_connected}
            for entity, state in states.items():
                if c.stopping():
                    return
                self.refresh_tv_remote(entity)
                if time.monotonic() - self.browsed_at.get(entity, -1000) > 180:
                    try:
                        self.browse(entity, state)
                        self.wake.set()
                    except Exception:
                        # Optional discovery cannot take down the playback publisher.
                        self.browsed_at[entity] = time.monotonic() - 170
            c.halt.wait(1)

    def run(self):
        c = self.connector
        if not self.selected:
            while not c.stopping():
                if c.ready.wait(.2):
                    try:
                        self.sync(force=True)
                    except Exception:
                        pass
                    return
            return
        self.radio.start()
        publisher = threading.Thread(target=self.publish_loop, name="homekind-media-readings", daemon=True)
        browser = threading.Thread(target=self.browse_loop, name="homekind-media-favourites", daemon=True)
        publisher.start()
        browser.start()
        delay = .5
        jobs = {}
        pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix='homekind-media-control')
        try:
            while not c.stopping():
                if not c.ready.wait(.2):
                    continue
                try:
                    for ident, job in list(jobs.items()):
                        if job.done():
                            del jobs[ident]
                            job.result()
                    available = 3-len(jobs)
                    if not available or c.collect_supported is False and jobs:
                        c.wait_commands('media', .05)
                        continue
                    claims = c.collect('media', available)
                    for claim in claims[:available]:
                        if c.stopping():
                            return
                        if claim['id'] not in jobs:
                            jobs[claim['id']] = pool.submit(self.execute, claim)
                    delay = .5
                except Exception:
                    logging.warning("Media controls are waiting for a connection; home readings continue.")
                    delay = min(max(delay * 2, 2), 30)
                if delay > .5:
                    c.halt.wait(delay)
                else:
                    interval = .12 if time.monotonic() < self.remote_active_until else None
                    c.wait_commands('media', .05 if claims else interval)
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
            self.wake.set()
            publisher.join(timeout=2)
            browser.join(timeout=2)
