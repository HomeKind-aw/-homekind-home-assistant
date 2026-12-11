"""Register Belle with the stock Parakeet verifier before Voice Support starts."""

from .ctc_wake import WAKE_WORDS, WakeWordCtc
from .upstream_main import main


if __name__ == "__main__":
    WAKE_WORDS["hey_belle"] = WakeWordCtc(
        spellings=("hey belle", "hey bell"),
        threshold=1.0,
        rivals=("hey bill", "hey ben", "hey bear", "they fell", "hey there", "hey baby"),
    )
    main()
