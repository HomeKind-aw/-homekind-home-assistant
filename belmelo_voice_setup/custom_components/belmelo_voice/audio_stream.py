"""Bounded 16 kHz mono PCM for a single Home Assistant Assist run."""
import io
import wave

from .const import MAX_PCM


async def pcm_chunks(stream):
    """Yield raw PCM immediately; unpack complete WAV input for legacy callers."""
    prefix = bytearray()
    tail = b""
    size = 0
    framed = None
    async for chunk in stream:
        if not isinstance(chunk, (bytes, bytearray, memoryview)):
            raise ValueError("Unsupported microphone audio.")
        if not chunk:
            continue
        size += len(chunk)
        if size > MAX_PCM + 44:
            raise ValueError("Use a shorter voice request.")
        if framed is None:
            prefix.extend(chunk)
            if len(prefix) < 12:
                continue
            framed = prefix[:4] == b"RIFF" and prefix[8:12] == b"WAVE"
            if framed:
                continue
            chunk = bytes(prefix)
            prefix.clear()
        elif framed:
            prefix.extend(chunk)
            continue

        if size > MAX_PCM:
            raise ValueError("Use a shorter voice request.")
        even = tail + bytes(chunk)
        tail = even[len(even) & ~1:]
        if len(even) >= 2:
            yield even[:len(even) & ~1]

    if framed:
        try:
            with wave.open(io.BytesIO(prefix), "rb") as reader:
                if (reader.getnchannels(), reader.getsampwidth(), reader.getframerate()) != (1, 2, 16000):
                    raise ValueError("The microphone audio format is unsupported.")
                samples = reader.readframes(reader.getnframes())
                if not samples or len(samples) != 2 * reader.getnframes() or len(samples) > MAX_PCM:
                    raise ValueError("The microphone audio is incomplete.")
        except (EOFError, wave.Error) as err:
            raise ValueError("The microphone audio is incomplete.") from err
        yield samples
    elif size == 0 or size % 2:
        raise ValueError("The microphone audio is incomplete.")
    elif prefix:
        yield bytes(prefix)
