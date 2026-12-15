"""Bounded, no-retry transport for the approved shared microphone binding."""
from __future__ import annotations
import asyncio
import base64
from collections import OrderedDict
import io
import time
import uuid
import wave
from weakref import WeakKeyDictionary
from aiohttp import ClientError, ClientTimeout
from .const import API_URL, MAX_PCM, MAX_REPLY
from .audio_stream import pcm_chunks
from .local_actions import local_power_intent

PCM_STREAM_TYPE = "application/vnd.belmelo.pcm-stream"

ACKNOWLEDGEMENT_REPLY_AGE = 15
MAX_ACKNOWLEDGEMENT_BYTES = 65536
# Assist hashes the exact speech string before calling this adapter's TTS
# engine. Separate the two fixed clips from each other and earlier HA entries
# without changing the visible receipt or the exact text sent to the gateway.
ACKNOWLEDGEMENT_CACHE_SUFFIX = {"female":"\u2063", "male":"\u2063\u2063"}

class VoiceConnectionError(Exception):
    """A public, credential-free connection error."""

def make_wave(pcm: bytes) -> bytes:
    """Frame the raw Assist stream for the existing cloud transcription route."""
    if not pcm or len(pcm) > MAX_PCM or len(pcm) % 2:
        raise VoiceConnectionError("Use a short voice request, up to thirty seconds.")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(16000)
        writer.writeframes(pcm)
    return buf.getvalue()

async def _request(session, *, data=None, headers=None, audio=None):
    """Never retry a request whose physical or paid outcome may be unknown."""
    try:
        async with session.post(API_URL, json=data if audio is None else None,
            data=audio, headers=headers, timeout=ClientTimeout(total=50 if headers and headers.get("Content-Type") == PCM_STREAM_TYPE else 35),
            allow_redirects=False) as response:
            maximum = MAX_REPLY if response.headers.get("Content-Type", "").startswith("audio/") else (660000 if headers and headers.get("X-Belmelo-Reply") else 65536)
            chunks, size = [], 0
            async for chunk in response.content.iter_chunked(16384):
                size += len(chunk)
                if size > maximum:
                    raise VoiceConnectionError("Belle returned a reply that was too large.")
                chunks.append(chunk)
            body = b"".join(chunks)
            if response.status != 200:
                raise VoiceConnectionError("Belle could not finish the request. Check its microphone access and connection in Belmelo.")
            if response.headers.get("Content-Type", "").startswith("audio/"):
                return body
            import json
            return json.loads(body)
    except (ClientError, asyncio.TimeoutError, ValueError) as err:
        raise VoiceConnectionError("Belle is temporarily unavailable. Check the device before repeating a control.") from err

async def pair(session, code: str, token: str):
    return await _request(session, data={"operation":"pair", "pairing_code":code.strip().lower(), "token":token})

