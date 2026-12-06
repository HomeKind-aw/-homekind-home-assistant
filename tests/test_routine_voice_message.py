import pathlib
import sys
import threading
import unittest
from unittest.mock import MagicMock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "homekind_bridge"))
from media_control import MediaControls, playback


class RoutineVoiceTest(unittest.TestCase):
    def test_announcement_is_targeted_and_volume_is_per_message(self):
        entity = "media_player.bedroom"
        state = {"entity_id": entity, "state": "idle", "attributes": {"supported_features": 1048576 | 512}}
        self.assertIn("voice", playback(state, {})["features"])
        plain = {**state, "attributes": {"supported_features": 512}}
        self.assertNotIn("voice", playback(plain, {})["features"])
        connector = MagicMock()
        connector.options = {"media_control_entity_ids": [entity]}
        connector.allowlist = [entity]
        connector.lock = threading.Lock()
        connector.current = {entity: state}
        connector.stopping.return_value = False
        connector.ha.return_value = state
        command = {"id": "11111111-1111-4111-8111-111111111111", "lease_id": "22222222-2222-4222-8222-222222222222"}
        connector.cloud.return_value = {"authorised": True, "entity_id": entity, "action": "voice",
                                        "value": "33333333-3333-4333-8333-333333333333:20"}
        MediaControls(connector).execute(command)
        service, data = connector.ha.call_args_list[0].args
        self.assertEqual(service, "services/media_player/play_media")
        self.assertEqual(data["entity_id"], entity)
        self.assertIs(data["announce"], True)
        self.assertEqual(data["extra"], {"volume": 20})
        self.assertTrue(data["media_content_id"].endswith("lease=" + command["lease_id"]))
        self.assertEqual(connector.cloud.call_args.args[1]["status"], "reported")
