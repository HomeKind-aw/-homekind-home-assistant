from service_fixture import paired
import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "homekind_bridge"))
import bridge
import sensor_journal

ENTITY = 'binary_sensor.test'
ID = 'aa111111-1111-4111-b111-111111111111'
REQ = 'bb111111-1111-4111-b111-111111111111'


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now = 1800000000.123456
        self.answer = dict(tracked=[dict(entity_id=ENTITY, id=ID, history_enabled=True, history_key='room1')],
                           history=dict(protocol=1, accepted=True, request=None))
        self.online = True
        self.start()
        self.c.stream_sync()
        self.addCleanup(lambda: self.c.journal.close())

    def start(self, pairing='test'):
        def request(url, token, payload):
            self.sent = payload
            if not self.online:
                raise bridge.BridgeError()
            return copy.deepcopy(self.answer)
        self.c = paired(bridge.Connector, {'entity_ids': [ENTITY]}, self.temp.name,
                                  request=request, clock=lambda: self.now)
        self.c.credentials.update(bridge_id=pairing)
        self.c.save()
        self.c.open_journal()
        self.c.stream_connected = True

    def event(self, value, offset=0):
        stamp = self.c.history_time(self.now+offset)
        return dict(entity_id=ENTITY,state=value,last_changed=stamp,last_updated=stamp,
                    attributes=dict(device_class='door',friendly_name='Private'))

    def change(self, value):
        self.now += 1
        self.c.accept_state(self.event(value))

    def sync(self):
        self.c.stream_sync()
        return self.sent['bridge_info']['history']

    def test_overnight_restart_retry_and_snapshot(self):
        self.online = False
        self.change('on')
        with self.assertRaises(bridge.BridgeError):
            self.sync()
        self.c.journal.close()
        self.start()
        self.change('off')  # cached history grant permits local storage only
        self.now += 11*3600
        self.online = True
        self.assertEqual(self.sync()['rows'], [])  # reauthorise
        self.answer['history']['accepted'] = False
        rows = self.sync()['rows']
        self.assertEqual([v['state'] for v in rows], ['on','off'])
        self.assertEqual(rows[-1]['at'], self.c.history_time(self.now-11*3600))
        self.assertNotIn('Private', str(rows))
        self.answer['history']['accepted'] = True
        self.sync()
        self.assertEqual(self.sync()['rows'], rows)
        self.assertEqual(self.sync()['rows'], [])

    def test_timely_live_ack_and_legacy_cloud(self):
        self.change('on')
        ack = self.answer.pop('history')
        self.assertEqual(self.sync()['rows'], [])
        self.now += 20
        self.assertEqual(self.sync()['rows'], [])
        self.answer['history'] = ack
        self.sync()
        self.assertEqual(len(self.sync()['rows']), 1)
        self.change('off')
        self.assertEqual(self.sync()['rows'], [])
        self.now += 20
        self.assertEqual(self.sync()['rows'], [])

    def test_scope_and_revision(self):
        self.change('on')
        self.now += 60
        self.answer['tracked'][0]['history_key'] = 'room2'
        self.assertEqual(self.sync()['rows'], [])
        self.assertEqual(self.sync()['rows'], [])
        self.change('off')
        self.c.journal.close()
        self.start('other')
        self.assertEqual(self.c.journal.allowed, {})
        self.sync()
        self.assertEqual(self.sync()['rows'], [])

    def test_bounded_queue_and_expiry(self):
        with patch.object(sensor_journal, 'CAP', 2):
            self.change('on')
            self.change('off')
            self.change('on')
        self.now += 86400*8
        self.assertEqual(self.sync()['dropped'], 3)
        self.assertEqual(self.sync()['rows'], [])

    def test_bounded_batches_and_exact_ack(self):
        for i in range(51):
            self.change('on' if i%2 else 'off')
        self.now += 30
        self.sync()
        self.assertEqual(len(self.sync()['rows']), 50)
        self.assertEqual(len(self.sync()['rows']), 1)
        self.assertEqual(self.sync()['rows'], [])

    def test_recorder_completion_follows_data_ack(self):
        self.answer['history']['request'] = dict(id=REQ,device_ids=[ID],
            start=self.c.history_time(self.now-3600),end=self.c.history_time(self.now))
        self.c.current[ENTITY] = self.event('off', -10)
        original = self.c.request
        calls = []
        def transport(url,token,data=None,timeout=12):
            if "/api/history/period/" in url:
                calls.append((url, data, timeout))
                return [[self.event('on', -50),self.event('off', -40)]]
            return original(url,token,data)
        self.c.request = transport
        self.c.native_transport = True
        self.sync()
        self.c.journal.worker.join(timeout=2)
        batch = self.sync()
        self.assertNotIn('completed', batch)
        self.assertEqual([r['request_id'] for r in batch['rows']], [REQ,REQ])
        self.assertEqual(self.sync()['completed'], dict(id=REQ,status='complete'))
        self.assertEqual(self.c.current[ENTITY], self.event('off', -10))
        self.assertEqual(calls[0][1:], (None, 8))
        self.assertIn('filter_entity_id=' + ENTITY, calls[0][0])
        self.assertFalse(self.sent['states'])

    def test_unselected_and_assumed_are_never_recovered(self):
        raw = self.event('off')
        raw['attributes']['assumed_state'] = True
        self.assertIsNone(self.c.history_row(raw))
        self.answer['tracked'][0]['history_enabled'] = False
        self.sync()
        self.assertIsNone(self.c.history_row(self.event('on')))

    def test_recorder_class_and_unit_must_match_current(self):
        self.c.current[ENTITY] = self.event('off')
        raw = self.event('on', -50)
        self.assertIsNotNone(self.c.recorder_row(raw))
        raw['attributes']['device_class'] = 'occupancy'
        self.assertIsNone(self.c.recorder_row(raw))
        raw['attributes'].update(device_class='door', unit_of_measurement='x')
        self.assertIsNone(self.c.recorder_row(raw))

    def test_fast_transient_preserves_both_edges(self):
        self.change('off')
        self.sync()
        self.change('on')
        self.change('off')
        self.assertEqual([x['state'] for x in self.sync()['rows']], ['on','off'])
