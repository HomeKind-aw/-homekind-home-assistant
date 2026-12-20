"""Run offline with python -m unittest discover -s tests -p test_home_service_window.py."""
import tempfile
import unittest
from unittest.mock import patch

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1] / "homekind_bridge"))
from bridge import BridgeError, Connector


class ServiceWindowTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tick = 1234.0
        self.wall = 1800000000.0
        self.trace = []
        self.reply = dict(protocol=1, permitted=True, expires_ms=15000, bridge_id="fixture")
        self.lag = 0
        tick = patch("bridge.time.monotonic", side_effect=lambda: self.tick)
        tick.start()
        self.addCleanup(tick.stop)
        with patch("bridge.SERVICE_WINDOWS_ENABLED", True):
            self.c = Connector({"entity_ids": ["light.demo"]}, tmp.name, request=self.send,
                               clock=lambda: self.wall)
        self.c.credentials["bridge_id"] = "fixture"
        self.c.cloud_root = "https://example.invalid/bridge"

    def send(self, url, token, data=None, **kw):
        self.trace.append((url.rsplit("/", 1)[-1], data))
        if url == self.c.cloud_root + "/service-window":
            self.assertEqual(data, {"bridge_id": "fixture"})
            self.tick += self.lag
            return self.reply
        if url == self.c.cloud_root + "/sync":
            return {"tracked": []}
        raise AssertionError("Unexpected outbound request")

    def test_denied(self):
        self.reply["permitted"] = False
        credentials = dict(self.c.credentials)
        for fn in (self.c.sync, self.c.stream_sync, lambda: self.c.cloud("poll"),
                   lambda: self.c.cloud("authorize"), lambda: self.c.cloud("ack")):
            with self.assertRaises(BridgeError):
                fn()
        self.assertEqual(self.trace, [("service-window", {"bridge_id": "fixture"})])
        self.assertEqual(self.c.credentials, credentials)
        self.assertEqual(self.c.allowlist, {"light.demo"})

    def test_deadline(self):
        self.c.stream_sync()
        self.assertEqual([t for t, _ in self.trace], ["service-window", "sync"])
        self.tick += 15
        with self.assertRaises(BridgeError):
            self.c.cloud("sync", {"states": [{"entity_id": "light.demo"}]})
        with self.assertRaises(BridgeError):
            self.c.ha("services/light/turn_on", {"entity_id": "light.demo"})
        self.assertEqual(len(self.trace), 2)

    def test_latency(self):
        self.lag = 15
        with self.assertRaises(BridgeError):
            self.c.stream_sync()
        self.assertEqual(len(self.trace), 1)

    def test_time_jump(self):
        self.c._ensure_window()
        self.wall += 15
        self.assertFalse(self.c._valid_window())
        self.wall -= 16
        self.assertFalse(self.c._valid_window())

    def test_untrusted_response(self):
        for field, value in [("bridge_id", "other"), ("protocol", True), ("permitted", 1),
                             ("expires_ms", True), ("expires_ms", 0), ("expires_ms", 15001)]:
            with self.subTest(field=field, value=value):
                self.tick += 6
                with patch.dict(self.reply, {field: value}):
                    with self.assertRaises(BridgeError):
                        self.c.stream_sync()
                self.assertFalse(self.c._valid_window())
        self.assertEqual(len(self.trace), 6)

    def test_reconnection(self):
        self.c._ensure_window()
        first = self.c.history_floor
        self.tick += 16
        self.wall += 16
        self.reply["permitted"] = False
        with self.assertRaises(BridgeError):
            self.c.stream_sync()
        self.tick += 6
        self.wall += 6
        self.reply["permitted"] = True
        self.c.stream_sync()
        self.assertGreater(self.c.history_floor, first)
        self.assertEqual([t for t, _ in self.trace], ["service-window"] * 3 + ["sync"])

    def test_denied_network_never_sends_local_data(self):
        from camera_relay import CameraRelay
        from system_health import SystemHealth
        self.reply["permitted"] = False
        relay = CameraRelay(self.c)
        relay.emit({"candidate": "local-only"})
        with self.assertRaises(BridgeError):
            relay.exchange()
        report = SystemHealth(self.c)
        with patch.object(report, "snapshot", return_value={"report": "private"}):
            with self.assertRaises(BridgeError):
                report.once()
        self.assertEqual(self.trace, [("service-window", {"bridge_id": "fixture"})])

    def test_expiry_at_socket_dispatch(self):
        from control_transport import HACommands
        from unittest.mock import Mock
        self.c._ensure_window()
        command = HACommands(self.c, connect=lambda: None)
        command.socket = Mock()
        command.connected.set()
        self.tick += 15
        with self.assertRaises(BridgeError):
            command.call("light", "turn_on", {"entity_id": "light.demo"})
        command.socket.send.assert_not_called()
        self.assertFalse(command.pending)

    def test_expired_signal_response_cannot_start_a_camera(self):
        from camera_relay import CameraRelay
        from unittest.mock import Mock
        self.c._ensure_window()
        def expired(*args):
            self.tick += 15
            return {"sessions": [{"id": "a" * 36, "entity_id": "camera.demo"}]}
        self.c.request = expired
        factory = Mock()
        relay = CameraRelay(self.c, session_factory=factory)
        with self.assertRaises(BridgeError):
            relay.exchange()
        factory.assert_not_called()

    def test_repair_invalidates_cached_permission(self):
        self.c._ensure_window()
        self.c.credentials["bridge_id"] = "new"
        with self.assertRaises(BridgeError):
            self.c._check_window()
        self.assertEqual(len(self.trace), 1)

    def test_stale_sync_batch_cannot_cross_a_gap(self):
        self.c._ensure_window()
        old = self.c.history_floor
        self.tick += 20
        self.wall += 20
        self.c._ensure_window()
        with self.assertRaises(BridgeError):
            self.c.cloud("sync", {"states": []}, floor=old)
        self.assertEqual([name for name, _ in self.trace], ["service-window"] * 2)

    def test_pre_window_event_is_never_made_new_by_a_snapshot(self):
        self.c._ensure_window()
        old = self.c.history_time(self.wall - 1)
        event = dict(entity_id="event.demo", state=old, last_updated=old, last_changed=old,
                     attributes=dict(device_class="button", event_type="single"))
        self.c.allowlist.add("event.demo")
        self.c.tracked = [{"entity_id": "event.demo"}]
        self.c.stream_connected = True
        self.c.accept_state(event, snapshot=True)
        self.assertTrue(self.c.pending)
        self.c.stream_sync()
        self.assertEqual(self.trace[-1][1]["states"], [])
        self.c.tracked = [{"entity_id": "event.demo"}]
        with patch.object(self.c, "ha", return_value=[event]):
            self.c.sync()
        self.assertEqual(self.trace[-1][1]["states"], [])
        current = self.c.history_time(self.wall)
        self.assertFalse(self.c._event_allowed(dict(event, last_changed=current), self.c.history_floor))
        self.assertTrue(self.c._event_allowed(dict(event, state=current, last_changed=current), self.c.history_floor))

    def test_missing_endpoint_does_not_downgrade_an_enabled_build(self):
        with patch.object(self.c, "_window_request", side_effect=BridgeError("HTTP 404")):
            with self.assertRaises(BridgeError):
                self.c.stream_sync()
        self.assertFalse(self.c._valid_window())
        self.assertFalse(self.trace)


