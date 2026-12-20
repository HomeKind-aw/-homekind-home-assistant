"""Service-window boundaries for offline recovery, using a local journal only."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'homekind_bridge'))
from sensor_journal import Journal


class RecoveryWindowTests(unittest.TestCase):
    floor = '2026-12-20T12:00:00.000001+00:00'

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        connector = SimpleNamespace(
            directory=Path(temp.name), clock=lambda: 1797768010, stopping=lambda: False,
            credentials=dict(installation_id='local', bridge_id='bridge', token='test'),
            allowlist={'sensor.demo'}, stream_connected=False,
            tracked=[dict(entity_id='sensor.demo', id='test', history_enabled=True, history_key='key')])
        self.journal = Journal(connector)
        self.addCleanup(self.journal.close)
        self.reply = dict(history=dict(protocol=1, accepted=True, request=dict(id='recovery')))
        self.journal.confirm(self.reply, [])

    def add(self, at):
        row = dict(entity_id='sensor.demo', device_id='test', key='key', state='1', at=at)
        self.assertTrue(self.journal.add(row, 'recovery'))

    def test_entire_request_precedes_window(self):
        self.add('2026-12-20T12:00:00Z')
        self.journal.set('done', 'complete')
        info, ids = self.journal.prepare(since=self.floor)
        self.assertEqual((info['rows'], ids), ([], []))
        self.assertEqual(info['completed'], dict(id='recovery', status='partial'))
        self.assertEqual(self.journal.prepare(since=self.floor)[0], info)

    def test_mixed_request_waits_for_eligible_rows_and_reports_partial(self):
        self.add('2026-12-20T13:00:00.000000+01:00')
        self.assertEqual(self.journal.prepare(since=self.floor)[0]['rows'], [])
        self.add(self.floor)
        self.add('2026-12-20T11:00:00.000002-01:00')
        self.journal.set('done', 'complete')
        info, ids = self.journal.prepare(since=self.floor)
        self.assertEqual(len(ids), 2)
        self.assertEqual([r['at'] for r in info['rows']], [self.floor, '2026-12-20T11:00:00.000002-01:00'])
        self.assertNotIn('completed', info)
        self.journal.confirm(self.reply, ids)
        self.assertEqual(self.journal.prepare(since=self.floor)[0]['completed']['status'], 'partial')

    def test_missing_window_keeps_all_rows(self):
        self.add('2026-12-20T12:00:00Z')
        self.journal.set('done', 'complete')
        info, ids = self.journal.prepare()
        self.assertEqual(len(info['rows']), 1)
        self.journal.confirm(self.reply, ids)
        self.assertEqual(self.journal.prepare()[0]['completed']['status'], 'complete')
