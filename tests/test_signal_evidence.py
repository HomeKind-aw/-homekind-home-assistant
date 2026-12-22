"""Synthetic signal evidence. No household, broker, radio or cloud connection."""
from datetime import datetime, timezone
from http.client import HTTPConnection
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "homekind_bridge"))
import availability
import bridge
import device_onboarding
import setup_server
import system_health

NOW = 1797976800
SENSOR = "binary_sensor.test_door"
DEVICE = "a" * 32
UNIQUE = "test-door"
TOPIC = "zigbee2mqtt/fixture"
ENTRY = dict(entity_id=SENSOR, device_id=DEVICE, platform="mqtt", unique_id=UNIQUE)


def stamp(offset):
    return datetime.fromtimestamp(NOW + offset, timezone.utc).isoformat()


def row(entity=SENSOR, value="off", at=-12, report=None, **attrs):
    return dict(entity_id=entity, state=value, last_changed=stamp(at), last_updated=stamp(at),
                last_reported=stamp(at if report is None else report),
                attributes={"device_class":"door" if entity == SENSOR else "", **attrs})


def discovery(**overrides):
    payload = dict(unique_id=UNIQUE, state_topic=TOPIC,
                   availability=[{"topic":"zigbee2mqtt/bridge/state"}, {"topic":TOPIC + "/availability"}],
                   availability_mode="all")
    payload.update(overrides)
    return {"entities":[{"entity_id":SENSOR, "discovery_data":{"payload":payload},
                         "subscriptions":[{"messages":[{"payload":"do not show"}]}]}]}


