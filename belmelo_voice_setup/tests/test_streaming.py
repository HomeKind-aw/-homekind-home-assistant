"""Exercise the real chunked upload against a local fictional gateway."""
import asyncio
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer

PACKAGE = 'belle_stream_contract'
package = types.ModuleType(PACKAGE)
package.__path__ = [str(Path(__file__).resolve().parents[1] / 'custom_components/belmelo_voice')]
sys.modules[PACKAGE] = package
api = importlib.import_module(PACKAGE + '.client')
audio = importlib.import_module(PACKAGE + '.audio_stream')


async def chunks(*parts):
    for part in parts:
        yield part


class LocalGatewayTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.first = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = []
        self.operations = []
        self.handled = True
        self.allow_stream = True
        self.bad_turn = False
        self.fail = False

        async def gateway(request):
            self.assertEqual(request.headers['Authorization'], 'Bearer fake-token')
            self.assertEqual(request.headers['X-Belmelo-Endpoint'], 'fake-endpoint')
            turn = request.headers['X-Belmelo-Turn']
            self.calls.append((request.content_type, turn))
            if request.content_type == 'application/json':
                body = await request.json()
                self.operations.append(body)
                if body['operation'] == 'sync':
                    return web.json_response({'capabilities': {'pcm_stream_v1': self.allow_stream, 'local_power_v1':True}})
                if body['operation'] == 'local_power':
                    if self.fail:
                        return web.json_response({'error':'outcome unknown'}, status=503)
                    if self.handled is False:
                        return web.json_response({'handled':False})
                    return web.json_response({'handled':True,'turn_id':turn,'lane':'device','text':'Okay.'})
                return web.json_response({'text': 'Lights off.'})
            if self.fail:
                return web.json_response({'error':'Room access changed'},status=403)
            if request.content_type == api.PCM_STREAM_TYPE:
                start = await request.content.readany()
                self.first.set()
                try:
                    self.pcm = start + await request.read()
                except ConnectionResetError:
                    return web.Response(status=499)
            else:
                self.wav = await request.read()
            return web.json_response({'text':'turn off the lights','turn_id':'wrong' if self.bad_turn else turn})

        app = web.Application()
        app.router.add_post('/voice', gateway)
        self.server = TestServer(app)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        self.session = ClientSession()
        self.addAsyncCleanup(self.session.close)
        route = patch.object(api, 'API_URL', str(self.server.make_url('/voice')))
        route.start()
        self.addCleanup(route.stop)
        self.voice = api.BelleClient(self.session, {
            'endpoint_id':'fake-endpoint','name':'Kitchen','microphone':'mic','token':'fake-token'})

    async def test_gateway_receives_pcm_while_speaker_is_still_talking(self):
        await self.voice.sync({})
        async def speaking():
            yield b'a'*321
            await self.release.wait()
            yield b'b'*321
        async def run():
            words = await self.voice.transcribe(speaking())
            await self.voice.converse(words,'room','mic')
        task = asyncio.create_task(run())
        try:
            await asyncio.wait_for(self.first.wait(), 2)
            self.assertFalse(task.done())
        finally:
            self.release.set()
            await task
        self.assertEqual(self.pcm, b'a'*321+b'b'*321)
        self.assertEqual(self.calls[1][1], self.calls[2][1])

    async def test_fast_power_uses_same_turn_and_wakes_only_an_authorised_queue(self):
        await self.voice.sync({})
        wake = []
        self.voice.wake_connector = wake.append
        words = await self.voice.transcribe(chunks(b'a'*320))
        actual = await self.voice.converse(words, 'first', 'mic')
        self.assertTrue(actual['handled'])
        self.assertEqual(self.operations[-1]['operation'],'local_power')
        self.assertEqual(self.operations[-1]['desired'],'off')
        self.assertEqual(self.calls[-1][1],self.calls[-2][1])
        self.assertEqual(wake,['device'])

        # A follow-up always takes the context-aware conversational path.
        words = await self.voice.transcribe(chunks(b'b'*320))
        await self.voice.converse(words, 'first', 'mic')
        self.assertEqual(self.operations[-1]['operation'],'converse')
        self.assertEqual(wake,['device'])
        turn, stamp = self.voice.history["first"]
        self.voice.history["first"] = (turn, stamp - 21)
        words = await self.voice.transcribe(chunks(b"c"*320))
        await self.voice.converse(words, "first", "mic")
        self.assertEqual(self.operations[-1]["operation"], "local_power")

    async def test_power_decline_reuses_turn_but_a_transport_failure_never_replays(self):
        await self.voice.sync({})
        self.handled = False
        words = await self.voice.transcribe(chunks(b'a'*320))
        await self.voice.converse(words,'second','mic')
        self.assertEqual([v['operation'] for v in self.operations[-2:]], ['local_power','converse'])
        self.assertEqual(self.calls[-1][1],self.calls[-2][1])
        words = await self.voice.transcribe(chunks(b'a'*320))
        self.fail = True
        count = len(self.operations)
        with self.assertRaises(api.VoiceConnectionError):
            await self.voice.converse(words,'third','mic')
        self.assertEqual([v['operation'] for v in self.operations[count:]], ['local_power'])

    async def test_old_gateway_and_capability_removal_keep_one_wav_request(self):
        self.allow_stream = False
        await self.voice.sync({})
        self.assertEqual(await self.voice.transcribe(chunks(b'\0'*320)), 'turn off the lights')
        self.assertEqual(self.wav, api.make_wave(b'\0'*320))
        self.assertEqual([kind for kind,_ in self.calls], ['application/json','audio/wav'])

    async def test_mismatched_stream_turn_and_denied_access_never_replay_as_wav(self):
        await self.voice.sync({})
        self.bad_turn = True
        with self.assertRaises(api.VoiceConnectionError):
            await self.voice.transcribe(chunks(b'\0'*320))
        self.bad_turn = False
        self.fail = True
        with self.assertRaises(api.VoiceConnectionError):
            await self.voice.transcribe(chunks(b'\0'*320))
        self.assertFalse(self.voice.pending)
        self.assertEqual([k for k,_ in self.calls[1:]], [api.PCM_STREAM_TYPE]*2)

    async def test_cancelling_upload_releases_the_next_turn(self):
        await self.voice.sync({})
        async def unfinished():
            yield b'\0'*128
            await self.release.wait()
        task = asyncio.create_task(self.voice.transcribe(unfinished()))
        await asyncio.wait_for(self.first.wait(), 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(await self.voice.transcribe(chunks(b'\0'*32)), 'turn off the lights')
        self.assertNotEqual(self.calls[1][1], self.calls[2][1])

    async def test_local_controls_profile_still_uses_the_paired_conversation(self):
        # An explicitly commissioned HA local recogniser supplies a final transcript
        # directly to conversation. It does not submit audio or handle an intent here.
        with self.assertRaises(api.VoiceConnectionError):
            await self.voice.converse('turn off the lights', 'new', 'different-mic')
        self.assertFalse(self.calls)
        result = await self.voice.converse('turn off the lights','new','mic')
        self.assertEqual(result['text'], 'Lights off.')
        self.assertEqual([kind for kind,_ in self.calls], ['application/json'])


class PCMTest(unittest.IsolatedAsyncioTestCase):
    async def test_fragmented_wav_and_raw_are_lossless(self):
        raw = bytes(range(120))
        framed = api.make_wave(raw)
        for original in (raw, framed, raw[:2]):
            result = b''.join([v async for v in audio.pcm_chunks(chunks(*(bytes([x]) for x in original)))])
            self.assertEqual(result, raw if len(original)>2 else raw[:2])

    async def test_bad_length_odd_sample_truncated_wav_and_oversize_are_rejected(self):
        for data in (b'', b'123', b'RIFFxxxxWAVE', api.make_wave(b'ab'*100)[:-6], b'0'*(api.MAX_PCM+2)):
            with self.assertRaises(ValueError):
                async for _ in audio.pcm_chunks(chunks(data)):
                    pass