class ReleaseCompatibilityTest(unittest.TestCase):
    def test_released_build_does_not_need_a_window_even_if_settings_request_it(self):
        calls = []

        def send(url, token, data=None, **kwargs):
            calls.append(url.rsplit("/", 1)[-1])
            if calls[-1] == "states":
                return []
            if calls[-1] == "sync":
                return {"tracked": []}
            if calls[-1] in ("poll", "turn_on"):
                return {}
            raise AssertionError("Unexpected request in the released build")

        with tempfile.TemporaryDirectory() as directory:
            c = Connector({"entity_ids": ["light.demo"], "read_only": False,
                           "service_windows_enabled": True}, directory, request=send)
            c.credentials["bridge_id"] = "fixture"
            c.ha_token = "synthetic"
            c.sync()
            c.stream_sync()
            c.cloud("poll")
            c.ha("services/light/turn_on", {"entity_id": "light.demo"})
            self.assertEqual(calls, ["states", "sync", "sync", "poll", "turn_on"])
            self.assertIsNone(c._lease)

    def test_enabled_build_requires_matching_pairing_for_configuration(self):
        from setup_server import SetupManager
        from bridge import atomic_json
        from unittest.mock import Mock

        with tempfile.TemporaryDirectory() as directory, patch("bridge.SERVICE_WINDOWS_ENABLED", True):
            request = Mock(return_value={})
            manager = SetupManager(directory, str(Path(directory) / "options.json"), request=request)
            self.addCleanup(manager.stopped.set)
            atomic_json(manager.credentials, {"bridge_id": "test-bridge", "token": "c" * 64})
            manager.configuration_once()
            request.assert_not_called()
            c = Connector({}, directory, request=request)
            manager.connector = c
            c.credentials["bridge_id"] = "other"
            manager.configuration_once()
            request.assert_not_called()
            c.credentials["bridge_id"] = "test-bridge"
            c._window_request = Mock(return_value={"permitted": False})
            with self.assertRaises(BridgeError):
                manager.configuration_once()
            c._window_request.assert_called_once_with("test-bridge")
            request.assert_not_called()
