"""Fictional Supervisor, window service and staged connector installer only."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from homekind_maintenance.maintenance import CLOUD, Companion, MaintenanceError
from test_home_maintenance import Fake, ID


class ScheduledSupervisor(Fake):
    def __init__(self):
        super().__init__()
        self.command['window_revision'] = 3
        self.desired = {'policy': {'schema': 1, 'revision': 3, 'zone': 'Australia/Melbourne',
            'enabled': True, 'days': list(range(7)), 'start': '02:00', 'end': '05:00'},
            'paused': False, 'defer_until': None}
        self.authority = True
        self.idle = True
        self.on_commit = None

    def __call__(self, url, token, payload=None, timeout=25):
        if url == 'http://supervisor/core/api/':
            return {'message':'API running.'}
        if url == 'http://supervisor/core/api/template':
            return self.idle
        if url in ('http://supervisor/core/info', 'http://supervisor/os/info', 'http://supervisor/supervisor/info'):
            return {'result':'ok','data':{'version':'2026.12.1', 'healthy':True,'supported':True,'channel':'stable'}}
        if url == CLOUD+'/maintenance-windows':
            return {'protocol':1,'desired':deepcopy(self.desired),'authority_current':self.authority,
                    'executor_ready':self.authority and payload['report']['executor_ready'],'approved':{}}
        if url == CLOUD+'/maintenance' and payload['operation'] in ('authorize','commit'):
            self.calls.append((url, payload))
            if payload['payload'] != {'id':ID, 'window_revision':3}:
                raise AssertionError('missing proof')
            if payload['operation']=='commit' and self.on_commit:
                self.on_commit()
            return dict(self.command, authorised=self.authorised)
        if self.fail_update and url.endswith('/update'):
            self.calls.append((url,payload))
            raise MaintenanceError('Simulated lost response')
        return super().__call__(url,token,payload,timeout)


class ScheduledConnector(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.local = Path(temp.name)
        self.fake = ScheduledSupervisor()
        self.now = datetime(2026,12,20,15,10,tzinfo=timezone.utc).timestamp()
        self.options = self.local / 'options.json'
        self.options.write_text(json.dumps(dict(allow_updates=True,allow_system_updates=True,
             pairing_code='74000000-0000-4000-8000-000000000001.'+'a'*64)))
        self.restart()

    def restart(self):
        self.c = Companion(self.local/'data',self.fake,lambda:self.now,self.options)

    def count(self,suffix):
        return sum(url.endswith(suffix) and payload is not None for url,payload in self.fake.calls)

    def test_manual_home_boundary_cannot_be_crossed_by_managed_update(self):
        self.fake.info.update(version='0.26.6', version_latest='0.27.1')
        self.fake.command.update(before_version='0.26.6', target_version='0.27.1')
        self.assertFalse(self.c.report(self.fake.info, True)['ready'])
        with self.assertRaises(MaintenanceError):
            self.c.step()
        self.assertEqual(self.count('/backups/new/partial'), 0)
        self.assertEqual(self.count('/update'), 0)
        self.fake.info['version'] = self.fake.command['before_version'] = '0.27.0'
        self.assertTrue(self.c.report(self.fake.info, True)['ready'])
        self.c.step()
        self.assertEqual(self.count('/backups/new/partial'), 1)

    def core_with_missing_home(self):
        reports = []
        self.c.discover()  # Cache a known target before the app disappears.
        def call(url, token, payload=None, timeout=25):
            if url.endswith('_homekind_bridge/info'):
                raise MaintenanceError('Home unavailable')
            if url.endswith('/core/info'):
                return {'result': 'ok', 'data': {'version': '2026.12.2', 'version_latest': '2026.12.3'}}
            if url == CLOUD + '/maintenance':
                self.fail('No connector command exchange without Home')
            result = self.fake(url, token, payload, timeout)
            if url == CLOUD + '/maintenance-windows':
                reports.append(deepcopy(payload['report']))
                result['approved'] = {'core': '2026.12.3'}
            return result
        self.c.call = call
        self.c.step()
        self.assertIsNone(self.c.target)
        self.assertTrue(reports)
        for report in reports:
            self.assertNotIn('connector', [item['id'] for item in report['inventory']])
        return reports[-1]

    def test_missing_home_still_allows_approved_core_preparation(self):
        report = self.core_with_missing_home()
        self.assertEqual(report['execution']['component'], 'core')
        self.assertEqual(report['execution']['phase'], 'preparing')
        self.assertEqual(self.count('/update'), 0)

    def test_missing_home_keeps_uncertain_operation_fenced(self):
        self.c.data['active'] = ID
        self.c.data['records'][ID] = {'id': ID, 'phase': 'unknown'}
        report = self.core_with_missing_home()
        self.assertEqual(report['readiness'], 'connector_busy')
        self.assertFalse(report['executor_ready'])
        self.assertNotIn('execution', report)
        self.assertEqual(self.c.result()['state'], 'unknown')

    def test_native_home_and_care_do_not_disable_core_or_os(self):
        self.fake.info.update(version='0.27.0', version_latest='0.27.1', auto_update=True)
        self.fake.command = None
        self.c.step()
        self.assertFalse(self.c.report(self.fake.info, True)['ready'])
        def capabilities():
            return {i['id']: i['can_install'] for i in self.c.window_runtime.inventory(True)}
        self.assertFalse(capabilities()['connector'])
        self.assertTrue(capabilities()['core'])
        self.assertTrue(capabilities()['os'])
        self.fake.info['auto_update'] = False
        self.assertTrue(capabilities()['connector'])
        self.fake.info['version_pending'] = '0.27.1'
        self.assertFalse(capabilities()['connector'])
        self.assertFalse(self.c.report(self.fake.info, True)['ready'])
        self.fake.info.update(version_pending=None, version_latest='0.27.1-rc1')
        self.assertFalse(capabilities()['connector'])

    def test_window_with_backup_exact_installed_version_and_observation(self):
        self.c.step()
        self.assertEqual(self.count('/backups/new/partial'),1)
        self.assertEqual(self.count('/update'),0)
        self.restart()
        self.c.step()
        self.c.step()
        self.assertEqual(self.count('/update'),1)
        self.fake.info['version']='0.16.1'
        for _ in range(4):
            self.now+=31
            self.c.step()
        self.assertEqual(self.c.result()['state'],'verifying')
        self.fake.info['version']='0.17.0'
        self.c.step()
        self.now+=95
        self.c.step()
        self.assertEqual(self.c.result()['state'],'verifying')
        self.now+=61
        self.c.step()
        self.assertEqual(self.c.result()['state'],'healthy')
        self.c.step()
        self.assertIsNone(self.c.window_runtime.journal.read()['inflight'])
        self.assertEqual(self.count('/update'),1)

    def test_no_update_or_backup_outside_window(self):
        self.now+=4*3600
        with self.assertRaises(MaintenanceError): self.c.step()
        self.assertEqual(self.count('/backups/new/partial'),0)

    def test_paused_window_stops_before_backup(self):
        self.fake.desired['paused']=True
        with self.assertRaises(MaintenanceError): self.c.step()
        self.assertEqual(self.count('/backups/new/partial'),0)

    def test_revoked_authority_after_backup(self):
        self.c.step()
        self.fake.authority=False
        self.c.step()
        self.c.step()
        self.assertEqual(self.c.result()['state'],'failed')
        self.assertEqual(self.count('/update'),0)

    def test_opt_out_while_committing(self):
        self.c.step()
        self.c.step()
        self.fake.on_commit=lambda:self.options.write_text(json.dumps(dict(
             json.loads(self.options.read_text()),allow_system_updates=False)))
        self.c.step()
        self.assertEqual(self.count('/update'),0)

    def test_window_change_at_commit(self):
        self.c.step()
        self.c.step()
        self.fake.on_commit=lambda:self.fake.desired['policy'].update(revision=4)
        self.c.step()
        self.assertEqual(self.count('/update'),0)

    def test_running_script_at_commit(self):
        self.c.step()
        self.c.step()
        self.fake.on_commit=lambda:setattr(self.fake,'idle',False)
        self.c.step()
        self.assertEqual(self.count('/update'),0)

    def test_uncertain_update_not_replayed_after_restart(self):
        self.c.step()
        self.c.step()
        self.fake.fail_update=True
        self.c.step()
        self.restart()
        self.c.step()
        self.c.step()
        self.assertEqual(self.count('/update'),1)
        self.assertEqual(self.c.result()['state'],'unknown')
        self.assertEqual(self.c.window_runtime.journal.read()['inflight']['phase'],'unknown')

    def test_missing_authority_and_downgrade_rejected(self):
        self.fake.authority=False
        with self.assertRaises(MaintenanceError): self.c.step()
        self.fake.authority=True
        self.fake.info['version_latest']=self.fake.command['target_version']='0.16.0'
        with self.assertRaises(MaintenanceError): self.c.step()
        self.assertEqual(self.count('/backups/new/partial'),0)
