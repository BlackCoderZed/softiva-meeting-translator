"""Offline checks. Neither system audio nor microphone is opened."""
import json
import os
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import requests

from providers import Provider, Problem, Profile, wav_bytes, RATE
from recorder import Session, BLOCK, capture_pipeline
from controls import Config


class FakeAI:
    def __init__(self):
        self.translations = []
        self.lang = "es"

    def transcribe(self, audio, language):
        assert audio.startswith(b"RIFF")
        return "Buenos días.", self.lang

    def translate(self, audio, text, lang, target):
        self.translations.append(target)
        return "Good morning."


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.done = threading.Event()
        self.translated = threading.Event()
        self.events = []
        self.ai = FakeAI()
        self.session = Session(self.tmp.name, "Testing", self.ai, "es", self.notify)

    def notify(self, event, value):
        self.events.append((event,value))
        if event == "finished":
            self.done.set()
        if event == "translation":
            self.translated.set()

    def tearDown(self):
        self.session.stop()
        self.assertTrue(self.done.wait(5))
        self.tmp.cleanup()

    def talk(self):
        for _ in range(20):
            self.session.feed(b"\x00\x07"*BLOCK)
        for _ in range(5):
            self.session.feed(bytes(BLOCK*2))

    def test_live_switch_and_files(self):
        self.talk()
        self.session.set_translation(self.ai,"en")
        self.talk()
        self.assertTrue(self.translated.wait(3))
        self.session.set_translation()
        self.talk()
        self.session.stop()
        self.assertTrue(self.done.wait(3))
        self.assertEqual(self.ai.translations, ["en"])
        self.assertEqual(self.session.txt.read_text().count("Buenos días."),3)
        self.assertEqual(self.session.srt.read_text().count("Good morning."),1)
        self.assertIn("00:00:02,500 --> 00:00:04,800",self.session.srt.read_text())
        with wave.open(str(self.session.wav),"rb") as recording:
            self.assertEqual(recording.getnframes(),75*BLOCK)

    def test_continuous_speech_starts_translation_at_three_seconds(self):
        self.session.set_translation(self.ai, "en")
        for _ in range(30):
            self.session.feed(b"\x00\x07"*BLOCK)
        self.assertTrue(self.translated.wait(3))
        self.assertEqual(self.events[-1], ("translation", (1, "Good morning.")))

    def test_short_pause_and_gap_near_clip_limit(self):
        for speech, pause in [(9, 3), (25, 1)]:
            for _ in range(speech):
                self.session.feed(b"\x00\x07"*BLOCK)
            for _ in range(pause):
                self.session.feed(bytes(2*BLOCK))
            self.assertEqual(self.session.start, self.session.frames)
        self.session.stop()
        self.assertTrue(self.done.wait(3))
        self.assertIn("00:00:01,200 --> 00:00:03,800", self.session.srt.read_text())

    def test_backlog_extends_clips_without_losing_audio(self):
        hold = threading.Event()
        started = threading.Event()

        def transcribe(*_):
            started.set()
            hold.wait(5)
            return "Hola", "es"

        self.ai.transcribe = transcribe
        try:
            self.session.feed(b"\x00\x07" * (3 * RATE))
            self.assertTrue(started.wait(3))
            for _ in range(90):
                self.session.feed(b"\x00\x07" * BLOCK)
            self.assertEqual(self.session.start, 9 * RATE)
            for _ in range(40):
                self.session.feed(b"\x00\x07" * BLOCK)
            self.assertEqual(self.session.start, 16 * RATE)
        finally:
            hold.set()
        self.session.stop()
        self.assertTrue(self.done.wait(3))
        self.assertIn("00:00:09,000 --> 00:00:16,000", self.session.srt.read_text())

    def test_slow_first_translation_does_not_block_next_caption(self):
        hold = threading.Event()

        def translate(audio, text, lang, target):
            if text == "Uno":
                hold.wait(5)
                return "One"
            return "Two"

        words = iter(["Uno", "Dos"])
        self.ai.transcribe = lambda *_: (next(words), "es")
        self.ai.translate = translate
        self.session.set_translation(self.ai, "en")
        try:
            self.talk()
            self.talk()
            self.session.stop()
            self.assertTrue(self.translated.wait(3))
            self.assertEqual(self.events[-1], ("translation", (2, "Two")))
            self.assertFalse(self.done.is_set())
        finally:
            hold.set()
        self.assertTrue(self.done.wait(3))
        self.assertEqual(self.events[-2], ("translation", (1, "One")))
        for path in (self.session.txt, self.session.srt):
            saved = path.read_text().split()
            self.assertLess(saved.index("Uno"), saved.index("One"))
            self.assertLess(saved.index("One"), saved.index("Dos"))
            self.assertLess(saved.index("Dos"), saved.index("Two"))

    def test_switch_suppresses_inflight_and_pending_translations(self):
        hold = threading.Event()
        two_active = threading.Event()
        originals = threading.Event()
        calls = []

        def translate(audio, text, lang, target):
            calls.append(target)
            if len(calls) == 2:
                two_active.set()
            hold.wait(5)
            return "Stale"

        def notify(event, payload):
            self.notify(event, payload)
            if event == "original" and self.session.number == 3:
                originals.set()

        self.session.notify = notify
        self.ai.translate = translate
        self.session.set_translation(self.ai, "en")
        try:
            for _ in range(3):
                self.talk()
                self.session.pause()
            self.assertTrue(two_active.wait(3))
            self.assertTrue(originals.wait(3))
            self.session.set_translation()
        finally:
            hold.set()
        self.session.stop()
        self.assertTrue(self.done.wait(3))
        self.assertEqual(calls, ["en", "en"])
        self.assertFalse(self.translated.is_set())
        self.assertNotIn("Stale", self.session.txt.read_text())
        self.assertEqual(self.session.srt.read_text().count("Buenos días."), 3)

    def test_translation_error_keeps_original_and_later_captions(self):
        self.session.set_translation(self.ai, "en")
        with patch.object(self.ai, "translate", side_effect=[Problem("Offline"), "Hi"]):
            self.talk()
            self.talk()
            self.session.stop()
            self.assertTrue(self.done.wait(3))
        self.assertIn(("warning", "Offline"), self.events)
        self.assertEqual(self.session.srt.read_text().count("Buenos días."), 2)
        self.assertIn("Hi", self.session.srt.read_text())

    def test_disabling_suppresses_queued_translation(self):
        hold = threading.Event()
        with patch.object(self.ai,"transcribe",side_effect=lambda *_: (hold.wait(3) and "Hola","es")):
            self.session.set_translation(self.ai,"en")
            self.talk()
            self.session.set_translation()
            hold.set()
            self.session.stop()
            self.assertTrue(self.done.wait(3))
        self.assertEqual(self.ai.translations,[])
        self.assertIn("Hola",self.session.txt.read_text())

    def test_synthetic_mix_pause_resume(self):
        for inputs in (["first","second"],["first"]):
            self.session.resume(inputs,synthetic=True)
            time.sleep(.55)
            self.session.check_audio()
            self.session.pause()
            paused = self.session.frames
            self.assertGreater(paused,0)
            time.sleep(.15)
            self.assertEqual(self.session.frames,paused)
        self.assertGreater(self.session.frames,6*BLOCK)

    def test_input_routing_without_opening_devices(self):
        inputs = ["abc.monitor", "xyz"]
        pipeline = capture_pipeline(inputs)
        for i,name in enumerate(inputs):
            self.assertEqual(pipeline.get_by_name(f"input{i}").get_property("device"),name)

    def test_silence(self):
        for _ in range(90):
            self.session.feed(bytes(2*BLOCK))
        self.session.stop()
        self.assertTrue(self.done.wait(3))
        self.assertEqual(self.session.srt.read_text(),"")


