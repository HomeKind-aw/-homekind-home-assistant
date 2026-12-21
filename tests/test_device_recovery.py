"""Synthetic Home Assistant registry, permission and recovery evidence checks."""
import datetime as dt
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).parents[1] / "homekind_bridge"))
from bridge import BridgeError
from device_recovery import RecoveryHome, confirmed, valid_job


NOW = dt.datetime(2026, 12, 21, tzinfo=dt.timezone.utc).timestamp()
ENTRY = "01J0H534R70N9M1ABCDEF00001"
OTHER = "01J0H534R70N9M1ABCDEF00002"
AC = "climate.unit"
ZONE = "climate.study"


def stamp(offset):
    return dt.datetime.fromtimestamp(NOW + offset, dt.timezone.utc).isoformat()


def identity(entity=AC, platform="airtouch5", unique="ac_0", device="b"):
    return {"entity_id": entity, "ha_device_id": device * 32,
            "ha_platform": platform, "ha_unique_id": unique}


def request(*devices, mode="reload"):
    return {"protocol": 1, "management_id": "a" * 32,
            "request_id": "71000000-0000-4000-8000-000000000001",
            "target_entity_id": devices[0]["entity_id"], "expires_at": stamp(30),
            "mode": mode, "devices": list(devices)}


def options(job):
    return {"managed_settings": True, "management_id": "a" * 32, "read_only": False,
            "entity_ids": [d["entity_id"] for d in job["devices"]]}


def reading(entity, state="unavailable", updated=-120, **attributes):
    return {"entity_id": entity, "state": state, "attributes": attributes,
            "last_changed": stamp(-3600), "last_updated": stamp(updated),
            "last_reported": stamp(updated)}


