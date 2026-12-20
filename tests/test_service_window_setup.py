"""Local pairing cleanup and delayed setup authorisation, without a live radio."""
from contextlib import nullcontext
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).parents[1] / "homekind_bridge"))
from bridge import BridgeError, Connector
from device_onboarding import DeviceOnboarding, LocalHome, z2m_route
from network_setup import NetworkSetup

SID = "71000000-0000-4000-8000-000000000001"
DID = "71000000-0000-4000-8000-000000000002"
ZHA = {"key": "zha", "kind": "zha"}


class SetupWindowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = 1800000000
        self.clock = lambda: self.now
        self.options = {"managed_settings": True, "management_id": "a" * 32, "entity_ids": []}
        self.manager = SimpleNamespace(
            directory=Path(tmp.name), settings=Path(tmp.name) / "settings.json",
            options=lambda: self.options, paired=lambda: True, lock=threading.RLock(),
            request=self.remote, changed=threading.Event())
        self.local = Mock()
        with patch("bridge.SERVICE_WINDOWS_ENABLED", True):
            self.client = Connector(self.options, tmp.name, request=self.local, clock=self.clock)
        self.client.credentials["bridge_id"] = SID
        self.client.ha_token = "synthetic"
        self.client._window_request = Mock(return_value=dict(
            protocol=1, permitted=True, bridge_id=SID, expires_ms=2000))
        self.worker = DeviceOnboarding(self.manager, clock=self.clock)
        self.worker.client = self.client
        self.worker.home = LocalHome(self.client, connect=lambda *a, **kw: nullcontext(None))
        self.worker.home.routes["zha"] = ZHA
        self.directive = dict(session_id=SID, management_id="a" * 32, expires_at="2027-01-15T08:02:00Z")

    def remote(self, url, token, body, **kw):
        if body["operation"] == "poll":
            return {"directive": dict(self.directive, id=DID, key="b" * 64, status="queued")}
        if body["operation"] == "ack":
            return {"accepted": True}
        self.now += 2
        return {"authorised": True}

    def test_only_local_zha_stop_works_without_permission(self):
        self.worker.saved.update(pair_dispatched=True, pair_closed=False, route=ZHA)
        self.worker.close_pairing()
        self.assertTrue(self.worker.saved["pair_closed"])
        with self.assertRaises(BridgeError):
            self.worker.home.pair(ZHA, 1)
        self.local.assert_called_once_with(self.client.ha_url + "/services/zha/permit",
                                           "synthetic", {"duration": 0})
        self.client._window_request.assert_not_called()

    def test_local_mqtt_stop_requires_valid_route_and_transaction(self):
        cfg = dict(device={"manufacturer": "Zigbee2MQTT", "model": "Bridge"},
                   command_topic="test/bridge/request/permit_join", state_topic="test/bridge/info",
                   payload_off='{"time":0}')
        route = z2m_route({"entities": [{"discovery_data": {"payload": cfg}}]})
        home = self.worker.home
        home.auth, home.query = Mock(), Mock()
        response = dict(status="ok", transaction="tx", data={"time": 0})
        home.receive = Mock(return_value={"id": 1, "event": {
            "topic": route["response_topic"], "retain": False, "payload": json.dumps(response)}})
        with patch("device_onboarding.secrets.token_hex", return_value="tx"):
            home.pair(route, 0)
        with self.assertRaises(BridgeError):
            home.pair(route, 1)
        with self.assertRaises(BridgeError):
            home.pair(dict(route, command_topic="other"), 0)
        self.local.assert_called_once_with(self.client.ha_url + "/services/mqtt/publish",
            "synthetic", {"topic": cfg["command_topic"], "qos": 0, "retain": False,
                          "payload": json.dumps({"time": 0, "transaction": "tx"})})
        self.client._window_request.assert_not_called()

    def test_late_pair_authorisation_never_starts_radio(self):
        with self.assertRaises(BridgeError):
            self.worker.act(dict(self.directive, mode="zigbee", adapter="zha",
                                 pair_until="2027-01-15T08:01:00Z"), self.options)
        self.assertFalse(self.worker.saved["pair_dispatched"])
        self.local.assert_not_called()

    def test_late_enrolment_never_changes_settings(self):
        row = dict(entity_id="sensor.test", fingerprint="test")
        self.worker.rows = [row]
        with self.assertRaises(BridgeError):
            self.worker.act(dict(self.directive, phase="approved", revision=1,
                                 approved=[dict(row, device_id=DID)]), self.options)
        self.assertFalse(self.manager.settings.exists())
        self.assertFalse(self.manager.changed.is_set())

    def test_late_network_authorisation_cannot_confirm_or_replay(self):
        home = Mock()
        home.confirm_only.return_value = True
        home.confirm.return_value = "connected"
        worker = NetworkSetup(self.manager, lambda c: home, clock=self.clock)
        worker.step(self.client, self.options)
        worker.step(self.client, self.options)
        home.locate.assert_called_once()
        home.confirm.assert_not_called()
