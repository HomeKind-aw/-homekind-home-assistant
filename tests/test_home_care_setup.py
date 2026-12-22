"""Fresh Home must wait for local confirmation, including for Care invitations."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'homekind_bridge'))
from setup_server import SetupManager, SetupError
from bridge import Connector


class HomeCareSetup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.installation = str(uuid.uuid4())
        self.code = 'a'*64
        self.initial = {'pairing_code': 'BC1.' + self.code + '.' + self.installation, 'entity_ids': [],
                        'live_camera_entity_ids': [], 'media_control_entity_ids': [], 'read_only': True}
        self.path = self.root / 'options.json'
        self.path.write_text(json.dumps(self.initial))
        self.manager = SetupManager(self.root / 'connector', self.path)
        self.addCleanup(self.manager.stopped.set)

    def test_staged_invite_is_inert_and_redacted_until_owner_confirms(self):
        before = self.manager.status()
        self.assertTrue(before['home_staged'])
        self.assertFalse(before['paired'])
        self.assertNotIn(self.code, json.dumps(before))
        self.assertFalse(self.manager.credentials.exists())
        with self.assertRaises(SetupError):
            self.manager.configure({'pairing_code':'','entity_ids':[]})
        self.assertFalse(self.manager.credentials.exists())
        self.manager.configure({'pairing_code':'','entity_ids':[],'managed_settings':True})
        self.assertTrue(self.manager.options()['read_only'])
        self.assertFalse(self.manager.status()['home_staged'])
        calls = []
        def enrol(url, token, body):
            calls.append((url, token, body))
            return {'bridge_id':str(uuid.uuid4())}
        with patch.dict(os.environ,{'SUPERVISOR_TOKEN':'fixture'}):
            c = Connector(self.manager.options(), self.manager.directory, request=enrol)
            c.enrol()
            c.enrol()
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0][1],self.code)
        self.assertEqual(calls[0][2]['installation_id'],self.installation)
        self.assertNotIn(calls[0][2]['bridge_token'], json.dumps(self.initial))
        self.assertTrue(self.manager.paired())

    def test_existing_home_cannot_take_new_handoff(self):
        self.manager.credentials.write_text(json.dumps({'bridge_id': str(uuid.uuid4())}))
        self.assertFalse(self.manager.status()['home_staged'])
        self.manager.phase = 'pairing_required'
        with self.assertRaises(SetupError):
            self.manager.configure({'entity_ids':[],'managed_settings':True})

    def test_handoff_unavailable_when_home_settings_are_not_pristine(self):
        for key,value in [('pairing_code','BC1.'+self.code+'.bad'), ('read_only',False), ('entity_ids',['sensor.test'])]:
            self.path.write_text(json.dumps(dict(self.initial, **{key:value})))
            self.assertFalse(self.manager.status()['home_staged'])
            with self.assertRaises(SetupError):
                self.manager.configure({'entity_ids':[],'managed_settings':True})

    def test_handoff_does_not_replace_saved_local_configuration(self):
        self.manager.settings.write_text(json.dumps({'pairing_code':'','read_only':True,'entity_ids':[]}))
        self.assertFalse(self.manager.status()['home_staged'])
        with self.assertRaises(SetupError):
            self.manager.configure({'entity_ids':[],'managed_settings':True})
