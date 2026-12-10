import importlib.util
from pathlib import Path
import unittest


path = Path(__file__).resolve().parents[1] / "custom_components/belmelo_voice/local_actions.py"
spec = importlib.util.spec_from_file_location("local_actions", path)
actions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(actions)


class LocalRoomPowerTest(unittest.TestCase):
    def test_explicit_commands(self):
        cases = [
            ("Turn the living room lights off.", "lights", "off", "living room"),
            ("Could you please turn on the lights in the kitchen?", "lights", "on", "kitchen"),
            ("Switch the TV in this room off", "tv", "off", ""),
            ("Turn all the lights off here", "lights", "off", ""),
            ("  switch the television ON please! ", "tv", "on", ""),
            ("Turn the TV in the lounge on", "tv", "on", "lounge"),
        ]
        for speech, target, desired, room in cases:
            with self.subTest(speech=speech):
                self.assertEqual(actions.local_power_intent(speech),
                                 {"target": target, "desired": desired, "room": room})

    def test_ambiguous_and_other_conversations_stay_on_normal_path(self):
        for speech in (None, "", "don't turn the lights off", "should I turn on the TV?",
                       "the more the merrier", "then they said turn off the lights",
                       "turn the living room lights in the kitchen off", "turn all the TV off",
                       "turn the lights on and the TV off", "turn on every light in the house",
                       "turn off the bedside lamp", "could you turn it off", "are the lights off",
                       "turn on the lights tomorrow", "turn the TV volume off", "turn on my routine",
                       "turn on the lights; unlock the door", "switch on the TV and then the lights"):
            with self.subTest(speech=speech):
                self.assertIsNone(actions.local_power_intent(speech))
