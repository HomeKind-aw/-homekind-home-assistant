"""Replay a 16 kHz mono PCM WAV locally with ESPHome feature units and wake gating."""

import argparse
import json
import wave
from collections import deque
from pathlib import Path

import numpy as np
from pymicro_features import MicroFrontend
from tflite_micro import runtime


class StreamingModel:
    def __init__(self, manifest):
        spec = json.loads(manifest.read_text())
        micro = spec["micro"]
        self.interpreter = runtime.Interpreter.from_file(
            str(manifest.parent / spec["model"]), arena_size=micro["tensor_arena_size"]
        )
        shape = self.interpreter.get_input_details(0)["shape"]
        self.block = np.empty(shape, dtype=np.int8)
        self.step = 0
        self.cutoff = int(micro["probability_cutoff"] * 255)
        window = micro["sliding_window_size"]
        self.history = deque([0] * window, maxlen=window)

    def feed(self, frame):
        self.block[0, self.step] = frame
        self.step += 1
        if self.step < self.block.shape[1]:
            return False
        self.step = 0
        self.interpreter.set_input(self.block, 0)
        self.interpreter.invoke()
        self.history.append(int(self.interpreter.get_output(0)[0, 0]))
        return True

    def above_cutoff(self):
        return sum(self.history) > self.cutoff * len(self.history)


def replay(wav, model_manifest, vad_manifest):
    wake = StreamingModel(model_manifest)
    vad = StreamingModel(vad_manifest)
    frontend = MicroFrontend()
    quiet_frames_needed = 100
    frames_read = 0
    with wave.open(str(wav), "rb") as audio:
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, 16000):
            raise ValueError("Provide a 16 kHz mono, 16-bit PCM WAV.")
        while block := audio.readframes(160):
            if len(block) != 320:
                break
            frames_read += 160
            features = frontend.process_samples(block).features
            if not features:
                continue
            # pymicro-features 2.0.2 already expresses each raw bin in units of 1/25.6.
            raw = np.rint(np.asarray(features) * 25.6).astype(np.int32)
            frame = np.clip((raw * 256 + 333) // 666 - 128, -128, 127).astype(np.int8)
            vad.feed(frame)
            new_result = wake.feed(frame)
            if wake.history[-1] < wake.cutoff:
                quiet_frames_needed = max(0, quiet_frames_needed - 1)
            if new_result and not quiet_frames_needed and wake.above_cutoff() and vad.above_cutoff():
                yield round(frames_read / 16000, 3)
                wake.history = deque([0] * wake.history.maxlen, maxlen=wake.history.maxlen)
                quiet_frames_needed = 100


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", type=Path)
    parser.add_argument("wake_manifest", type=Path)
    parser.add_argument("vad_manifest", type=Path)
    args = parser.parse_args()
    print(json.dumps({"wake_times_seconds": list(replay(args.wav, args.wake_manifest, args.vad_manifest))}))
