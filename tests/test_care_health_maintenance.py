"""Exercise read-only diagnostics using fake Supervisor and Core data."""
from datetime import datetime, timezone
import http.client
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from homekind_maintenance.care_health import backup_checks, inspect, automatic_check
from homekind_maintenance.maintenance import Companion, MaintenanceError
from homekind_maintenance.recovery_ui import RecoveryServer, checks_page
from homekind_maintenance.support.local_home import Snapshot


NOW = 1800000000
PRIVATE = 'do-not-display-private-data'
HOME = '/addons/1234abcd_homekind_bridge/info'


def stamp(age):
    return datetime.fromtimestamp(NOW - age, timezone.utc).isoformat()


def archive(age=3600, slug='abcd1234', location='Storage'):
    return dict(type='full', slug=slug, name=PRIVATE, date=stamp(age),
                homeassistant='2026.12.2', homeassistant_exclude_database=False,
                locations=[None, location], protected=True,
                location_attributes={'.local': dict(protected=True, size_bytes=44),
                                     location: dict(protected=True, size_bytes=44)})


def server_data():
    row = archive()
    return {
        '/backups': {'backups': [dict(row)]},
        '/backups/abcd1234/info': row,
        '/mounts': {'mounts': [dict(name='Storage', server=PRIVATE, type='cifs', usage='backup', state='active')]},
        '/resolution/info': dict(issues=[], unhealthy=[], unsupported=[], suggestions=[]),
        '/core/info': dict(version='2026.12.2', version_latest='2026.12.3'),
        '/os/info': dict(version='18.4', version_latest='18.4'),
        '/core/stats': dict(cpu_percent=9.7, memory_percent=42.1),
        '/host/info': dict(disk_free=9.5, disk_total=32.0),
        '/addons/self/info': dict(slug='1234abcd_homekind_maintenance', repository='1234abcd', state='started',
                                  options={'private': PRIVATE}, version='0.3.0', version_latest='0.3.0', watchdog=True),
        HOME: dict(slug='1234abcd_homekind_bridge', repository='1234abcd', state='started', auto_update=True,
                   version='0.26.6', version_latest='0.26.7', options={'user': PRIVATE}, watchdog=False),
        '/core/api/config': dict(recovery_mode=False, safe_mode=False, state='RUNNING', location_name=PRIVATE),
    }


class Backups(unittest.TestCase):
    def setUp(self):
        self.data = server_data()

    def review(self):
        return backup_checks(lambda path: self.data.get(path, {}), NOW)

    def test_recent_protected_copy_does_not_claim_restore(self):
        latest, second = self.review()
        self.assertFalse(latest.attention)
        self.assertFalse(second.attention)
        self.assertIn('Confirm that you can restore', second.detail)

    def test_newer_local_or_partial_copy_does_not_hide_protected_network_copy(self):
        recent = archive(300, 'face0123')
        recent['locations'] = [None]
        recent['location_attributes']['.local']['protected'] = False
        self.data['/backups']['backups'].extend([recent, dict(archive(0), type='partial')])
        latest, second = self.review()
        self.assertTrue(latest.attention)
        self.assertIn('less than an hour', latest.detail)
        self.assertIn('1 hour ago', second.detail)

    def test_password_flag_is_per_destination_and_backup_must_match(self):
        for change in [dict(homeassistant=None), dict(homeassistant_exclude_database=True),
                       dict(homeassistant_exclude_database=None), dict(slug='abcd1235'), dict(date=stamp(130)),
                       dict(type='partial'), dict(locations=[None]), dict(location_attributes=None),
                       dict(location_attributes={'Storage': dict(protected=True, size_bytes=0)}),
                       dict(location_attributes={'Storage': dict(protected=False, size_bytes=200)}),
                       dict(location_attributes={'Storage': dict(protected=1, size_bytes=200)})]:
            with self.subTest(change=change):
                self.data['/backups/abcd1234/info'] = {**archive(), **change}
                self.assertTrue(self.review()[1].attention)

    def test_local_disk_failed_share_and_media_are_not_independent_evidence(self):
        for values in [dict(type='disk'), dict(usage='media'), dict(state='failed'), dict(read_only=True),
                       dict(name='other'), dict(state=None), dict(type='invalid')]:
            with self.subTest(values=values):
                self.data = server_data()
                self.data['/mounts']['mounts'][0].update(values)
                self.assertTrue(self.review()[1].attention)

    def test_stale_link_copy_does_not_need_a_network_mount(self):
        old = archive(12 * 86400, location='.cloud_backup')
        self.data['/backups']['backups'] = [old]
        self.data['/backups/abcd1234/info'] = old
        self.data.pop('/mounts')
        latest, second = self.review()
        self.assertTrue(latest.attention and second.attention)
        self.assertIn('12 days ago', second.detail)

    def test_malformed_dates_and_unsafe_slug_cannot_select_a_supervisor_path(self):
        for values in [dict(date='2026-12-22T12:00:00'), dict(date=stamp(-3)), dict(slug='../host'),
                       dict(date='not time'), dict(type='partial')]:
            self.data['/backups']['backups'] = [{**archive(), **values}]
            checks = backup_checks(lambda path: self.data[path], NOW)
            self.assertEqual(len(checks), 1)
            self.assertTrue(checks[0].attention)

    def test_failed_upload_and_missing_or_renamed_sensors(self):
        event = {'attributes': {'event_type': 'failed', 'failed_reason': 'upload_failed'}}
        result = automatic_check(lambda name: event, NOW)
        self.assertTrue(result.attention)
        self.assertIn('upload failed', result.detail)
        self.assertTrue(automatic_check(lambda name: {}, NOW).attention)


class LocalChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.options = root / 'options.json'
        self.options.write_text('{}')
        self.data = server_data()
        for entity, age in [('sensor.backup_last_successful_automatic_backup', 7200),
                            ('sensor.backup_next_scheduled_automatic_backup', -79200),
                            ('event.backup_automatic_backup', 7200)]:
            self.data['/core/api/states/' + entity] = {'state': stamp(age), 'entity_id': entity}
        self.calls = []

        def call(url, token, payload=None, timeout=25):
            self.assertTrue(url.startswith('http://supervisor/'))
            self.assertIsNone(payload)
            self.assertTrue(0 < timeout <= 1.5)
            path = url.removeprefix('http://supervisor')
            self.calls.append(path)
            value = self.data[path]
            return value if path.startswith('/core/api/') else dict(result='ok', data=value)

        self.c = Companion(root / 'care', call=call, clock=lambda: NOW, options_path=self.options)
        self.c.token = PRIVATE

    def test_report_is_read_only_and_minimal(self):
        body = checks_page(self.c)
        for expected in ('9.5 GiB free', '42.1%', 'Auto update is on', 'Check Watchdog', 'Installed 18.4',
                         'Installed 0.26.6', 'Offered 0.26.7', 'Last successful run 2 hours ago', 'normal start'):
            self.assertIn(expected, body)
        self.assertNotIn(PRIVATE, body)
        self.assertNotIn('http://supervisor', body)
        self.assertNotIn('Storage/', body)
        self.assertEqual(self.c.data, {'records': {}})
        self.assertEqual(list(self.c.directory.iterdir()), [])

    def test_each_app_reports_its_own_update_choice_and_manual_boundary(self):
        care = self.data['/addons/self/info']
        care['auto_update'] = False
        self.data[HOME]['version_latest'] = '0.27.0'
        body = checks_page(self.c)
        self.assertIn('one-off manual update', body)
        self.assertIn('Auto update is off for Care', body)
        self.data[HOME].update(version='0.27.0', version_latest='0.27.1')
        care['auto_update'] = True
        body = checks_page(self.c)
        self.assertNotIn('one-off manual update', body)
        self.assertIn('Care leaves Home updates', body)
        self.assertIn('Auto update is on for Care', body)
        self.assertNotIn(PRIVATE, body)

    def test_rollback_and_recovery_are_reported_without_exposing_details(self):
        self.data['/resolution/info'].update(issues=[dict(type='update_rollback', reference=PRIVATE)],
                                             suggestions=[dict(type=PRIVATE)])
        self.data['/core/api/config'].update(recovery_mode=True)
        self.data['/host/info'].update(disk_free=.7)
        self.data['/core/stats'].update(cpu_percent=float('nan'))
        self.data[HOME].update(version='<script>alert(1)</script>', auto_update=False)
        body = checks_page(self.c)
        self.assertIn('rolled back', body)
        self.assertIn('Recovery mode is active', body)
        self.assertIn('Check Storage before', body)
        self.assertIn('Resource sample unavailable', body)
        self.assertIn('Auto update is off', body)
        self.assertNotIn('alert(1)', body)
        self.assertNotIn(PRIVATE, body)

    def test_unavailable_and_unknown_are_not_recorded_as_success(self):
        self.c.call = lambda *args, **kwargs: (_ for _ in ()).throw(MaintenanceError(PRIVATE))
        checks = inspect(self.c)
        self.assertTrue(all(check.attention for check in checks))
        self.assertNotIn(PRIVATE, str(checks))

    def test_foreign_repo_or_malformed_slug_cannot_select_an_app(self):
        self.data[HOME]['repository'] = 'other'
        self.assertNotIn('0.26.6', checks_page(self.c))
        self.calls.clear()
        self.data['/addons/self/info']['slug'] = '../../anything'
        checks_page(self.c)
        self.assertNotIn(HOME, self.calls)

    @patch('homekind_maintenance.care_health.LocalHome')
    @patch('http.client.HTTPConnection', side_effect=OSError)
    def test_only_opted_in_known_airtouch_entry_shows_counts(self, _http, local):
        for choice in [{'enabled': False, 'airtouch_entry_id': 'known'}, {'enabled': True},
                       {'enabled': True, 'airtouch_entry_id': '../nonsense'}]:
            self.options.write_text(json.dumps({'support': choice}))
            checks_page(self.c)
        local.assert_not_called()
        self.options.write_text(json.dumps({'support': {'enabled': True, 'airtouch_entry_id': 'known'}}))
        local.return_value.snapshot.return_value = Snapshot('known', (PRIVATE,) * 8, 0, True)
        body = checks_page(self.c)
        self.assertIn('0 of 8 zones', body)
        self.assertNotIn(PRIVATE, body)
        local.return_value.reload.assert_not_called()

    def test_local_ingress_only_and_empty_watchdog(self):
        server = RecoveryServer(('127.0.0.1', 0), self.c.directory, companion=self.c)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def check(path, status):
            client = http.client.HTTPConnection(*server.server_address, timeout=3)
            try:
                client.request('GET', path, headers={'X-Forwarded-For': server.ingress_ip})
                response = client.getresponse()
                self.assertEqual(response.status, status)
                self.assertEqual(response.getheader('Cache-Control'), 'no-store')
                return response.read()
            finally:
                client.close()

        check('/checks', 403)
        for ok in (False, True):
            self.c.watchdog_ok = lambda: ok
            self.assertEqual(check('/watchdog', 200 if ok else 503), b'')
        self.assertFalse(self.calls)
        server.ingress_ip = '127.0.0.1'
        check('/checks?backup=1234', 403)
        with server.checks_lock:
            check('/checks', 409)
        self.assertFalse(self.calls)
        self.assertIn(b'Independent copy', check('/checks', 200))


if __name__ == '__main__':
    unittest.main()
