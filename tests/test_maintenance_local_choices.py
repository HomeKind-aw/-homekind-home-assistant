"""Submit the real Care forms through loopback Ingress to a simulated Supervisor."""
from copy import deepcopy
from datetime import datetime, timezone
import http.client
import json
from pathlib import Path
import re
import tempfile
import threading
import unittest
from urllib.parse import urlencode

from homekind_maintenance.maintenance import Companion, MaintenanceError
from homekind_maintenance.recovery_ui import RecoveryServer
from homekind_maintenance.window_runtime import WindowRuntime


REPO = 'ab1234cd'
HOME = REPO + '_homekind_bridge'
CARE = REPO + '_homekind_maintenance'
VOICE = REPO + '_belmelo_voice_setup'
IDENT = '74000000-0000-4000-8000-000000000099'
PRIVATE = 'fixture-private-data'
POLICY = dict(schema=1, revision=1, enabled=True, zone='UTC', days=list(range(7)),
              start='02:00', end='05:00')


class LocalChoices(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.now = datetime(2026, 12, 22, 9, tzinfo=timezone.utc).timestamp()
        self.options = root / 'options.json'
        self.options.write_text(json.dumps(dict(allow_updates=True, allow_system_updates=True,
                                                support=dict(enabled=False, pairing_key=PRIVATE))))
        self.apps = {
            slug: dict(slug=slug, repository=REPO, version=version, state='started',
                       auto_update=True, watchdog=False, options={'fixture': PRIVATE})
            for slug, version in [(HOME, '0.27.0'), (CARE, '0.3.1'), (VOICE, '0.5.1')]}
        self.calls, self.writes = [], []
        self.ignore, self.lose_reply = set(), set()
        self.before_read = None
        self.c = Companion(root / 'care', self.supervisor, lambda: self.now, self.options)
        self.c.data['credential'] = {'id': IDENT, 'token': 'a' * 64}
        self.c.last_report_id, self.c.last_report_at = IDENT, self.now
        self.c.window_runtime = WindowRuntime(self.c)
        self.c.window_runtime.local()
        self.c.window_runtime.journal.configure(POLICY, 0)
        self.server = RecoveryServer(('127.0.0.1', 0), self.c.directory, '127.0.0.1', self.c)
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def supervisor(self, url, token, payload=None, timeout=25):
        self.calls.append((url, payload))
        match = re.fullmatch(r'http://supervisor/addons/([a-z0-9_]+)/(info|options)', url)
        self.assertIsNotNone(match)
        app = CARE if match[1] == 'self' else match[1]
        if match[2] == 'info':
            self.assertIsNone(payload)
            if self.before_read:
                self.before_read(app)
            result = deepcopy(self.apps[app])
        else:
            self.writes.append((app, payload))
            if app not in self.ignore:
                self.apps[app].update(payload)
            if app in self.lose_reply:
                raise MaintenanceError(PRIVATE)
            result = {}
        return {'result': 'ok', 'data': result}

    def request(self, path='/', fields=None):
        client = http.client.HTTPConnection(*self.server.server_address, timeout=3)
        try:
            if fields is None:
                client.request('GET', path)
            else:
                client.request('POST', path, urlencode(fields, doseq=True),
                               {'Content-Type': 'application/x-www-form-urlencoded',
                                'X-Forwarded-For': self.server.ingress_ip})
            response = client.getresponse()
            body = response.read().decode()
            self.assertEqual(response.getheader('Cache-Control'), 'no-store')
            self.assertNotIn(PRIVATE, body)
            return response.status, body
        finally:
            client.close()

    def form(self, action='watchdogs'):
        status, body = self.request()
        self.assertEqual(status, 200)
        forms = re.findall(r'<form method="post" action="local-choice">(.*?)</form>', body)
        self.assertEqual(len(forms), 5)
        fields = [dict(re.findall(r'name="(.*?)" value="(.*?)"', form)) for form in forms]
        self.assertCountEqual([f['choice'] for f in fields],
                              ['watchdogs', 'voice', 'managed', 'care_auto', 'home_auto'])
        return next(f for f in fields if f['choice'] == action)

    def submit(self, action='watchdogs'):
        return self.request('/local-choice', self.form(action))[0]

    def test_preflight_and_confirmation_do_not_touch_devices_or_update_policy(self):
        before = deepcopy(self.apps)
        settings = self.options.read_bytes()
        window = self.c.window_runtime.journal.read()
        form = self.form()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.request('/local-choice', form)[0], 200)
        self.assertEqual(self.writes, [(HOME, {'watchdog': True}), (CARE, {'watchdog': True})])
        before[HOME]['watchdog'] = before[CARE]['watchdog'] = True
        self.assertEqual(before, self.apps)
        self.assertEqual(self.options.read_bytes(), settings)
        self.assertEqual(self.c.window_runtime.journal.read(), window)
        self.assertEqual(self.request('/local-choice', form)[0], 403)
        self.assertEqual(self.submit(), 200)
        self.assertEqual(len(self.writes), 2)

    def test_voice_is_separate_and_managed_only_changes_home(self):
        self.assertEqual(self.submit('voice'), 200)
        self.assertEqual(self.submit('managed'), 200)
        self.assertEqual(self.writes, [(VOICE, {'watchdog': True}), (HOME, {'auto_update': False})])
        self.assertTrue(self.apps[CARE]['auto_update'])
        self.assertTrue(self.apps[VOICE]['auto_update'])
        self.assertFalse(self.apps[HOME]['watchdog'])

    def test_native_updates_are_explicit_independent_and_idempotent(self):
        for app in self.apps.values():
            app['auto_update'] = False
        expected = deepcopy(self.apps)
        settings = self.options.read_bytes()
        window = self.c.window_runtime.journal.read()
        for action, app in [('care_auto', CARE), ('home_auto', HOME)]:
            with self.subTest(action=action):
                self.writes.clear()
                self.assertEqual(self.submit(action), 200)
                self.assertEqual(self.submit(action), 200)
                self.assertEqual(self.writes, [(app, {'auto_update': True})])
                expected[app]['auto_update'] = True
                self.assertEqual(self.apps, expected)
                self.assertEqual(self.options.read_bytes(), settings)
                self.assertEqual(self.c.window_runtime.journal.read(), window)
        self.assertEqual(self.submit('managed'), 200)
        expected[HOME]['auto_update'] = False
        self.assertEqual(self.apps, expected)

    def test_care_auto_works_without_home_or_a_managed_window(self):
        del self.apps[HOME]
        self.apps[CARE]['auto_update'] = False
        self.c.window_runtime.journal.path.unlink()
        self.assertEqual(self.submit('care_auto'), 200)
        self.assertEqual(self.writes, [(CARE, {'auto_update': True})])
        self.assertTrue(self.apps[CARE]['auto_update'])

    def test_native_updates_require_readback_and_do_not_replay_a_lost_reply(self):
        for action, app in [('care_auto', CARE), ('home_auto', HOME)]:
            with self.subTest(action=action):
                self.apps[app]['auto_update'] = False
                self.writes.clear()
                self.ignore.add(app)
                self.assertEqual(self.submit(action), 409)
                self.assertEqual(self.writes, [(app, {'auto_update': True})])
                self.ignore.clear()
                self.writes.clear()
                self.lose_reply.add(app)
                form = self.form(action)
                self.assertEqual(self.request('/local-choice', form)[0], 409)
                self.assertEqual(self.request('/local-choice', form)[0], 403)
                self.assertEqual(self.writes, [(app, {'auto_update': True})])
                self.lose_reply.clear()

    def test_missing_invalid_repeated_or_extra_fields_and_unexpected_targets(self):
        form = self.form()
        for body in [dict(choice='managed'), dict(csrf=form['csrf']), dict(form, csrf='wrong'),
                     dict(form, csrf=[form['csrf'], form['csrf']]), dict(form, choice=['voice', 'managed']),
                     dict(form, choice='unknown'), dict(form, slug=VOICE), dict(form, choice=HOME),
                     dict(form, option='watchdog'), dict(form, choice='x' * 2050)]:
            self.assertEqual(self.request('/local-choice', body)[0], 403)
        for route in ['/local-choice?choice=voice', '/local-choice/voice', '/pair', '/checks']:
            self.assertEqual(self.request(route, form)[0], 403)
        self.assertEqual(self.request('/local-choice')[0], 403)
        self.server.ingress_ip = '172.30.32.2'
        self.assertEqual(self.request('/local-choice', form)[0], 403)
        self.assertEqual(self.calls, [])

    def test_no_action_when_pairing_lost_or_setup_is_running(self):
        form = self.form()
        with self.server.setup_lock:
            self.assertEqual(self.request('/local-choice', form)[0], 409)
        self.c.data.pop('credential')
        self.assertNotIn('action="local-choice"', self.request()[1])
        self.assertEqual(self.request('/local-choice', form)[0], 409)
        self.assertEqual(self.calls, [])

    def test_all_versions_and_identities_validated_before_first_write(self):
        for app, key, value, action in [
            (CARE, 'version', '0.3.0', 'care_auto'), (HOME, 'version', '0.26.9', 'home_auto'),
            (CARE, 'auto_update', None, 'care_auto'), (HOME, 'auto_update', 0, 'home_auto'),
            (CARE, 'slug', HOME, 'care_auto'), (HOME, 'repository', 'foreign', 'home_auto'),
            (CARE, 'version_pending', True, 'care_auto'), (HOME, 'state', 'stopped', 'home_auto'),
            (HOME, 'version', '0.26.99', 'watchdogs'), (VOICE, 'version', '0.5.0', 'voice'),
            (CARE, 'version', '0.3.0', 'watchdogs'), (HOME, 'version', '0.27.0-rc1', 'managed'),
            (CARE, 'version_pending', True, 'watchdogs'), (CARE, 'state', 'stopped', 'watchdogs'),
            (CARE, 'watchdog', 0, 'watchdogs'), (HOME, 'auto_update', None, 'managed'),
            (HOME, 'repository', 'other', 'watchdogs'), (CARE, 'repository', 'foreign', 'watchdogs'),
            (HOME, 'slug', VOICE, 'watchdogs'), (VOICE, 'slug', CARE, 'voice')]:
            with self.subTest(app=app, key=key, value=value):
                saved = dict(self.apps[app])
                self.apps[app][key] = value
                self.assertEqual(self.submit(action), 409)
                self.assertEqual(self.writes, [])
                self.apps[app] = saved

    def test_pending_connector_restore_or_ambiguous_result_is_preserved(self):
        self.c.data['active'] = IDENT
        for phase in ['restore', 'restore_dispatch', 'verify', 'unknown']:
            self.c.data['records'][IDENT] = {'phase': phase}
            for action in ('watchdogs', 'care_auto', 'home_auto'):
                self.assertEqual(self.submit(action), 409)
            self.assertEqual(self.c.data['records'][IDENT], {'phase': phase})
        self.assertEqual(self.calls, [])
        self.c.data['records'][IDENT]['phase'] = 'recovered'
        self.assertEqual(self.submit(), 200)

    def test_system_recovery_journal_kept_unchanged(self):
        path = self.c.directory / 'system-update.json'
        job = dict(schema=1, id=IDENT, component='core', before='2026.12.1', target='2026.12.2',
                   core_before='2026.12.1', revision=1, created_at=self.now, phase='unknown',
                   password='b' * 64, backup_id='deadbeef', job_id=None, healthy_since=None,
                   scope='c' * 64, stage='update')
        for data in ['{', json.dumps(job), json.dumps(dict(job, phase='backup_dispatch'))]:
            path.write_text(data)
            for action in ('managed', 'care_auto', 'home_auto'):
                self.assertEqual(self.submit(action), 409)
            self.assertEqual(path.read_text(), data)
        self.assertEqual(self.calls, [])

    def test_managed_requires_saved_active_window_connection_and_local_choices(self):
        self.c.last_report_at -= 100
        self.assertEqual(self.submit('managed'), 409)
        self.c.last_report_at = self.now
        opts = self.c.options()
        for key in ['allow_updates', 'allow_system_updates']:
            self.options.write_text(json.dumps({**opts, key: False}))
            self.assertEqual(self.submit('managed'), 409)
        self.options.write_text(json.dumps(opts))
        # Re-enabling management starts a new enrolment without the old schedule.
        self.assertEqual(self.submit('managed'), 409)
        journal = self.c.window_runtime.journal
        journal.configure(POLICY, 0)
        journal.hold(expected_revision=1, paused=True)
        self.assertEqual(self.submit('managed'), 409)
        journal.hold(expected_revision=2, paused=False)
        journal.configure(dict(POLICY, revision=4, enabled=False), 3)
        self.assertEqual(self.submit('managed'), 409)
        journal.path.unlink()
        self.assertEqual(self.submit('managed'), 409)
        self.assertEqual(self.writes, [])

    def test_current_enrolment_cannot_borrow_a_previous_pairing_window(self):
        previous = self.c.window_runtime.journal
        self.c.data['credential']['token'] = 'b' * 64
        self.assertEqual(self.submit('managed'), 409)
        self.assertNotEqual(self.c.window_runtime.journal.path, previous.path)
        self.assertEqual(previous.read()['policy'], POLICY)
        self.assertEqual(self.writes, [])

    def test_deferred_or_uncertain_window_blocks_handover_to_managed_updates(self):
        journal = self.c.window_runtime.journal
        journal.hold(expected_revision=1, paused=False,
                     defer_until=datetime.fromtimestamp(self.now + 7200, timezone.utc))
        self.assertEqual(self.submit('managed'), 409)
        journal.hold(expected_revision=2, paused=False)
        when = datetime.fromtimestamp(self.now, timezone.utc).replace(hour=2, minute=10)
        result = journal.reserve(IDENT, when, expected_revision=3, estimate_seconds=1800,
                                 locally_enabled=True, authority_current=True, service_ready=True,
                                 active_use=False)
        self.assertTrue(result['eligible'])
        self.assertEqual(self.submit('managed'), 409)
        journal.finish(IDENT, verified=False)
        for action in ('managed', 'care_auto', 'home_auto'):
            self.assertEqual(self.submit(action), 409)
        self.c.window_runtime = WindowRuntime(self.c)
        for action in ('care_auto', 'home_auto'):
            self.assertEqual(self.submit(action), 409)
        self.assertEqual(journal.read()['inflight']['phase'], 'unknown')
        self.assertEqual(self.writes, [])

    def test_schedule_change_between_preflight_and_write_requires_a_new_confirmation(self):
        journal = self.c.window_runtime.journal
        def change(app):
            if app == HOME and journal.read()['policy']['revision'] == 1:
                journal.configure(dict(POLICY, revision=2, start='03:00'), 1)
        self.before_read = change
        self.assertEqual(self.submit('managed'), 409)
        self.assertEqual(self.writes, [])
        self.assertEqual(self.submit('managed'), 200)
        self.assertEqual(self.writes, [(HOME, {'auto_update': False})])

    def test_version_change_during_preflight_prevents_write(self):
        def change(app):
            if app == CARE and len(self.calls) > 1:
                self.apps[HOME]['version'] = '0.26.8'
        self.before_read = change
        self.assertEqual(self.submit(), 409)
        self.assertEqual(self.writes, [])

    def test_write_requires_readback_and_uncertain_reply_is_not_replayed(self):
        self.ignore.add(HOME)
        self.assertEqual(self.submit(), 409)
        self.assertEqual(self.writes, [(HOME, {'watchdog': True})])
        self.writes.clear()
        self.ignore.clear()
        self.lose_reply.add(CARE)
        form = self.form()
        code, body = self.request('/local-choice', form)
        self.assertEqual(code, 409)
        self.assertIn('Some choices may have been applied', body)
        self.assertEqual(self.request('/local-choice', form)[0], 403)
        self.assertEqual(self.writes, [(HOME, {'watchdog': True}), (CARE, {'watchdog': True})])


if __name__ == '__main__':
    unittest.main()
