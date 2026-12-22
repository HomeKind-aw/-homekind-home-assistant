"""Synthetic local checks, no real credentials, Supervisor or remote connection."""
import datetime
import http.client
import json
import os
from pathlib import Path
import sys
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, Mock

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root if (root / "homekind_maintenance").exists() else Path("/opt/homekind")))
from homekind_maintenance.maintenance import CLOUD
from homekind_maintenance.support import local_home as local, support, listener, broker, launcher

def moment(seconds):
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=seconds)).isoformat()


def example():
    return {"enabled": True, "project_ref": CLOUD.split("://")[1].split(".")[0], "household_id": "01234567-1111-2222-3333-000000000000",
            "publishable_key": "sb_publishable_" + "x" * 32, "pairing_key": "e" * 64,
            "tunnel_token": "z" * 128, "allow_airtouch_reload": True, "airtouch_entry_id": "local_entry"}


class Agent(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        for name in ["OPTIONS", "RECEIPT"]:
            change = patch.object(support, name, self.path / name)
            change.start()
            self.addCleanup(change.stop)
        self.cfg = example()
        self.care = self.path / "homekind-maintenance"
        self.care.mkdir()
        self.link = "00000000-ffff-0000-0000-000000000000"
        self.code = self.link + "." + "a" * 64
        self.write_maintenance()
        self.save()
        support.options(enrol=True)
        self.ticket = "b" * 64
        self.home = Mock()
        self.home.versions.return_value = dict(core_version="2026.12.2", companion_version=None, connector_version=None)
        self.snap = local.Snapshot("local_entry", (("climate.room", "zone_1", "local"),), 0, True)
        self.home.snapshot.return_value = self.snap
        self.grant = dict(action="health", request_id="00000000-0000-0000-0000-000000000000",
                          expires_at=moment(25))
        self.audit = {"recorded": True, "may_return": True}
        self.dispatch = patch.object(support, "rpc", side_effect=self.rpc)
        self.mock_rpc = self.dispatch.start()
        self.addCleanup(self.dispatch.stop)

    def save(self):
        support.OPTIONS.write_text(json.dumps({"pairing_code": self.code, "support": self.cfg}))

    def write_maintenance(self, **extra):
        saved = {"pairing_hash": support.sha256(self.code.encode()).hexdigest(),
                 "credential": {"id": self.link}, **extra}
        (self.care / "maintenance.json").write_text(json.dumps(saved))

    def rpc(self, cfg, method, **args):
        self.assertEqual(cfg, self.cfg)
        if method == "redeem":
            self.assertEqual(args, {"p_ticket": self.ticket})
            return self.grant
        self.assertEqual(method, "result")
        self.assertEqual(args["p_request_id"], self.grant["request_id"])
        return self.audit

    def call(self, action="health"):
        self.grant["action"] = action
        return support.handle(self.home, self.cfg, self.ticket)

    def test_health_minimal(self):
        result = self.call()
        self.assertEqual(set(result), set("request_id action outcome core_version connector_version "
                                          "companion_version zones_available zones_total".split()))
        self.assertEqual((result["outcome"], result["zones_total"], result["zones_available"]), ("ok", 1, 0))
        self.home.reload.assert_not_called()
        self.assertNotIn("local", json.dumps(result))
        self.assertEqual(self.mock_rpc.call_count, 2)

    def test_revoke(self):
        self.mock_rpc.side_effect = PermissionError()
        with self.assertRaises(PermissionError):
            self.call("airtouch_reload")
        self.home.reload.assert_not_called()

    def test_invalid_and_expired(self):
        for offset in (-1, 100):
            self.grant["expires_at"] = moment(offset)
            with self.assertRaises(ValueError):
                self.call("airtouch_reload")
        self.grant["expires_at"] = moment(20)
        with self.assertRaises(ValueError):
            self.call("arbitrary")
        self.home.reload.assert_not_called()

    def test_local_opt_out_at_start(self):
        for name, value in [("enabled", False), ("project_ref", "not-a-project"),
                            ("airtouch_entry_id", ""), ("publishable_key", "private"),
                            ("pairing_key", "a" * 63)]:
            self.cfg = {**example(), name: value}
            self.save()
            with self.assertRaises(ValueError):
                support.options()

    def test_local_opt_out_during_preflight(self):
        self.mock_rpc.side_effect = lambda *a, **kw: (support.OPTIONS.write_text("{}"), self.grant)[1]
        with self.assertRaises((ValueError, KeyError)):
            self.call("airtouch_reload")
        self.home.reload.assert_not_called()

    def test_local_read_only(self):
        self.cfg["allow_airtouch_reload"] = False
        self.save()
        self.assertEqual(self.call("airtouch_reload")["outcome"], "unavailable")
        self.home.reload.assert_not_called()

    def test_wrong_entry_or_absent(self):
        for snapshot in [None, local.Snapshot("other", self.snap.zones, 0, True),
                         local.Snapshot("local_entry", self.snap.zones, 1, False)]:
            self.home.snapshot.return_value = snapshot
            self.assertEqual(self.call("airtouch_reload")["outcome"], "unavailable")
        self.home.reload.assert_not_called()

    def test_no_disclosure_without_audit(self):
        self.audit["recorded"] = False
        with self.assertRaises(ValueError):
            self.call()

    def test_revoked_after_redeem(self):
        for receipt in ({"recorded": True}, {"recorded": True, "may_return": False}):
            self.audit = receipt
            with self.assertRaises(ValueError):
                self.call()

    def test_reload_persists_cooldown(self):
        after = local.Snapshot("local_entry", self.snap.zones, 1, False)
        self.home.snapshot.side_effect = [self.snap, after, self.snap]
        self.assertEqual(self.call("airtouch_reload")["outcome"], "ok")
        self.assertTrue(support.RECEIPT.exists())
        self.assertEqual(self.call("airtouch_reload")["outcome"], "unavailable")
        self.assertEqual(self.home.reload.call_count, 1)

    def test_ambiguous_reload_never_repeats(self):
        self.home.reload.side_effect = TimeoutError()
        self.assertEqual(self.call("airtouch_reload")["outcome"], "unknown")
        self.assertEqual(self.call("airtouch_reload")["outcome"], "unavailable")
        self.assertEqual(self.home.reload.call_count, 1)

    def test_replaced_zone_not_counted(self):
        self.home.snapshot.side_effect = [self.snap, local.Snapshot("local_entry", (("other",),), 1, False)]
        self.assertEqual(self.call("airtouch_reload")["outcome"], "unknown")

    def test_tunnel_environment(self):
        with patch.dict(os.environ, {"SUPERVISOR_TOKEN": "local-only"}), patch.object(broker.subprocess, "Popen") as popen:
            broker.tunnel(self.cfg["tunnel_token"])
        self.assertNotIn("local-only", str(popen.call_args))
        self.assertNotIn(self.cfg["tunnel_token"], str(popen.call_args.args))
        self.assertNotIn("SUPERVISOR_TOKEN", popen.call_args.kwargs["env"])
        self.assertEqual(popen.call_args.kwargs["user"], 65534)

    def test_existing_upgrade_and_disabled_start_no_children(self):
        for settings in ({"pairing_code": self.code, "allow_updates": True}, {"support": {"enabled": False}}):
            with patch.object(launcher.Path, "read_text", return_value=json.dumps(settings)), \
                    patch.object(launcher.subprocess, "Popen") as spawn:
                self.assertIsNone(launcher.start_broker())
                spawn.assert_not_called()

    def test_listener_has_only_ticket_socket_and_no_credentials(self):
        with patch.dict(os.environ, {"SUPERVISOR_TOKEN": "local-only", "HASSIO_TOKEN": "local-only"}), \
                patch.object(broker.subprocess, "Popen") as spawn:
            broker.listener(17)
        args = spawn.call_args.kwargs
        self.assertEqual(args["user"], 65533)
        self.assertEqual(args["group"], 65533)
        self.assertEqual(args["extra_groups"], [])
        self.assertTrue(args["close_fds"])
        self.assertEqual(args["pass_fds"], (17,))
        self.assertEqual(args["env"], {"HOME": "/nonexistent"})
        self.assertNotIn("local-only", str(spawn.call_args))
        with patch.object(listener.os, "geteuid", return_value=0), self.assertRaises(PermissionError):
            listener.main(-1)

    def test_no_manager_actions_via_ipc(self):
        for packet in (b"{}", b"restart", b"b"*65, b"b"*63, b"b"*64 + b"\n", b"b"*64+b"{}"):
            self.assertEqual(broker.dispatch(self.home, self.cfg, packet), b"null")
        self.mock_rpc.assert_not_called()
        self.home.reload.assert_not_called()

    def test_repair_requires_distinct_support_key(self):
        self.code = self.link + "." + "b" * 64
        self.save()
        with self.assertRaises(ValueError):
            support.options(enrol=True)
        self.write_maintenance()
        with self.assertRaises(ValueError):
            support.options(enrol=True)
        self.cfg["pairing_key"] = "f" * 64
        self.save()
        self.assertEqual(support.options(enrol=True), self.cfg)
        marker=(self.care / "remote-support-binding.json").read_text()
        for secret in (self.code, self.cfg["pairing_key"], self.cfg["tunnel_token"]):
            self.assertNotIn(secret, marker)

    def test_project_pinned(self):
        self.cfg["project_ref"] = "z" * 20
        self.save()
        with self.assertRaises(ValueError):
            support.options(enrol=True)

    def test_no_reload_during_maintenance(self):
        for phase in ("unknown", "updating"):
            self.write_maintenance(active="job", records={"job": {"phase": phase}})
            self.assertEqual(self.call("airtouch_reload")["outcome"], "unavailable")
        self.write_maintenance()
        for phase in ("unknown", "backup"):
            (self.care / "system-update.json").write_text(json.dumps({"phase":phase}))
            self.assertEqual(self.call("airtouch_reload")["outcome"], "unavailable")
        self.home.reload.assert_not_called()

    def test_support_failure_does_not_stop_maintenance(self):
        with patch.object(launcher, "start_broker", side_effect=PermissionError()), \
                patch.object(launcher.maintenance, "main") as normal, \
                patch.object(launcher.signal, "signal"):
            launcher.main()
        normal.assert_called_once_with()

    def test_http_loopback(self):
        local_sock, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(local_sock.close)
        self.addCleanup(peer.close)
        local_sock.settimeout(3)
        peer.settimeout(3)
        def process():
            local_sock.send(broker.dispatch(self.home, self.cfg, local_sock.recv(65)))
        helper = threading.Thread(target=process, daemon=True)
        helper.start()
        with listener.Server(("127.0.0.1", 0), listener.Handler) as server:
            server.channel = peer
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                for method, path, data, expected in [
                    ("GET", "/", "", 501), ("POST", "/api", "{}", 404),
                    ("POST", "/v1/support", '{"ticket":"short"}', 400),
                    ("POST", "/v1/support", '{"ticket":"","ticket":"%s"}' % self.ticket, 400),
                    ("POST", "/v1/support", json.dumps({"ticket": self.ticket, "url": "/"}), 400),
                    ("POST", "/v1/support", json.dumps({"ticket": self.ticket}), 200)]:
                    c = http.client.HTTPConnection(*server.server_address, timeout=2)
                    c.request(method, path, data, {"Content-type": "application/json"})
                    r = c.getresponse()
                    self.assertEqual(r.status, expected)
                    body = r.read().decode()
                    json.loads(body)
                    self.assertNotIn(self.ticket, body)
                    self.assertNotIn("local_entry", body)
                    c.close()
                self.assertEqual(self.mock_rpc.call_count, 2)
            finally:
                server.shutdown()
                helper.join(timeout=4)
                worker.join()


class AirTouch(unittest.TestCase):
    def setUp(self):
        self.entry = dict(domain="airtouch5", state="loaded", supports_unload=True, entry_id="target")
        self.rows = [dict(platform="airtouch5", entity_id=entity, unique_id=uid, device_id="test",
                          config_entry_id="target") for entity, uid in
                     [("climate.study", "zone_1"), ("climate.main", "ac_0"), ("cover.study", "cover_1")]]
        self.states = {row["entity_id"]: dict(entity_id=row["entity_id"], state="unavailable", attributes={},
                                              last_changed=moment(-180), last_updated=moment(-180)) for row in self.rows}

    def snapshot(self, since=0):
        return local.evaluate(self.entry, self.rows, self.states, since)

    def test_all_unavailable(self):
        self.assertTrue(self.snapshot().safe)
        self.assertEqual(len(self.snapshot().zones), 1)

    def test_live_sibling_and_recent_sibling(self):
        self.states["cover.study"]["state"] = "closed"
        self.assertFalse(self.snapshot().safe)
        self.states["cover.study"].update(state="unavailable", last_changed=moment(-5))
        self.assertFalse(self.snapshot().safe)

    def test_measurement_freshness(self):
        s = self.states["climate.study"]
        s.update(state="off", attributes={"temperature": 22})
        self.assertEqual(self.snapshot().available, 0)
        s["attributes"]["current_temperature"] = 21.5
        self.assertEqual(self.snapshot(time.time() - 5).available, 0)
        s["last_updated"] = moment(0)
        self.assertEqual(self.snapshot(time.time() - 5).available, 1)
        s["attributes"]["assumed_state"] = True
        self.assertEqual(self.snapshot().available, 0)

    def test_mixed_entry(self):
        self.rows[0]["config_entry_id"] = "elsewhere"
        with self.assertRaises(ValueError):
            self.snapshot()

    def test_excluded_domain(self):
        home = local.LocalHome("fake")
        home.registry = Mock(return_value=([self.entry], [dict(self.rows[0], entity_id="camera.unrelated")]))
        home.request = Mock()
        with self.assertRaises(ValueError):
            home.snapshot("target", time.monotonic() + 1)
        home.request.assert_not_called()

    def test_versions_own_repo(self):
        home = local.LocalHome("fake")
        home.request = Mock(side_effect=[{"data": {"homeassistant": "2026.12.2"}},
            {"data": {"slug": "aaaaaaaa_homekind_maintenance", "version": "0.3.0"}},
            {"data": {"addons": [{"slug": "aaaaaaaa_homekind_bridge", "version": "0.26.7"},
                                 {"slug": "bbbbbbbb_homekind_maintenance", "version": "0.2.10"}]}}])
        versions = home.versions(time.monotonic() + 3)
        self.assertEqual(versions, {"core_version": "2026.12.2", "connector_version": "0.26.7",
                                    "companion_version": "0.3.0"})
