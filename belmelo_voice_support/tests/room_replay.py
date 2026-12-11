"""Replay synthetic speech through the real Voice Support HTTP/websocket service."""

import argparse
import asyncio
import json
import subprocess
from pathlib import Path

from aiohttp import ClientSession

BYTES_PER_MS = 32
SAMPLES = {
    "wake": "hey belle",
    "control": "turn off the living room lights",
    "list": "please add milk",
    "rest": "to the shopping list",
    "tv": "the more the merrier",
    "similar": "they fell",
}


def generate(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in SAMPLES.items():
        pcm = subprocess.check_output([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"flite=text={text}:voice=rms",
            "-ar", "16000", "-ac", "1", "-f", "s16le", "-",
        ])
        samples = memoryview(pcm).cast("h")
        voiced = [i for i, sample in enumerate(samples) if abs(sample) > 220]
        (folder / f"{name}.pcm").write_bytes(pcm[2 * voiced[0]:2 * (voiced[-1] + 1)])


async def check(folder, url):
    audio = {name: (folder / f"{name}.pcm").read_bytes() for name in SAMPLES}
    async with ClientSession() as http:
        async with http.get(url + "/info") as response:
            response.raise_for_status()
            info = await response.json()
        assert {"hey_belle", "okay_nabu", "hey_jarvis", "hey_mycroft"} <= {
            word["id"] for word in info["wake_words"]
        }, info

        async def run(wake, command, satellite="assist_satellite.replay"):
            prefix = (bytes(48000) + audio[wake])[-48000:] if wake else b""
            payload = prefix + command + bytes(32000 * 3)
            async with http.ws_connect(url + "/run") as ws:
                await ws.send_json({
                    "type": "run-start", "satellite_id": satellite,
                    "wake_word_phrase": "Hey Belle" if wake else None,
                    "wake_word_audio_ms": len(prefix) // BYTES_PER_MS, "silence_seconds": 0.7,
                })
                for offset in range(0, len(payload), 1024):
                    await ws.send_bytes(payload[offset:offset + 1024])
                # Keep the mic open. The service must end the utterance itself.
                events = []
                async with asyncio.timeout(30):
                    while True:
                        event = await ws.receive_json()
                        events.append(event)
                        if event["type"] in {"stt-vad-end", "wake-word-rejected", "error"}:
                            break
                await ws.send_json({"type": "audio-end"})
                return events

        for negative in ("tv", "similar"):
            events = await run(negative, audio["control"])
            assert [e["type"] for e in events] == ["wake-word-rejected"], events
            assert events[0]["wake_word_output"].get("reason") != "answered_elsewhere", events
        paused = audio["list"] + bytes(420 * BYTES_PER_MS) + audio["rest"]
        for wake, command in [("wake", audio["control"]), ("wake", paused), (None, paused)]:
            events = await run(wake, command)
            expected = (["wake-word-end"] if wake else []) + ["stt-vad-start", "stt-vad-end"]
            assert [e["type"] for e in events] == expected, events
            if wake:
                split = events[0]["wake_word_output"]["wake_word_audio_ms"]
                assert 1250 <= split <= 1550, events
            spoken_end = (1500 if wake else 0) + len(command) / BYTES_PER_MS
            assert spoken_end <= events[-1]["timestamp"] <= spoken_end + 2200, events
            print(json.dumps(events), flush=True)

        # A fresh utterance heard by both room microphones gets one answer.
        await asyncio.sleep(1.1)
        rooms = await asyncio.gather(
            run("wake", audio["control"], "assist_satellite.living_room"),
            run("wake", audio["control"], "assist_satellite.kitchen"),
        )
        assert sorted(room[0]["type"] for room in rooms) == ["wake-word-end", "wake-word-rejected"], rooms
        assert any(room[0]["wake_word_output"].get("reason") == "answered_elsewhere" for room in rooms), rooms


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--generate", action="store_true")
    parser.add_argument("--url", default="http://127.0.0.1:10900")
    args = parser.parse_args()
    if args.generate:
        generate(args.folder)
    else:
        asyncio.run(check(args.folder, args.url))