class RecoveryPermissionTests(unittest.TestCase):
    def test_only_a_current_request_for_locally_selected_devices(self):
        job = request(identity(), identity(ZONE, unique="zone_1", device="c"))
        local = options(job)
        self.assertTrue(valid_job(job, local, NOW))
        for change in ({"managed_settings": False}, {"management_id": "b" * 32}, {"read_only": True},
                       {"entity_ids": [ZONE]}, {"entity_ids": [AC]}):
            with self.subTest(change=change):
                self.assertFalse(valid_job(job, {**local, **change}, NOW))
        for change in ({"protocol": True}, {"protocol": 2}, {"mode": "restart"},
                       {"mode": "refresh"}, {"expires_at": "2026-12-21T00:00:30"},
                       {"target_entity_id": ZONE, "devices": [identity()]},
                       {"request_id": "not-a-uuid"}, {"expires_at": stamp(0)},
                       {"expires_at": stamp(3600)}, {"expires_at": "no date"},
                       {"devices": []}, {"devices": [identity(), identity()]},
                       {"entry_id": ENTRY}, {"service": "homeassistant.restart"},
                       {"devices": [{**identity(), "host": "other.invalid"}]}):
            with self.subTest(change=change):
                self.assertFalse(valid_job({**job, **change}, local, NOW))

    def test_invalid_or_incomplete_identity_is_rejected(self):
        for field, value in (("ha_unique_id", ""), ("ha_device_id", "invalid"),
                             ("ha_platform", ""), ("entity_id", "climate.*")):
            with self.subTest(field=field):
                job = request({**identity(), field: value})
                self.assertFalse(valid_job(job, options(job), NOW))

    def test_personal_readings_and_unrelated_platforms_are_excluded(self):
        for job in (request(identity("sensor.homekind_health_steps", "mqtt"), mode="refresh"),
                    request(identity(), identity("switch.lamp", "tplink", "plug_1", "c"))):
            with self.subTest(job=job):
                self.assertFalse(valid_job(job, options(job), NOW))


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.registry, self.entries, self.states = [], [], []
        self.home = RecoveryHome(SimpleNamespace(ha=self.read_states), connect=MagicMock())
        self.home.socket = MagicMock()
        self.home.auth = MagicMock()
        self.home.query = self.query

    def query(self, ws, ident, kind):
        return {(1, "config/entity_registry/list"): self.registry,
                (2, "config_entries/get"): self.entries}[ident, kind]

    def read_states(self, path, data=None, timeout=12):
        self.assertEqual(path, "states")
        self.assertIsNone(data)
        return self.states

    def add(self, device, entry=ENTRY, state="unavailable"):
        if not any(row["entry_id"] == entry for row in self.entries):
            self.entries.append({"entry_id": entry, "domain": device["ha_platform"],
                                 "state": "loaded", "supports_unload": True,
                                 "disabled_by": None, "source": "user"})
        self.registry.append({"entity_id": device["entity_id"], "platform": device["ha_platform"],
                              "unique_id": device["ha_unique_id"], "device_id": device["ha_device_id"],
                              "config_entry_id": entry, "disabled_by": None})
        self.states.append(reading(device["entity_id"], state))
        return device

    def snapshot(self, *devices, mode="reload", verifying=False):
        job = request(*devices, mode=mode)
        return self.home.snapshot(job, set(options(job)["entity_ids"]), verifying=verifying)

    def test_airtouch_zones_share_one_local_entry_only(self):
        ac = self.add(identity())
        zone = self.add(identity(ZONE, unique="zone_1", device="c"))
        self.add(identity("cover.study", unique="zone_1_open_percentage", device="c"))
        self.add(identity("climate.studio", unique="ac_1", device="d"), OTHER, "cool")
        entry, mode, readings = self.snapshot(zone, ac)
        self.assertEqual((entry, mode), (ENTRY, "reload"))
        self.assertEqual(readings, {AC: self.states[0], ZONE: self.states[1]})

    def test_airtouch_refresh_never_expands_to_a_reload(self):
        ac = self.add(identity())
        self.assertEqual(self.snapshot(ac, mode="refresh")[1], "refresh")

    def test_offline_ac_and_damper_are_companions_without_expanding_selection(self):
        zone = self.add(identity(ZONE, unique="zone_1", device="c"))
        self.add(identity())
        self.add(identity("cover.study", unique="zone_1_open_percentage", device="c"))
        self.assertEqual(self.snapshot(zone), (ENTRY, "reload", {ZONE: self.states[0]}))
        self.states[1]["state"] = "unknown"
        self.assertEqual(self.snapshot(zone)[1:], ("refresh", {ZONE: self.states[0]}))
        self.states[1]["state"] = "unavailable"
        self.states[2]["state"] = "closed"
        self.assertEqual(self.snapshot(zone)[1:], ("refresh", {ZONE: self.states[0]}))

    def test_verification_keeps_the_original_scope_when_one_zone_recovers(self):
        ac = self.add(identity())
        zone = self.add(identity(ZONE, unique="zone_1", device="c"))
        before = self.snapshot(ac, zone)
        self.states[1] = reading(ZONE, "off", -1, current_temperature=22)
        entry, _, after = self.snapshot(ac, zone, verifying=True)
        self.assertEqual(entry, before[0])
        self.assertEqual(set(after), set(before[2]))
        self.assertFalse(confirmed(after[AC], NOW - 10, NOW))
        self.assertTrue(confirmed(after[ZONE], NOW - 10, NOW))

    def test_single_offline_tplink_plug_can_reload_its_own_entry(self):
        plug = self.add(identity("switch.lamp", "tplink", "plug_1"))
        self.assertEqual(self.snapshot(plug), (ENTRY, "reload", {"switch.lamp": self.states[0]}))

    def test_cast_entries_on_the_same_platform_are_isolated(self):
        first = self.add(identity("media_player.study", "cast", "cast_1"))
        second = self.add(identity("media_player.living", "cast", "cast_2", "c"), OTHER)
        self.assertEqual(self.snapshot(second, first),
                         (OTHER, "reload", {"media_player.living": self.states[1]}))

    def test_integration_without_unload_support_only_refreshes_target(self):
        ac = self.add(identity())
        self.entries[0]["supports_unload"] = False
        self.assertEqual(self.snapshot(ac)[1:], ("refresh", {AC: self.states[0]}))

    def test_an_unselected_device_in_the_same_entry_limits_scope(self):
        ac = self.add(identity())
        self.add(identity(ZONE, unique="zone_1", device="c"))
        self.assertEqual(self.snapshot(ac)[1:], ("refresh", {AC: self.states[0]}))

    def test_a_healthy_zone_in_the_same_entry_limits_scope_even_when_off(self):
        ac = self.add(identity())
        zone = self.add(identity(ZONE, unique="zone_1", device="c"), state="off")
        self.states[1]["attributes"] = {"current_temperature": 22.5}
        self.assertEqual(self.snapshot(ac, zone)[1:], ("refresh", {AC: self.states[0]}))

    def test_protected_sibling_prevents_integration_reload(self):
        plug = self.add(identity("switch.lamp", "tplink", "plug_1"))
        self.add(identity("lock.front", "tplink", "lock_1", "c"))
        self.assertEqual(self.snapshot(plug)[1:], ("refresh", {"switch.lamp": self.states[0]}))

    def test_protected_domains_only_allow_a_single_refresh(self):
        for domain in ("lock", "camera", "alarm_control_panel", "siren", "valve"):
            with self.subTest(domain=domain):
                job = request(identity(domain + ".fixture", "tplink", "fixture"))
                self.assertFalse(valid_job(job, options(job), NOW))
                self.assertTrue(valid_job({**job, "mode": "refresh"}, options(job), NOW))

    def test_a_protected_sensor_class_also_limits_reload(self):
        plug = self.add(identity("switch.lamp", "tplink", "plug_1"))
        self.add(identity("binary_sensor.leak", "tplink", "leak", "b"))
        self.states[1]["attributes"] = {"device_class": "moisture"}
        self.assertEqual(self.snapshot(plug)[1:], ("refresh", {"switch.lamp": self.states[0]}))

    def test_shared_network_never_reloaded(self):
        for platform in ("mqtt", "zha", "unknown_integration"):
            with self.subTest(platform=platform):
                plug = identity("switch.plug", platform, "plug_1")
                job = request(plug)
                self.assertFalse(valid_job(job, options(job), NOW))
                self.assertTrue(valid_job({**job, "mode": "refresh"}, options(job), NOW))

    def test_identity_is_rechecked_against_the_local_registry(self):
        ac = self.add(identity())
        original = self.registry[0]
        for change in ({"device_id": "c" * 32}, {"platform": "tplink"}, {"unique_id": "ac_1"},
                       {"disabled_by": "user"}, {"entity_id": "climate.other"},
                       {"config_entry_id": None}, {"config_entry_id": OTHER}):
            with self.subTest(change=change), self.assertRaises(BridgeError):
                self.registry[0] = {**original, **change}
                self.snapshot(ac)

    def test_empty_entries_and_revoked_selection_stop_recovery(self):
        ac = self.add(identity())
        with self.assertRaises(BridgeError):
            self.home.snapshot(request(ac), set())
        self.entries.clear()
        with self.assertRaises(BridgeError):
            self.snapshot(ac)

    def test_ambiguous_local_identity_stops_recovery(self):
        ac = self.add(identity())
        for rows in (self.registry, self.entries, self.states):
            with self.subTest(rows=rows):
                rows.append(rows[0].copy())
                with self.assertRaises(BridgeError):
                    self.snapshot(ac)
                rows.pop()

    def test_disabled_or_transitional_configuration_is_blocked(self):
        ac = self.add(identity())
        original = self.entries[0]
        for change in ({"disabled_by": "user"}, {"domain": "mqtt"}, {"state": "setup_in_progress"},
                       {"state": "unload_in_progress"}, {"state": "failed_unload"},
                       {"state": "migration_error"}, {"state": "unknown"}):
            with self.subTest(change=change), self.assertRaises(BridgeError):
                self.entries[0] = {**original, **change}
                self.snapshot(ac)

    def test_setup_retry_only_permits_a_scoped_reload(self):
        ac = self.add(identity())
        self.entries[0]["state"] = "setup_retry"
        self.assertEqual(self.snapshot(ac)[:2], (ENTRY, "reload"))
        with self.assertRaises(BridgeError):
            self.snapshot(ac, mode="refresh")
        with self.assertRaises(BridgeError):
            self.snapshot(ac, verifying=True)


