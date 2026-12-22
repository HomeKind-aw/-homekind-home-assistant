"""One installer entry, independent Home and Care credentials, no real hub."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

from homekind_maintenance import pairing
from homekind_maintenance.maintenance import Companion, MaintenanceError, CLOUD
from homekind_maintenance.recovery_ui import maintenance_page

HOME = 'a123bc45_homekind_bridge'
SECRET, PROOF = 'a'*64, 'b'*64
CODE = 'BC1.'+SECRET+'.'+PROOF+'.sb_publishable_'+'z'*30


class CareSetup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.options = root/'options.json'
        self.choices = {'pairing_code':'','allow_updates':False,'allow_system_updates':False,'support':{'enabled':False}}
        self.options.write_text(json.dumps(self.choices))
        self.now = 1000
        self.info = {'slug': HOME, 'repository':'a123bc45', 'version':'0.26.8', 'version_latest':'0.26.8',
                     'state':'stopped', 'auto_update':False,'options': dict(pairing.EMPTY)}
        self.saved = []
        self.reports = []
        self.link = str(uuid.uuid4())
        self.care = Companion(root/'data',call=self.request,clock=lambda:self.now,options_path=self.options)
        stub = patch.object(pairing,'exchange',side_effect=self.exchange)
        self.exchange_mock = stub.start()
        self.addCleanup(stub.stop)

    def request(self,url,token,payload=None,timeout=25):
        result = {}
        if url == CLOUD+'/maintenance':
            self.assertFalse(payload['payload']['ready'])
            self.reports.append(payload)
            return {'command':{'operation':'update'}}
        path=url.removeprefix('http://supervisor')
        if path=='/addons/self/info':
            result={'slug':'a123bc45_homekind_maintenance','repository':'a123bc45'}
        elif path=='/addons/'+HOME+'/info':
            result=dict(self.info)
        elif path=='/addons/'+HOME+'/options':
            self.info['options']=payload['options']
            self.saved.append((path,payload))
        elif path=='/addons/self/options':
            self.saved.append((path,payload))
        else:
            raise AssertionError('Unexpected route')
        return {'result':'ok','data':result}

    def exchange(self,pending,finish):
        self.assertEqual(pending['proof'],PROOF)
        self.assertEqual(pending['home_hash'],hashlib.sha256(SECRET.encode()).hexdigest())
        if finish:
            self.assertTrue(self.info['options']['pairing_code'].endswith('.'+pending['installation']))
            return {'link_id':self.link}
        return {'reserved':True,'expires_at':datetime.fromtimestamp(1600, timezone.utc).isoformat()}

    def test_code_only_enters_care_once_and_no_automatic_changes(self):
        self.care.connect_setup(CODE,True)
        self.assertEqual(len(self.saved),1)
        self.assertEqual(self.saved[0][0],'/addons/'+HOME+'/options')
        self.assertNotIn(PROOF,json.dumps(self.saved))
        self.assertEqual(self.info['options']['entity_ids'],[])
        self.assertFalse(self.care.setup_status()['paired'])
        self.assertEqual(self.care.options(),self.choices)
        page=maintenance_page(self.care,'fixture')
        self.assertIn('Finish setup',page)
        self.assertNotIn(SECRET,page)
        self.assertNotIn(PROOF,page)
        self.info['state']='started'
        self.care.connect_setup(pairing.FINISH,True)
        self.assertIsNone(self.care._combined)
        saved = self.care.options()
        self.assertTrue(saved['allow_updates'] and saved['allow_system_updates'])
        self.assertFalse(saved['support']['enabled'])
        key = self.care.data['credential']['token']
        self.assertNotIn(key,CODE)
        self.assertEqual(saved['pairing_code'],self.link+'.'+key)
        self.assertEqual(self.care.data['pairing_hash'],pairing.digest(saved['pairing_code']))
        self.assertEqual(len(self.reports),1)
        self.assertEqual(len(self.saved),2)
        self.assertEqual(self.care.data['records'],{})
        with self.assertRaises(MaintenanceError):
            self.care.connect_setup(pairing.FINISH,True)

    def test_expiry_and_stopped_home_fail_closed(self):
        self.care.connect_setup(CODE,True)
        with self.assertRaises(MaintenanceError):
            self.care.connect_setup(pairing.FINISH,True)
        self.now=1601
        self.info['state']='started'
        with self.assertRaises(MaintenanceError):
            self.care.connect_setup(pairing.FINISH,True)
        self.assertEqual(self.care.options(),self.choices)
        self.assertFalse(self.care.setup_status()['paired'])
        self.assertEqual(self.exchange_mock.call_count,1)

    def test_rejected_or_stale_approval_cannot_replace_local_choices(self):
        self.exchange_mock.side_effect=MaintenanceError('Not approved')
        with self.assertRaises(MaintenanceError):
            self.care.connect_setup(CODE,True)
        self.assertEqual(self.saved,[])
        self.exchange_mock.side_effect=self.exchange
        self.care.connect_setup(CODE,True)
        self.info['state']='started'
        self.options.write_text(json.dumps(dict(self.choices,allow_system_updates=True)))
        with self.assertRaises(MaintenanceError):
            self.care.connect_setup(pairing.FINISH,True)
        self.assertFalse(self.care.setup_status()['paired'])

    def test_never_replaces_working_care(self):
        self.care.data['credential']={'id':self.link,'token':'unchanged'}
        with self.assertRaises(MaintenanceError):
            self.care.connect_setup(CODE,True)
        self.assertEqual(self.care.data['credential']['token'],'unchanged')
        self.assertEqual(self.saved,[])

    def test_requires_explicit_opt_in_and_pristine_same_repository_home(self):
        with self.assertRaises(MaintenanceError):
            self.care.connect_setup(CODE,False)
        for k,v in [('options',{}),('options',dict(pairing.EMPTY,read_only=False)),('repository','other'),
                    ('version','0.26.7'),('state','started'),('slug','other')]:
            with patch.dict(self.info,{k:v}),self.assertRaises(MaintenanceError):
                self.care.connect_setup(CODE,True)
        self.assertEqual(self.saved,[])
        self.assertEqual(self.exchange_mock.call_count,0)
