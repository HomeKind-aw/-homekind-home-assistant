"""Run the existing setup page alongside the pinned Home Assistant verifier."""

import sys
from http.server import HTTPServer
from pathlib import Path
from threading import Thread

import yaml
from voice import __main__ as support
from voice.ctc_wake import WAKE_WORDS, WakeWordCtc
from voice.protocol import WakeWordEnd, WakeWordRejected
from voice_check import WakeCheck

sys.path.insert(0, "/opt/belmelo")
from installer import Handler


def serve():
    settings = yaml.safe_load(Path("wake.yaml").read_text())
    settings["wake_words"].update(yaml.safe_load(Path("hey_belle.yaml").read_text()))
    # Resolve relative model paths against the same directory as wake.yaml.
    config = Path("belle-wake.yaml")
    config.write_text(yaml.safe_dump(settings, sort_keys=False, allow_unicode=True))
    sys.argv.extend(["--wake-config", str(config.resolve())])
    WAKE_WORDS["hey_belle"] = WakeWordCtc(
        spellings=("hey belle", "hey bell"),
        threshold=1.0,
        rivals=("hey bill", "hey ben", "hey bear", "they fell", "hey there", "hey baby"),
    )
    # Replace the pinned server's recording hook with ephemeral counters.
    # A verifier without a model stays live and reports the problem in setup.
    Handler.wake_check = WakeCheck(WakeWordEnd, WakeWordRejected)
    support.WakeDebug = Handler.wake_check.observer
    with HTTPServer(("0.0.0.0", 8099), Handler) as setup:
        Thread(target=setup.serve_forever, daemon=True).start()
        try:
            support.main()
        finally:
            setup.shutdown()


if __name__ == "__main__":
    serve()