class ConfirmationTests(unittest.TestCase):
    def test_an_off_unit_with_new_measurements_can_confirm_without_a_power_change(self):
        self.assertTrue(confirmed(reading(AC, "off", -1, current_temperature=21.5), NOW - 10, NOW))
        self.assertTrue(confirmed(reading("switch.lamp", "off", -1), NOW - 10, NOW))

    def test_no_confirmation_from_missing_stale_or_invalid_evidence(self):
        for state in ({}, reading(AC, "cool", -1, temperature=22),
                      reading("switch.lamp", "on", -1, restored=True),
                      reading("switch.lamp", "on", -1, assumed_state=True),
                      reading("switch.lamp", "some text", -1),
                      reading(AC, "cool", -1, current_temperature=float("nan")),
                      reading(AC, "cool", -1, current_temperature=True),
                      reading(AC, "unknown", -1, current_temperature=22),
                      reading(AC, "unavailable", -1, current_temperature=22),
                      {**reading(AC, "off", -1, current_temperature=22), "last_updated": stamp(-11)},
                      reading(AC, "off", -11, current_temperature=22),
                      reading(AC, "off", 3600, current_temperature=22)):
            with self.subTest(state=state):
                self.assertFalse(confirmed(state, NOW - 10, NOW))


if __name__ == "__main__":
    unittest.main()
