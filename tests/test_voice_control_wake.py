import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "homekind_bridge"))
import bridge


class RoomHintTest(unittest.TestCase):
    def test_only_a_limited_lane_signal_and_no_dispatch(self):
        wake = Mock(spec=["signal"])
        connector = SimpleNamespace(command_wake=wake)
        stream = bridge.HAStream(connector, connect=lambda: None)
        def hint(data, kind="belmelo_voice_control_ready"):
            stream.voice_control_hint({"event_type": kind, "data": data})
        with patch.object(bridge.time, "monotonic", return_value=10):
            for data in (None, [], {"lane": "group"}, {"lane": {}}, {"lane": "device", "entity_id": "light.x"}):
                hint(data)
            hint({"lane": "device"}, "state_changed")
            wake.signal.assert_not_called()
            hint({"lane": "media"}); hint({"lane": "device"}); hint({"lane": "media"})
            self.assertEqual([call.args for call in wake.signal.call_args_list], [("media",), ("device",)])
        with patch.object(bridge.time, "monotonic", return_value=11):
            hint({"lane":"media"})
            self.assertEqual(wake.signal.call_count, 3)
        connector.command_wake = None
        hint({"lane":"device"})