class ProviderTests(unittest.TestCase):
    def test_whisper_context_scales_with_clip_length(self):
        contexts = []

        def run(args, **kwargs):
            contexts.append(int(args[args.index("-ac") + 1]))
            output = args[args.index("-of") + 1].with_suffix(".json")
            output.write_text(json.dumps({"result": {"language": "es"}, "transcription": []}))

        with patch("providers.subprocess.run", side_effect=run):
            provider = Provider(Profile.default("Whisper", "speech"))
            for seconds in (1, 3, 7):
                provider.transcribe(wav_bytes(bytes(seconds * RATE * 2)), "auto")
        self.assertEqual(contexts, [192, 192, 384])

    def test_transport(self):
        def send(session, req, **kwargs):
            self.assertFalse(kwargs["allow_redirects"])
            self.assertEqual(req.headers.get("Authorization"),"Bearer session-key")
            if req.url.endswith("/audio/transcriptions"):
                self.assertIn(b"RIFF",req.body)
                self.assertIn(b'form-data; name="file"',req.body)
                payload = {"text":"Hola"}
            elif req.url.endswith("/chat/completions"):
                self.assertEqual(json.loads(req.body)["messages"][-1]["content"],"Hola")
                self.assertNotIn(b"RIFF",req.body)
                payload = {"choices":[{"message":{"content":"Hi"}}]}
            else:
                self.assertTrue(req.url.endswith("/models"))
                payload = {"data":[{"id":"llm"}]}
            res = requests.Response()
            res.status_code = 200
            res._content = json.dumps(payload).encode()
            return res
        with patch.object(requests.Session,"send",send):
            for name in ("OpenAI","Groq","LM Studio","Ollama","Custom"):
                p = Profile.default(name,"translation")
                adapter = Provider(Profile(name,p.url,"llm","Bearer"),"session-key")
                self.assertEqual(adapter.models(),["llm"])
                self.assertEqual(adapter.translate(b"","Hola","es","en"),"Hi")
                if name in ("OpenAI","Groq","Custom"):
                    self.assertEqual(adapter.transcribe(wav_bytes(bytes(RATE*2)),"es"),("Hola","es"))

    def test_auth_and_scoping(self):
        with patch.dict(os.environ,{"OPENAI_API_KEY":"testenv"}):
            p=Provider(Profile.default("OpenAI","speech"))
            self.assertEqual(p.headers["Authorization"],"Bearer testenv")
            with self.assertRaises(Problem):
                Provider(Profile("Custom","https://example.com/v1","model","Bearer"))
            for name in ("X-API-Key","api-key"):
                a=Provider(Profile("Custom","http://localhost:8765/v1","model",name),"example")
                self.assertEqual(a.headers,{name:"example"})
        with self.assertRaises(Problem):
            Provider(Profile("Custom","http://example.com/v1","model","None"))

    def test_preferences_do_not_store_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            file=Path(tmp)/"prefs.json"
            with patch("controls.CONFIG",file):
                cfg = Config()
                cfg.keys[("OpenAI","https://api.openai.com/v1","Bearer")]="do-not-save"
                cfg.data.update(enabled=False)
                cfg.save()
                self.assertNotIn("do-not-save",file.read_text())
                self.assertFalse(Config().data["enabled"])


if __name__ == "__main__":
    unittest.main()
