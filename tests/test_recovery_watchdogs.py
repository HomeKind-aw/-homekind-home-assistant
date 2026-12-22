"""Progress probes use no external network or credentials."""
from pathlib import Path
from types import SimpleNamespace
import http.client
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'homekind_bridge')]
from setup_server import SetupServer, SetupManager
from homekind_maintenance.maintenance import Companion


class WatchdogTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.care = Companion(directory.name)
        self.home = SetupManager(directory.name)
        self.addCleanup(self.home.stopped.set)

    def test_stalled_care_and_long_configuration_check(self):
        self.care.loop_at -= 380
        self.assertTrue(self.care.watchdog_ok())
        self.care.loop_at -= 530
        self.assertFalse(self.care.watchdog_ok())

    def test_stalled_worker_and_healthy_offline_backoff(self):
        home = self.home
        now = time.monotonic()
        home.last_cloud_at = None
        home.connector = SimpleNamespace(loop_at=now-30, stream=SimpleNamespace(loop_at=now-30))
        self.assertTrue(home.watchdog_ok())
        home.connector.stream.loop_at -= 180
        self.assertFalse(home.watchdog_ok())
        home.connector.stream.loop_at = now
        home.connector.loop_at -= 180
        self.assertFalse(home.watchdog_ok())
        home.connector = None
        self.assertTrue(home.watchdog_ok())
        home.settings_at -= 360
        self.assertFalse(home.watchdog_ok())

    def test_probe_returns_only_status_and_cannot_open_ingress(self):
        server = SetupServer(('127.0.0.1', 0), self.home)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def get(path):
            c = http.client.HTTPConnection(*server.server_address, timeout=2)
            try:
                c.request('GET', path)
                r = c.getresponse()
                return r.status, r.read()
            finally:
                c.close()
        self.assertEqual(get('/watchdog'), (200, b''))
        self.assertEqual(get('/watchdog?request=anything')[0], 403)
        self.assertEqual(get('/api/signals')[0], 403)
        self.home.loop_at -= 190
        self.assertEqual(get('/watchdog'), (503, b''))


class PrivateTunnelChecks(unittest.TestCase):
    def test_private_readiness_does_not_open_a_session(self):
        from unittest.mock import patch, Mock, call
        from homekind_maintenance.care_health import support_link
        with patch('http.client.HTTPConnection') as local:
            c = Mock()
            c.options.return_value = {'support': {'enabled':False}}
            self.assertIsNone(support_link(c, time.monotonic()+5))
            local.assert_not_called()
            c.options.return_value['support']['enabled'] = True
            http = local.return_value
            http.getresponse.side_effect = [Mock(status=200),Mock(status=501)]
            status = support_link(c, time.monotonic()+5)
            self.assertFalse(status.attention)
            self.assertEqual([c.args for c in local.call_args_list],
                             [('127.0.0.1',49312),('127.0.0.1',8099)])
            self.assertEqual(http.request.call_args_list, [call('GET','/ready'),call('GET','/v1/support')])
            http.getresponse.side_effect = [Mock(status=503)]
            self.assertTrue(support_link(c, time.monotonic()+5).attention)
            http.getresponse.side_effect = [Mock(status=200),OSError()]
            self.assertTrue(support_link(c, time.monotonic()+5).attention)
