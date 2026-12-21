"""Exercise the existing settings poll and one-shot repair worker end to end."""
import datetime as dt
import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "homekind_bridge"))
import bridge
from device_recovery import DeviceRecovery, RecoveryHome
from setup_server import SetupManager

NOW = 1797825600
RID = "71000000-0000-4000-8000-000000000009"


def iso(offset):
    return dt.datetime.fromtimestamp(NOW + offset, dt.timezone.utc).isoformat()


class WorkerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.m = m = SetupManager(temp.name, request=self.network)
        self.addCleanup(m.stopped.set)
        self.selected = ["climate.zone_" + str(i) for i in range(8)]
        bridge.atomic_json(m.settings, dict(managed_settings=True, management_id="a"*32,
                                          entity_ids=self.selected, read_only=False))
        credentials = {"bridge_id": "71000000-0000-4000-8000-000000000008", "token": "b"*64}
        bridge.atomic_json(m.credentials, credentials)
        m.connector = self.c = bridge.Connector(m.options(), m.directory, request=self.network)
        self.c.stream_connected = True
        self.c.ha = Mock(side_effect=self.ha)
        self.rows = [dict(entity_id=e, unique_id=e.split(".")[1], platform="airtouch5",
                          device_id=f"{i+1:032x}", config_entry_id="LOCAL") for i,e in enumerate(self.selected)]
        self.job = dict(request_id=RID, management_id="a"*32, protocol=1, expires_at=iso(120),
                        target_entity_id=self.selected[0], mode="reload",
                        devices=[dict(entity_id=r["entity_id"], ha_platform=r["platform"],
                                      ha_unique_id=r["unique_id"],ha_device_id=r["device_id"]) for r in self.rows])
        self.rows += [dict(entity_id="climate.main_unit",unique_id="ac_0",platform="airtouch5",config_entry_id="LOCAL"),
                      dict(entity_id="cover.damper",unique_id="zone_0_open_percentage",platform="airtouch5",config_entry_id="LOCAL")]
        self.entry = dict(entry_id="LOCAL",domain="airtouch5",state="loaded",supports_unload=True)
        self.home = RecoveryHome(self.c,connect=Mock())
        self.home.auth = Mock()
        self.home.socket = Mock(return_value=unittest.mock.MagicMock())
        self.home.query = lambda ws,i,k: self.rows if i==1 else [self.entry]
        self.now, self.writes, self.authorisations, self.reports = NOW, [], [], []
        self.authorized, self.change, self.good = True, lambda:None, 10
        self.worker = m.recovery = DeviceRecovery(m,lambda c:self.home, lambda:self.now)
        self.wait = patch.object(m.stopped,"wait",return_value=False)
        self.wait.start()
        self.addCleanup(self.wait.stop)

    def network(self,url,token,body,**kw):
        if url.endswith("/configuration"):
            self.reports.append(body.get("device_recovery"))
            return {"device_recovery":self.job}
        if url.endswith("/device-recovery-authorize"):
            self.authorisations.append(body)
            self.change()
            return dict(authorized=self.authorized,request_id=RID)
        raise AssertionError("Unexpected request")

    def ha(self,path,body=None,**kw):
        if path=="states":
            return [dict(entity_id=r["entity_id"],attributes={"current_temperature":22.5},
                         state="off" if self.writes and i<self.good else "unavailable",
                         last_updated=iso(0 if self.writes else -500)) for i,r in enumerate(self.rows)]
        self.assertTrue(json.loads(self.worker.path.read_text())["dispatched"])
        self.writes.append((path,body))

    def poll(self):
        self.m.configuration_once()
        self.assertTrue(self.m.recovery.busy.acquire(timeout=3))
        self.m.recovery.busy.release()

    def test_eight_zones_one_entry_and_returned_companions(self):
        self.poll()
        self.assertEqual(self.writes,[("services/homeassistant/reload_config_entry",{"entry_id":"LOCAL"})])
        self.assertEqual(len(self.authorisations),1)
        self.assertEqual(set(self.authorisations[0]),{"request_id","management_id","bridge_id","protocol"})
        self.assertEqual(self.worker.saved["status"],"recovered")
        self.m.recovery = DeviceRecovery(self.m,lambda c:self.home, lambda:self.now)
        self.poll()
        self.assertEqual(len(self.writes),1)
        self.assertEqual(self.reports[-1]["receipt"],{"request_id":RID,"status":"recovered"})
        self.assertNotIn("climate",self.worker.path.read_text())
        self.assertNotIn("LOCAL",self.worker.path.read_text())

    def test_target_only_poll_when_reload_is_unsupported(self):
        self.entry["supports_unload"] = False
        self.poll()
        self.assertEqual(self.writes,[("services/homeassistant/update_entity",{"entity_id":self.selected[0]})])
        self.assertEqual(self.worker.saved["status"],"recovered")

    def test_missing_updates_do_not_confirm(self):
        self.good=0
        self.poll()
        self.assertEqual(self.worker.saved["status"],"unavailable")
        self.assertEqual(len(self.writes),1)

    def test_not_all_zones_recovered(self):
        self.good=7
        self.poll()
        self.assertEqual(self.worker.saved["status"],"partial")
        self.assertEqual(len(self.writes),1)

    def test_declined(self):
        self.authorized=False
        self.poll()
        self.assertFalse(self.writes)

    def test_opt_out_during_authorisation(self):
        self.change=lambda: bridge.atomic_json(self.m.settings,dict(entity_ids=self.selected,read_only=True))
        self.poll()
        self.assertFalse(self.writes)

    def test_change_to_different_local_entry(self):
        def swap():
            self.entry["entry_id"]="OTHER"
            for r in self.rows:
                r["config_entry_id"]="OTHER"
        self.change=swap
        self.poll()
        self.assertFalse(self.writes)

    def test_late_grant_no_write(self):
        self.change=lambda:setattr(self,"now",NOW+121)
        self.poll()
        self.assertFalse(self.writes)

    def test_stream_loss_no_write(self):
        self.change=lambda:setattr(self.c,"stream_connected",False)
        self.poll()
        self.assertFalse(self.writes)

    def test_service_window_expires_before_dispatch(self):
        self.change=lambda:setattr(self.c,"service_windows_enabled",True)
        self.poll()
        self.assertFalse(self.writes)

    def test_uncertain_write_not_replayed(self):
        def timeout(path,*args,**kwargs):
            result=self.ha(path,*args,**kwargs)
            if path!="states":
                raise TimeoutError()
            return result
        self.c.ha.side_effect=timeout
        self.poll()
        self.poll()
        self.assertEqual(self.worker.saved["status"],"unavailable")
        self.assertEqual(len(self.writes),1)

    def test_closed_or_replaced_connection(self):
        self.change=lambda:bridge.atomic_json(self.m.credentials,{"bridge_id":"replacement"})
        self.poll()
        self.assertFalse(self.writes)

    def test_broken_extension_preserves_managed_settings_and_stream(self):
        self.job["payload"]={"action":"other"}
        self.poll()
        self.assertFalse(self.authorisations)
        self.assertTrue(self.c.stream_connected)
        self.assertEqual(self.m.options()["entity_ids"],self.selected)