class Evidence(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = bridge.Connector({"entity_ids":[SENSOR]}, self.temp.name, clock=lambda:NOW,
                                     request=Mock(side_effect=AssertionError("Unexpected service request")))
        self.home.stream_connected = True
        self.home.tracked = [{"entity_id":SENSOR}]
        bridge.HAStream(self.home, connect=Mock()).registry({2:[ENTRY]})

    def test_states_and_repeat_reports_are_distinct_from_connectivity(self):
        for state, expected in [
            (None, "Missing"), (row(value="unknown"), "Unconfirmed"),
            (row(assumed_state=True), "Unconfirmed"), (row(restored=True), "No signal"),
            (row(value="unavailable"), "No signal"), (row(at=-86400), "Report recorded"),
            (row(at=-86400, report=-6), "Reported again"),
            (row(report=-50), "Report time unknown"), (row(report=10), "Report time unknown"),
        ]:
            with self.subTest(state=state):
                self.assertEqual(availability.signal(state, NOW), expected)
        for bad in (None, False, "", "yesterday", "2026-12-11T12:00:00", "a" * 600):
            self.assertEqual(availability.signal({**row(), "last_reported":bad}, NOW), "Report time unknown")

    def test_discovery_requires_exact_device_availability(self):
        self.assertTrue(availability.device_availability(discovery(), UNIQUE))
        self.assertTrue(availability.device_availability(
            discovery(availability=[], availability_topic=TOPIC + "/availability"), UNIQUE))
        for bad in (
            {}, {"entities": [None] * 501}, {"entities": [{"discovery_data":None}]},
            discovery(unique_id="other"), discovery(availability_mode="any"),
            discovery(availability_mode="latest"), discovery(availability={"topic":"zigbee2mqtt/bridge/state"}),
            discovery(availability={"topic":"zigbee2mqtt/other/availability"}),
            discovery(state_topic="zigbee2mqtt/bridge/state",
                      availability=[{"topic":"zigbee2mqtt/bridge/state/availability"}]),
            discovery(state_topic="zigbee2mqtt/+", availability=[{"topic":"zigbee2mqtt/+/availability"}]),
        ):
            self.assertFalse(availability.device_availability(bad, UNIQUE), bad)

    def test_one_local_lookup_per_device_no_raw_mqtt_or_stored_data(self):
        battery = "sensor.test_battery"
        self.home.allowlist.add(battery)
        self.home.registry[battery] = {**self.home.registry[SENSOR], "ha_unique_id":"other-sensor"}
        self.home.ha = Mock(return_value=[row(report=-4), row(battery, "72"), row("sensor.unselected", "3")])
        with patch.object(device_onboarding, "LocalHome") as factory:
            local = factory.return_value
            local.query.return_value = discovery()
            result = availability.inspect(self.home, [SENSOR, battery, "sensor.unselected"])
            local.query.assert_called_once_with(local.socket.return_value.__enter__.return_value,
                                                 1, "mqtt/device/debug_info", device_id=DEVICE)
        self.home.ha.assert_called_once_with("states", timeout=5)
        self.assertEqual(result, [
            {"entity":SENSOR, "status":"Reported again", "age":4, "availability":"Detected"},
            {"entity":battery, "status":"Report recorded", "age":12, "availability":"Check locally"},
        ])
        self.assertFalse(self.home.pending)
        self.assertFalse(self.home.outbox_file.exists())

    def test_unavailable_mqtt_permissions_do_not_report_known_coverage(self):
        self.home.ha = Mock(return_value=[row()])
        with patch.object(device_onboarding, "LocalHome", side_effect=PermissionError("private detail")):
            rows = availability.inspect(self.home, [SENSOR])
        self.assertEqual(rows[0]["availability"], "Check locally")
        self.assertNotIn("private detail", str(rows))

    def test_absent_and_personal_entities_never_mix(self):
        missing = {"sensor.temperature", "binary_sensor.door", "switch.lamp"}
        private = {"sensor.sleep_duration", "sensor.private_heart_rate", "sensor.homekind_health_123_steps",
                   "sensor.generic", "sensor.missing_generic", "camera.personal", "media_player.tv"}
        self.home.allowlist.update(missing | private)
        self.home.tracked.extend([{"entity_id":key, "kind":"health"}
                                  for key in ("sensor.generic", "sensor.missing_generic")])
        self.home.ha = Mock(return_value=[row("sensor.generic", "100"), row("sensor.sleep_duration", "30"),
                                          row("sensor.not_selected", "2"), row("camera.personal", "on")])
        result = availability.inspect(self.home, missing | private | {"sensor.not_selected"})
        self.assertEqual({r["entity"] for r in result}, missing)
        self.assertTrue(all(r["status"] == "Missing" and r["age"] is None for r in result))

    def test_restored_readings_and_retained_attributes_cannot_look_current(self):
        for entity, value, attrs in [
            (SENSOR, "on", {}), ("sensor.indoor", "21.6", {"device_class":"temperature"}),
            ("switch.plug", "on", {}), ("light.lamp", "on", {"brightness":124}),
            ("climate.ac", "heat", {"current_temperature":19, "temperature":22, "hvac_action":"heating"}),
        ]:
            with self.subTest(entity=entity):
                reading = bridge.observation(row(entity, value, restored=True, **attrs))
                self.assertEqual(reading["state"], "unavailable")
                self.assertFalse((attrs.keys() & reading.keys()) - {"device_class"})
        for value in ("unknown", "unavailable"):
            reading = bridge.observation(row("climate.ac", value, current_temperature=19, temperature=22))
            self.assertFalse({"current_temperature", "temperature"} & reading.keys())
            self.assertIn("capabilities", reading)
        actual = bridge.observation(row("climate.ac", "heat", current_temperature=19, temperature=22))
        self.assertEqual(actual["current_temperature"], 19)
        self.assertEqual(actual["temperature"], 22)

    def test_restored_contact_does_not_create_a_door_event(self):
        self.home.journal = Mock(allowed={SENSOR:("device", "key")})
        self.home.accept_state(row(value="on", restored=True))
        self.assertEqual(self.home.pending[SENSOR]["state"], "unavailable")
        self.home.journal.add.assert_not_called()

    def test_restored_button_does_not_create_an_action(self):
        key = "event.test_button"
        self.home.allowlist.add(key)
        self.home.tracked.append({"entity_id":key})
        self.home.accept_state(row(key, stamp(-4), device_class="button", event_type="single", restored=True))
        self.assertNotIn(key, self.home.current)
        self.assertFalse(self.home.pending)

    def test_reconcile_corrects_only_the_missed_outage_without_recreating_events(self):
        c = self.home
        c.accept_state(row())
        c.journal = Mock(allowed={SENSOR:("device", "key")})
        availability.reconcile(c, [row(value="unavailable", at=-9)], [ENTRY])
        self.assertEqual(c.pending[SENSOR]["state"], "unavailable")
        self.assertEqual(c.pending[SENSOR]["last_updated"], stamp(-9))
        c.pending.clear()
        for new in (row(value="unavailable", at=-9), row(value="on", at=-5)):
            availability.reconcile(c, [new], [ENTRY])
        self.assertFalse(c.pending)
        self.assertEqual(c.current[SENSOR]["state"], "unavailable")
        c.journal.add.assert_not_called()

    def test_snapshot_cannot_displace_a_live_state_or_a_more_recent_repeat_report(self):
        c = self.home
        for latest in (row(at=-3), row(at=-5), row(at=-20, report=-1)):
            c.current = {SENSOR:latest}
            availability.reconcile(c, [row(value="unavailable", at=-5)], [ENTRY])
            self.assertFalse(c.pending)
            self.assertEqual(c.current[SENSOR], latest)

    def test_ignore_mismatched_registry_future_stopped_and_disconnected_snapshots(self):
        c = self.home
        c.current[SENSOR] = row()
        offline = row(value="unavailable", at=-3)
        for registry in (None, [], [{**ENTRY,"disabled_by":"user"}], [{**ENTRY,"platform":"tplink"}],
                         [{**ENTRY,"device_id":"b"*32}], [{**ENTRY,"unique_id":"replacement"}]):
            availability.reconcile(c, [offline], registry)
            self.assertFalse(c.pending, registry)
        availability.reconcile(c, [row(value="unavailable", at=6)], [ENTRY])
        self.assertFalse(c.pending)
        c.stream_connected = False
        availability.reconcile(c, [offline], [ENTRY])
        self.assertFalse(c.pending)
        c.stream_connected = True
        c.halt.set()
        availability.reconcile(c, [offline], [ENTRY])
        self.assertFalse(c.pending)

    def test_system_snapshot_catches_restored_state_and_never_exports_diagnostic_details(self):
        c = self.home
        c.current[SENSOR] = row()
        c.ha = Mock(side_effect=[{"version":"2026.12.2"}, [row(at=-2, value="on", restored=True,
                                                                friendly_name="private fixture")]])
        monitor = system_health.SystemHealth(c)
        monitor.registries = Mock(return_value=([], [], [ENTRY]))
        report = monitor.snapshot()
        self.assertTrue(report["checks"]["ha_api"])
        self.assertEqual(c.pending[SENSOR]["state"], "unavailable")
        for forbidden in (SENSOR, DEVICE, UNIQUE, "private fixture", "last_reported"):
            self.assertNotIn(forbidden, json.dumps(report))

    def manager(self):
        with patch.object(setup_server, "HealthImports", side_effect=OSError()):
            manager = setup_server.SetupManager(self.temp.name, Path(self.temp.name) / "unused.json")
        manager.settings.write_text(json.dumps({"entity_ids":[SENSOR]}))
        manager.connector = self.home
        return manager

    def test_ingress_allows_fixed_read_only_signal_report_and_empty_watchdog(self):
        manager = self.manager()
        self.home.registry.clear()
        self.home.ha = Mock(return_value=[row(friendly_name="private fixture")])
        with setup_server.SetupServer(("127.0.0.1", 0), manager) as server:
            worker = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
            worker.start()
            def request(method, path):
                connection = HTTPConnection(*server.server_address, timeout=3)
                try:
                    connection.request(method, path, headers={"X-Forwarded-For":"172.30.32.2"})
                    response = connection.getresponse()
                    self.assertEqual(response.getheader("Cache-Control"), "no-store")
                    return response.status, response.read()
                finally:
                    connection.close()
            try:
                self.assertEqual(request("GET", "/api/signals")[0], 403)
                self.assertEqual(request("GET", "/watchdog"), (200, b""))
                self.home.ha.assert_not_called()
                server.ingress_ip = "127.0.0.1"
                self.assertEqual(request("POST", "/api/signals")[0], 404)
                self.assertEqual(request("GET", "/api/signals?entity=sensor.unselected")[0], 404)
                status, body = request("GET", "/api/signals")
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body), {"rows":[{"entity":SENSOR, "status":"Report recorded",
                                                          "age":12, "availability":None}]})
                self.home.ha.assert_called_once_with("states", timeout=5)
            finally:
                server.shutdown()
                worker.join()

    def test_revoke_replace_and_stop_while_receiving_results(self):
        manager = self.manager()
        self.addCleanup(manager.stopped.set)
        for change in (manager.changed.set, self.home.halt.set, lambda: setattr(manager, "connector", None),
                       self.home.allowlist.clear,
                       lambda: manager.settings.write_text(json.dumps({"entity_ids":[]}))):
            def during_inspect(*_):
                change()
                return [{"entity":SENSOR}]
            with patch.object(availability, "inspect", side_effect=during_inspect) as inspect:
                with self.assertRaises(setup_server.SetupError):
                    manager.signals()
                inspect.assert_called_once()
                self.assertFalse(manager.signal_lock.locked())
            manager.changed.clear()
            self.home.halt.clear()
            self.home.allowlist.add(SENSOR)
            manager.connector = self.home

    def test_inspection_cannot_overlap_or_leak_an_internal_failure(self):
        manager = self.manager()
        self.addCleanup(manager.stopped.set)
        self.home.ha = Mock(side_effect=TimeoutError("private service detail"))
        with manager.signal_lock, self.assertRaises(setup_server.SetupError):
            manager.signals()
        self.home.ha.assert_not_called()
        with self.assertRaises(setup_server.SetupError) as error:
            manager.signals()
        self.assertNotIn("private service detail", str(error.exception))
        self.assertFalse(manager.signal_lock.locked())

    def test_snapshot_isolated_from_reconciliation_failure_and_live_event_race(self):
        c = self.home
        c.current[SENSOR] = row()
        c.ha = Mock(side_effect=[{"version":"2026.12.2"}, [row(value="unavailable", at=-5)]] * 2)
        monitor = system_health.SystemHealth(c)
        def registry_during_live_update():
            c.accept_state(row(value="on", at=-2))
            return [], [], [ENTRY]
        monitor.registries = registry_during_live_update
        self.assertTrue(monitor.snapshot()["checks"]["ha_api"])
        self.assertEqual(c.pending[SENSOR]["state"], "on")
        with patch.object(availability, "reconcile", side_effect=ValueError("unavailable")):
            self.assertTrue(monitor.snapshot()["checks"]["ha_api"])
        self.assertEqual(c.pending[SENSOR]["state"], "on")
