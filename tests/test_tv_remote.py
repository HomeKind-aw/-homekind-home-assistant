"""Exercise the normal media claim path using a simulated Home Assistant TV."""
from service_fixture import paired
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "homekind_bridge"))
from bridge import Connector
from media_control import MediaControls, TV_KEYS, TV_REMOTE_TEMPLATE, TV_POWER_TEMPLATE


class TVRemoteTest(unittest.TestCase):
    def setUp(self):
        self.player = "media_player.lounge"
        self.remote = "remote.different_name"
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.calls = []
        self.responses = [self.remote]
        self.key = "up"
        self.allowed = True
        self.fail_send = False
        self.c = paired(Connector, {"entity_ids": [self.player], "media_control_entity_ids": [self.player]},
                           directory.name, request=self.request)
        self.c.ha_token = "local-test"
        self.c.credentials.update(bridge_id="test", token="cloud-test")
        self.c.stream_connected = True
        self.c.registry[self.player] = {"ha_device_id": "device-a", "ha_platform": "androidtv_remote"}
        self.c.current[self.player] = {"entity_id": self.player, "state": "on", "attributes": {}}
        self.worker = MediaControls(self.c)
        self.worker.refresh_tv_remote(self.player)

    def request(self, url, token, data=None):
        self.calls.append((url, data))
        if url.endswith("/template"):
            self.assertEqual(data["variables"], {"player": self.player, "selected_device": "device-a"})
            if data["template"] == TV_POWER_TEMPLATE:
                result = next(self.power_reads)
                if isinstance(result, Exception):
                    raise result
                if getattr(self, "on_power_read", None):
                    self.on_power_read()
                return result
            return self.responses
        if url.endswith("media-authorize"):
            return {"authorised": self.allowed, "entity_id": self.player, "action": getattr(self,"action","navigate"), "value": self.key}
        if (url.endswith("send_command") or "/services/media_player/turn_" in url) and self.fail_send:
            raise TimeoutError
        return {}

    def dispatch(self, key):
        self.key = key
        self.calls.clear()
        self.worker.execute({"id": "id", "lease_id": "lease"})
        return [d for u,d in self.calls if "/services/" in u]

    def test_advertises_only_capability_and_sends_each_key_once(self):
        self.worker.radio.catalogue = lambda: {}
        self.worker.sync()
        row = next(d["players"][0] for u,d in self.calls if u.endswith("media-sync"))
        self.assertIn("navigate", row["features"])
        self.assertNotIn(self.remote, str(row))
        for key, command in TV_KEYS.items():
            self.assertEqual(self.dispatch(key), [{"entity_id": self.remote, "command": command}])
            self.assertEqual(self.calls[-1][1]["status"], "reported")

    def test_media_keys_use_the_selected_remote(self):
        self.action = "tv_media"
        for key, command in {"quieter":"VOLUME_DOWN", "louder":"VOLUME_UP", "mute":"VOLUME_MUTE",
                             "play":"MEDIA_PLAY", "pause":"MEDIA_PAUSE", "back":"BACK", "home":"HOME"}.items():
            self.assertEqual(self.dispatch(key), [{"entity_id": self.remote, "command": command}])
        self.assertEqual(self.dispatch("power"), [])
        self.c.current[self.player]["state"] = "off"
        self.assertEqual(self.dispatch("louder"), [])

    def test_rechecks_permission_local_routing_and_power(self):
        for value in ["power", {}, None]:
            self.assertEqual(self.dispatch(value), [])
        for rows in [[], ["remote.other"], [self.remote, "remote.other"], ["switch.lounge"]]:
            self.responses = rows
            self.assertEqual(self.dispatch("ok"), [])
        self.responses = [self.remote]
        self.allowed = False
        self.assertEqual(self.dispatch("ok"), [])
        self.allowed = True
        self.c.current[self.player]["state"] = "off"
        self.assertEqual(self.dispatch("ok"), [])
        self.c.current[self.player]["state"] = "on"
        self.c.stream_connected = False
        self.assertEqual(self.dispatch("ok"), [])
        self.c.stream_connected = True
        self.c.registry[self.player]["ha_platform"] = "cast"
        self.assertEqual(self.dispatch("ok"), [])
        self.c.registry[self.player]["ha_platform"] = "androidtv_remote"
        self.c.allowlist.clear()
        self.assertEqual(self.dispatch("ok"), [])

    def test_rapid_keys_reuse_route_until_registry_changes(self):
        self.c.tv_registry_live = True
        for index, key in enumerate(("right", "right", "ok")):
            self.assertEqual(self.dispatch(key), [{"entity_id": self.remote, "command": TV_KEYS[key]}])
            self.assertEqual(sum(url.endswith("/template") for url, _ in self.calls), int(index == 0))
        self.c.tv_registry_epoch += 1
        self.responses = ["remote.replaced"]
        self.assertEqual(self.dispatch("ok"), [])

    def test_timeout_does_not_resend(self):
        self.fail_send = True
        self.assertEqual(len(self.dispatch("left")), 1)
        self.assertEqual(self.calls[-1][1]["status"], "unknown")

    def test_native_tv_advertises_each_supported_power_action_only(self):
        state = self.c.current[self.player]
        self.worker.radio.catalogue = lambda: {}
        def features():
            self.worker.sync(force=True)
            rows = self.calls[-1][1]["players"]
            return set(rows[0]["features"]) & {"on", "off"} if rows else set()
        for flags, expected in [(128, {"on"}), (256, {"off"}), (384, {"on", "off"}), (True, set())]:
            state["attributes"] = {"device_class": "tv", "supported_features": flags, "assumed_state": True}
            self.assertEqual(features(), expected)
        state["attributes"] = {"device_class": "speaker", "supported_features": 384}
        self.assertEqual(features(), set())
        state["attributes"]["device_class"] = "tv"
        state["state"] = "unavailable"
        self.assertEqual(features(), set())
        state["state"] = "off"
        self.c.registry[self.player]["ha_platform"] = "cast"
        self.assertEqual(features(), set())
        self.c.registry[self.player]["ha_platform"] = "androidtv_remote"
        self.c.stream_connected = False
        self.assertEqual(features(), set())

    def test_directional_power_calls_once_and_confirms_only_an_observed_state(self):
        for action, before, after in [("off", "on", "off"), ("on", "off", "on")]:
            self.action = action
            def report(state, assumed=False):
                return {"state":state, "features":384, "assumed":assumed}
            def run(first, last, status, dispatch=True):
                self.power_reads = iter([first, last])
                self.assertEqual(self.dispatch(None), [{"entity_id":self.player}] if dispatch else [])
                services = [u.rsplit("/", 1)[-1] for u,_ in self.calls if "/services/" in u]
                self.assertEqual(services, ["turn_" + action] if dispatch else [])
                self.assertEqual(self.calls[-1][1]["status"], status)
            run(report(before), report(after), "confirmed")
            run(report(after), None, "confirmed", False)
            run(report(before), report(before), "reported")
            run(report(before), report(after, assumed=True), "reported")
            run(report(after, assumed=True), report(after, assumed=True), "reported")
            run(report(before), TimeoutError(), "reported")
            self.fail_send = True
            run(report(before), None, "unknown")
            self.fail_send = False
            for bad in [{}, TimeoutError(), {"state":before, "features":0, "assumed":False}, report("unknown")]:
                run(bad, None, "failed", False)
            self.assertEqual(self.dispatch("POWER"), [])
            self.assertEqual(self.dispatch({}), [])

    def test_power_requires_the_bound_tv_and_current_access(self):
        self.action = "off"
        self.power_reads = iter([{"state":"on", "features":256, "assumed":False}])
        self.on_power_read = self.c.allowlist.clear
        self.assertEqual(self.dispatch(None), [])
        self.assertEqual(self.calls[-1][1]["status"], "failed")
        self.c.allowlist.add(self.player)
        self.on_power_read = None
        self.allowed = False
        self.assertEqual(self.dispatch(None), [])
        self.assertFalse(any(u.endswith("/template") for u,_ in self.calls))
        self.allowed = True
        self.c.registry[self.player]["ha_platform"] = "cast"
        self.assertEqual(self.dispatch(None), [])
        self.assertEqual(self.calls[-1][1]["status"], "failed")

    def test_old_media_server_keeps_existing_controls(self):
        state = self.c.current[self.player]
        state["attributes"] = {"device_class":"tv", "supported_features":(1|4|128|256|512|16384|1048576)}
        self.worker.choices[self.player] = {"fav":{"label":"Music"}}
        self.worker.radio.catalogue = lambda: {}
        reports = []
        def sync(operation, payload):
            self.assertEqual(operation, "media-sync")
            features = payload["players"][0]["features"]
            reports.append(features)
            if len(features) > 8:
                raise RuntimeError("HTTP 400")
        self.c.cloud = sync
        self.worker.sync()
        self.assertIn("on", reports[0])
        self.assertEqual(reports[1], [f for f in reports[0] if f not in ("on", "off")])

    def test_live_power_template_guards_device_and_platform(self):
        try:
            from jinja2 import Environment
        except ImportError:
            self.skipTest("Jinja template test runs with Jinja installed")
        env = Environment()
        env.filters["to_json"] = json.dumps
        attrs = {"supported_features":384, "device_class":"tv", "assumed_state":True}
        env.globals.update(device_id=lambda e:"a", states=lambda e:"on",
                           state_attr=lambda e, k:attrs.get(k), integration_entities=lambda platform:[self.player])
        template = env.from_string(TV_POWER_TEMPLATE)
        def read(player, device):
            return json.loads(template.render(player=player, selected_device=device))
        self.assertEqual(read(self.player,"a"), {"state":"on","assumed":True,"features":384})
        self.assertEqual(read(self.player,"b"), {})
        self.assertEqual(read("media_player.cast","a"), {})
        attrs["device_class"] = "speaker"
        self.assertEqual(read(self.player,"a"), {})

    def test_template_pairs_exactly_one_remote_on_same_android_tv(self):
        try:
            from jinja2 import Environment
        except ImportError:
            self.skipTest("Jinja template test runs in the software suite with Jinja installed")
        env = Environment()
        env.filters["to_json"] = json.dumps
        env.tests["match"] = lambda text, pattern: bool(re.match(pattern, text))
        env.globals.update(device_id=lambda e: "device-a", has_value=lambda e: True)
        template = env.from_string(TV_REMOTE_TEMPLATE)
        def resolve(same_device, android, selected="device-a"):
            return json.loads(template.render(player=self.player, selected_device=selected,
                              device_entities=lambda _:same_device, integration_entities=lambda _:android))
        rows = [self.player,self.remote]
        self.assertEqual(resolve(rows,rows), [self.remote])
        self.assertEqual(resolve(rows,rows,"device-b"), [])
        self.assertEqual(resolve(rows,[self.remote]), [])
        self.assertEqual(resolve([self.player],rows), [])
        self.assertEqual(resolve(rows + ["remote.second"], rows + ["remote.second"]), [])
        env.globals["has_value"] = lambda _:False
        self.assertEqual(resolve(rows,rows), [])
