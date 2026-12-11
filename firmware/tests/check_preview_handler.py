"""Catch package merges that accidentally dispatch the stock wake handler too."""

import sys
from pathlib import Path

import yaml


class ConfigLoader(yaml.SafeLoader):
    pass


ConfigLoader.add_constructor("!lambda", lambda loader, node: loader.construct_scalar(node))
config = yaml.load(Path(sys.argv[1]).read_text(), Loader=ConfigLoader)
actions = config["micro_wake_word"]["on_wake_word_detected"]["then"]
assert len(actions) == 1, "Both vendor and Belle handlers would run for each detection"
rendered = yaml.safe_dump(actions)
assert rendered.count("voice_assistant.start:") == 1
assert rendered.count("id: belle_take_turn") == 1
assert "is_wake_word_audio_active()" in rendered
