"""Exercise the normal media claim path using a simulated Home Assistant TV."""
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "homekind_bridge"))
from bridge import Connector
from media_control import MediaControls, TV_KEYS, TV_REMOTE_TEMPLATE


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
        self.c = Connector({"entity_ids": [self.player], "media_control_entity_ids": [self.player]},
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
            return self.responses
        if url.endswith("media-authorize"):
            return {"authorised": self.allowed, "entity_id": self.player, "action": getattr(self,"action","navigate"), "value": self.key}
        if url.endswith("send_command") and self.fail_send:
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
