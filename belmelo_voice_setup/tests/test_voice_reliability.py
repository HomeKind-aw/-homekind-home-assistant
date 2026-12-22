"""Exercise local wake checks without microphones, models or home data."""
import asyncio
from http.client import HTTPConnection
from http.server import HTTPServer
import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock
from urllib.parse import urlencode


ROOT = Path(__file__).resolve().parents[1]


def module(filename):
    spec = importlib.util.spec_from_file_location(filename, ROOT / filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


check = module("voice_check.py")
installer = module("installer.py")


class Accepted:
    pass


class Rejected:
    pass


class Checks(unittest.TestCase):
    def setUp(self):
        self.live = check.WakeCheck(Accepted, Rejected)
        self.addCleanup(self.live.clear)
        self.verifier = SimpleNamespace(wake_word_id=lambda phrase: phrase)
        self.start = SimpleNamespace(wake_word_phrase="hey_belle", satellite_id="private-room")

    def test_app_installs_ephemeral_observer_and_shows_model_readiness(self):
        from contextlib import chdir
        from types import ModuleType
        import yaml

        support = ModuleType("voice.__main__")
        support.main = Mock()
        registry = SimpleNamespace(WAKE_WORDS={}, WakeWordCtc=Mock())
        protocol = SimpleNamespace(WakeWordEnd=Accepted, WakeWordRejected=Rejected)
        handler = type("Handler", (), {})
        modules = {"voice": SimpleNamespace(__main__=support), "voice.ctc_wake": registry,
                   "voice.protocol": protocol, "voice_check": check,
                   "installer": SimpleNamespace(Handler=handler)}
        with TemporaryDirectory() as tmp, chdir(tmp), patch.dict(sys.modules, modules), \
                patch.object(sys, "path", sys.path.copy()), patch.object(sys, "argv", ["belle"]):
            Path("wake.yaml").write_text("wake_words: {}")
            Path("hey_belle.yaml").write_bytes((ROOT / "hey_belle.yaml").read_bytes())
            belle = module("belle.py")
            with patch.object(belle, "HTTPServer"), patch.object(belle, "Thread"):
                belle.serve()
            self.assertIn("hey_belle", yaml.safe_load(Path("belle-wake.yaml").read_text())["wake_words"])
            support.main.assert_called_once()
            observer = support.WakeDebug(Path(tmp), about=lambda: {"verifier":{"second_opinion": True}},
                                         config_files=[])
            self.assertIs(observer, handler.wake_check)
            with patch.object(check, "model_available", return_value=True):
                self.assertIn("extra speech model is loaded", observer.panel("token"))
            with patch.object(check, "model_available", return_value=False):
                self.assertIn("running without Hey Belle", observer.panel("token"))
                self.assertNotIn("Start two-minute check", observer.panel("token"))

    def test_probe_limits_local_info_and_refuses_redirect(self):
        with patch.object(check.http.client, "HTTPConnection") as connection:
            client = connection.return_value
            response = client.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps({"api_version": 1, "wake_words": [{"id": "hey_belle"}]}).encode()
            self.assertIs(check.model_available(), True)
            connection.assert_called_once_with("127.0.0.1", 10900, timeout=1)
            client.request.assert_called_once_with("GET", "/info")
            response.read.assert_called_once_with(16385)
            client.close.assert_called_once()
            response.read.return_value = b'{"api_version":1,"wake_words":[]}'
            self.assertIs(check.model_available(), False)
            for bad in [b"{}", b"x" * 16385, b'{"api_version":2}', b"[]", b"html",
                        b'{"api_version":true,"wake_words":[{"id":"hey_belle"}]}']:
                response.read.return_value = bad
                self.assertIsNone(check.model_available())
            response.status = 302
            self.assertIsNone(check.model_available())
            client.request.side_effect = TimeoutError()
            self.assertIsNone(check.model_available())

    def test_opt_in_verdict_without_sensitive_data_or_audio(self):
        self.assertIsNone(self.live.begin(self.start, self.verifier))
        self.live.start()
        self.assertIsNone(self.live.begin(SimpleNamespace(wake_word_phrase="other"), self.verifier))
        audio = Mock()
        for allowed, reason, output in [
            (True, None, Accepted), (False, "confusable", Rejected),
            (True, "overturned_prefix", Accepted), (True, "error", Accepted),
            (True, "timeout", Accepted), (True, "no_more_audio", Accepted),
            (True, "future-reason", Accepted), (True, None, Rejected),
            (True, None, None),
        ]:
            attempt = self.live.begin(self.start, self.verifier)
            attempt.heard(None, "private-room")
            attempt.verdict = SimpleNamespace(accepted=allowed, reason=reason, detail={"log": "private-room"})
            if output:
                attempt.answered(output())
            self.live.keep(attempt, audio)
        self.assertEqual([], audio.mock_calls)
        self.assertEqual({k:v for k,v in self.live.counts.items() if k != "longest"},
                         dict(accepted=2, rejected=1, unchecked=4, other=1, interrupted=1))
        self.assertNotIn("private-room", repr(vars(attempt)))
        with patch.object(check, "model_available", return_value=True):
            page = self.live.panel("token")
            self.assertIn("Verified 2", page)
            self.assertNotIn("private-room", page)

    def test_clear_expiry_and_race_across_two_checks(self):
        self.live.start()
        old = self.live.begin(self.start, self.verifier)
        self.live.clear()
        self.assertFalse(self.live.counts)
        self.live.start()
        self.live.clear(old.generation)
        self.live.keep(old, None)
        self.assertEqual(0, sum(self.live.counts.values()))
        with patch.object(check.time, "monotonic", return_value=self.live.expires):
            self.assertIsNone(self.live.begin(self.start, self.verifier))
        self.live.timer.function(*self.live.timer.args)
        self.assertFalse(self.live.counts)

    def test_installer_ingress_nonce_and_no_reinstallation(self):
        class LocalIngress(installer.Handler):
            wake_check = self.live

            def handle(self):
                self.client_address = ("172.30.32.2", self.client_address[1])
                super().handle()

        with patch.object(check, "model_available", return_value=True), patch.object(installer, "install") as install:
            with HTTPServer(("127.0.0.1", 0), LocalIngress) as server:
                worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
                worker.start()
                try:
                    def request(operation=None, nonce=installer.NONCE):
                        conn = HTTPConnection(*server.server_address, timeout=2)
                        try:
                            if operation:
                                conn.request("POST", "/", urlencode(dict(operation=operation, nonce=nonce)))
                            else:
                                conn.request("GET", "/")
                            response = conn.getresponse()
                            self.assertEqual("no-store", response.getheader("Cache-Control"))
                            return response.status, response.read()
                        finally:
                            conn.close()

                    self.assertIn(b"Start two-minute check", request()[1])
                    self.assertEqual(403, request("begin_check", "bad")[0])
                    self.assertFalse(self.live.counts)
                    self.assertEqual(303, request("begin_check")[0])
                    self.assertIn(b"End and clear", request()[1])
                    self.assertEqual(303, request("clear_check")[0])
                    self.assertFalse(self.live.counts)
                    install.assert_not_called()
                finally:
                    server.shutdown()
                    worker.join()


# The pinned service is installed in the app image. The normal workstation
# tests have no dependency on the app's native voice libraries.
IMAGE = Path("/usr/src/voice")
if (IMAGE / "voice/server.py").is_file():
    sys.path.insert(0, str(IMAGE))


@unittest.skipUnless(importlib.util.find_spec("voice"), "requires the Voice Support image or its tagged sources")
class PinnedService(unittest.IsolatedAsyncioTestCase):
    async def test_event_loop_health_info_and_real_run_observer(self):
        from aiohttp.test_utils import TestClient, TestServer
        from voice.protocol import WakeWordEnd, WakeWordRejected, WakeWordInfo
        from voice.server import build_app
        from voice.verify import Verifier, Verdict

        class Synthetic(Verifier):
            verdict = Verdict(accepted=True)

            @property
            def wake_words(self):
                return [WakeWordInfo("hey_belle", "hey belle")]

            async def verify(self, request, pcm, final):
                return self.verdict

        live = check.WakeCheck(WakeWordEnd, WakeWordRejected)
        self.addAsyncCleanup(live.stop)
        observer = live.observer(None, about=lambda: {}, config_files=[])
        await asyncio.to_thread(observer.load)
        verifier = Synthetic()
        app = build_app(verifier, "voice", "0.3.1", wake_debug=observer)
        async with TestClient(TestServer(app)) as client:
            self.assertEqual(200, (await client.get("/health")).status)
            info = await (await client.get("/info")).json()
            self.assertEqual("hey_belle", info["wake_words"][0]["id"])
            live.start()
            for allowed, reason in [(True, None), (False, "last"), (True, "timeout")]:
                verifier.verdict = Verdict(accepted=allowed, reason=reason)
                async with asyncio.timeout(4):
                    async with client.ws_connect("/run") as ws:
                        await ws.send_json({"type":"run-start", "satellite_id":"test-mic",
                                            "wake_word_phrase":"Hey Belle", "wake_word_audio_ms":1500})
                        await ws.send_bytes(bytes(48000))
                        await ws.send_json({"type":"audio-end"})
                        self.assertEqual("wake-word-end" if allowed else "wake-word-rejected",
                                         (await ws.receive_json())["type"])
                # Separate utterances from the multi-mic arbitration window.
                await asyncio.sleep(0.6)
            self.assertEqual(1, live.counts["accepted"])
            self.assertEqual(1, live.counts["rejected"])
            self.assertEqual(1, live.counts["unchecked"])