class BelleClient:
    def __init__(self, session, data, *, wake_connector=None):
        self.session = session
        self.endpoint = data["endpoint_id"]
        self.token = data["token"]
        self.microphone = data["microphone"]
        self.name = data["name"]
        self.lock = asyncio.Lock()
        self.stream_supported = False
        self.local_power_supported = False
        self.wake_connector = wake_connector
        # Assist awaits transcription and conversation in the same run task.
        # An aborted run must neither block nor lend its turn ID to a new run.
        self.pending = WeakKeyDictionary()
        self.history = OrderedDict()
        self.replies = OrderedDict()
        self.acknowledgements = {}
        self.inline = None

    def headers(self, turn, *, audio=False):
        return {"Authorization":"Bearer " + self.token,
            "X-Belmelo-Endpoint":self.endpoint, "X-Belmelo-Turn":turn,
            "Content-Type":"audio/wav" if audio else "application/json"}

    async def sync(self, runtime, event=None):
        body = {"operation":"sync", "runtime":runtime}
        if event is not None:
            body["event"] = event
        value = await _request(self.session, data=body, headers=self.headers(str(uuid.uuid4())))
        capabilities = value.get("capabilities") if isinstance(value, dict) else None
        self.stream_supported = isinstance(capabilities, dict) and capabilities.get("pcm_stream_v1") is True
        self.local_power_supported = isinstance(capabilities, dict) and capabilities.get("local_power_v1") is True
        return value

    async def transcribe(self, stream):
        if self.lock.locked():
            raise VoiceConnectionError("A voice request is already in progress.")
        request_task = asyncio.current_task()
        assert request_task is not None
        async with self.lock:
            self.pending.pop(request_task, None)
            turn = str(uuid.uuid4())
            headers = self.headers(turn, audio=True)
            if self.stream_supported:
                headers["Content-Type"] = PCM_STREAM_TYPE
                writer = None

                async def upload():
                    nonlocal writer
                    writer = asyncio.current_task()
                    try:
                        async for chunk in pcm_chunks(stream):
                            yield chunk
                    finally:
                        writer = None

                audio = upload()
                try:
                    value = await _request(self.session, audio=audio, headers=headers)
                finally:
                    # aiohttp can still be awaiting microphone audio in its writer
                    # when Assist cancels or the gateway returns an early response.
                    if writer is not None and writer is not request_task:
                        writer.cancel()
                        await asyncio.gather(writer, return_exceptions=True)
                    await audio.aclose()
                if not isinstance(value, dict) or value.get("turn_id") != turn:
                    raise VoiceConnectionError("Belle could not match this voice request.")
            else:
                # Select the original transport before consuming this run. A streamed
                # request is never submitted again after an uncertain response.
                try:
                    raw = bytearray()
                    async for chunk in pcm_chunks(stream):
                        raw.extend(chunk)
                    audio = make_wave(raw)
                except ValueError as err:
                    raise VoiceConnectionError(str(err)) from err
                value = await _request(self.session, audio=audio, headers=headers)
            if not isinstance(value.get("text"), str) or not value["text"].strip():
                raise VoiceConnectionError("Belle did not catch a request.")
            self.pending[request_task] = (turn, value["text"], time.monotonic())
            return value["text"]

    async def converse(self, text, conversation_id, device_id):
        if device_id is not None and device_id != self.microphone:
            raise VoiceConnectionError("Choose the Belle pipeline paired to this microphone.")
        if self.lock.locked():
            raise VoiceConnectionError("A voice request is already in progress.")
        async with self.lock:
            self.inline = None
            pending = self.pending.pop(asyncio.current_task(), None)
            recognised_here = pending is not None and pending[1] == text and time.monotonic() - pending[2] < 45
            turn = pending[0] if recognised_here else str(uuid.uuid4())
            previous = self.history.get(conversation_id)
            body = {"operation":"converse", "text":text}
            if previous and time.monotonic() - previous[1] < 280:
                body["previous_turn_id"] = previous[0]
            value = None
            if (self.local_power_supported and recognised_here and device_id == self.microphone
                    and not (previous and time.monotonic() - previous[1] < 20)):
                intent = local_power_intent(text)
                if intent is not None:
                    result = await _request(self.session, data={"operation":"local_power", "text":text, **intent},
                                            headers=self.headers(turn))
                    if not isinstance(result, dict) or type(result.get("handled")) is not bool:
                        raise VoiceConnectionError("Belle could not confirm this control request.")
                    if result["handled"]:
                        lane = "media" if intent["target"] == "tv" else "device"
                        if result.get("turn_id") != turn or result.get("lane") != lane:
                            raise VoiceConnectionError("Belle could not match this control request.")
                        value = result
                        if self.wake_connector:
                            self.wake_connector(lane)
            if value is None:
                headers = self.headers(turn)
                if recognised_here and device_id == self.microphone:
                    headers["X-Belmelo-Reply"] = "pcm24-v1"
                value = await _request(self.session, data=body, headers=headers)
                encoded = value.pop("pcm24", None) if isinstance(value, dict) else None
                if encoded is not None:
                    if (not headers.get("X-Belmelo-Reply") or value.get("turn_id") != turn
                            or value.get("silent") or not isinstance(encoded, str)):
                        raise VoiceConnectionError("Belle could not match this spoken reply.")
                    try:
                        pcm = base64.b64decode(encoded, validate=True)
                    except ValueError:
                        pcm = b""
                    if not pcm or len(pcm) > 480000 or len(pcm) % 2:
                        raise VoiceConnectionError("Belle could not play this spoken reply.")
                    buffer = io.BytesIO()
                    with wave.open(buffer, "wb") as out:
                        out.setparams((1, 2, 24000, 0, "NONE", "NONE"))
                        out.writeframes(pcm)
                    self.inline = (turn, buffer.getvalue())
                    asyncio.get_running_loop().call_later(20, self.expire_inline, turn)
            if not isinstance(value.get("text"), str) or not value["text"]:
                raise VoiceConnectionError("Belle returned an empty reply.")
            issued_at = time.monotonic()
            voice = value.get("acknowledgement_voice")
            if not isinstance(voice, str) or voice not in ACKNOWLEDGEMENT_CACHE_SUFFIX or value.get("silent") is True:
                voice = None
            caption = value["text"]
            playback_text = caption + ACKNOWLEDGEMENT_CACHE_SUFFIX.get(voice, "")
            self.history[conversation_id] = (turn, issued_at)
            direct = self.inline is not None and self.inline[0] == turn
            self.replies[playback_text] = (turn, issued_at, voice, caption, direct)
            while len(self.history) > 16:
                self.history.popitem(last=False)
            while len(self.replies) > 16:
                self.replies.popitem(last=False)
            return {**value, "playback_text":playback_text}

    def expire_inline(self, turn):
        if self.inline and self.inline[0] == turn:
            self.inline = None

    async def speak(self, message):
        item = self.replies.get(message)
        if item is None or time.monotonic() - item[1] > 280:
            raise VoiceConnectionError("Choose a current Belle reply.")
        turn, issued_at, voice, caption, direct = item
        if direct:
            if not self.inline or self.inline[0] != turn or time.monotonic() - issued_at > 20:
                raise VoiceConnectionError("Choose a current Belle reply.")
            _, audio = self.inline
            self.inline = None
            return audio
        # Every acknowledgement still requires a fresh authenticated turn for
        # this binding. Only its fixed, non-personal word can bypass cloud TTS.
        recent_acknowledgement = voice is not None and time.monotonic() - issued_at <= ACKNOWLEDGEMENT_REPLY_AGE
        if recent_acknowledgement and voice in self.acknowledgements:
            return self.acknowledgements[voice]
        audio = await _request(self.session, data={"operation":"speak", "text":caption}, headers=self.headers(turn))
        if recent_acknowledgement and isinstance(audio, bytes) and 0 < len(audio) <= MAX_ACKNOWLEDGEMENT_BYTES:
            self.acknowledgements[voice] = audio
        return audio
