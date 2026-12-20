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
