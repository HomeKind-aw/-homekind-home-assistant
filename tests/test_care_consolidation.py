"""The add-on store and the upgrade path are both part of the release contract."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ConsolidatedApps(unittest.TestCase):
    def test_only_the_three_supported_apps_are_listed(self):
        apps = {'homekind_bridge': 'Belmelo Home', 'homekind_maintenance': 'Belmelo Care',
                'belmelo_voice_setup': 'Belmelo Voice'}
        manifests = [p for ext in ('yaml', 'yml', 'json') for p in ROOT.glob('*/config.' + ext)]
        self.assertCountEqual([p.parent.name for p in manifests], apps)
        for path in manifests:
            lines = path.read_text().splitlines()
            self.assertIn('slug: ' + path.parent.name, lines)
            self.assertIn('name: ' + apps[path.parent.name], lines)

    def test_updates_and_remote_support_remain_opt_in(self):
        care = (ROOT/'homekind_maintenance/config.yaml').read_text()
        options = care.split('options:\n')[1].split('schema:\n')[0]
        for key in ('allow_updates', 'allow_system_updates', 'enabled', 'allow_airtouch_reload'):
            self.assertIn(key + ': false', [s.strip() for s in options.splitlines()])
        self.assertNotIn('ports:', care)
        self.assertNotIn('host_network:', care)
        self.assertIn('panel_admin: true', care)
        home = (ROOT/'homekind_bridge/config.yaml').read_text()
        self.assertNotIn('hassio_role:', home)
        self.assertNotIn('tunnel_token:', home)
        self.assertIn('read_only: true', home)
