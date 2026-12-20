import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

import burmese
from controls import Config
from providers import Profile, Provider, Problem, RATE, wav_bytes
from recorder import Session


class BurmeseTests(unittest.TestCase):
    def test_ctc_repeated_and_blank(self):
        self.assertEqual(burmese.decode([0, 2, 2, 0, 2, 0, 1, 3]),"ကကကက္က")
        self.assertEqual(burmese.decode([0, 0, 1]),"")
        with self.assertRaises(Problem):
            burmese.decode([999999])

    def test_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"profile.json"
            path.write_text(json.dumps({"source":"my","speech":"Whisper","enabled":False,
                "speech_Whisper":{"name":"Whisper","auth":"None","url":"",
                                  "model":"/example/engine/ggml-base-q5_1.bin"}}))
            with patch("controls.CONFIG",path):
                cfg = Config()
                self.assertEqual(cfg.profile("speech").name,burmese.NAME)
                self.assertFalse(cfg.data["enabled"])
                cfg.select_local_language("en")
                self.assertEqual(cfg.profile("speech").name,"Whisper")
                cfg.data["speech"]="Groq"
                cfg.select_local_language("my")
                self.assertEqual(cfg.profile("speech").name,"Groq")

    def test_no_cloud_or_whisper(self):
        with patch("requests.Session.request",side_effect=AssertionError), patch("providers.whisper",side_effect=AssertionError):
            provider = Provider(Profile.default(burmese.NAME,"speech"))
            self.assertTrue(provider.profile.local)
            result, language = provider.transcribe(wav_bytes(bytes(RATE*2)), "my")
            self.assertEqual(language, "my")
            self.assertIsInstance(result,str)

    def test_415_retries_clip_once_locally_then_stays_local(self):
        response=requests.Response()
        response.status_code=415
        done=threading.Event()
        events=[]
        def notify(event,value):
            events.append((event,value))
            if event=="finished":
                done.set()
        with tempfile.TemporaryDirectory() as tmp, \
                patch("requests.Session.request",return_value=response) as http, \
                patch("burmese.transcribe",return_value=("မင်္ဂလာပါ","my")) as decode:
            p=Profile("Custom","http://127.0.0.1:1234/v1","local-llm","None")
            session=Session(tmp,"Burmese",Provider(p),"my",notify)
            for i in range(2):
                session.feed(b"\x00\x04"*RATE)
                session.pause()
            session.stop()
            self.assertTrue(done.wait(6))
            self.assertEqual(http.call_count,1)
            self.assertEqual(decode.call_count,2)
            self.assertIn(("fallback",burmese.NAME),events)
            for path in (session.txt, session.srt):
                self.assertEqual(path.read_text().count("မင်္ဂလာပါ"),2)

    def test_remote_audio_rejection_is_explicit(self):
        r=requests.Response()
        r.status_code=415
        with patch("requests.Session.request",return_value=r):
            p=Profile("Custom","https://example.org/v1","audio","None")
            with self.assertRaisesRegex(Problem,"WAV uploads"):
                Provider(p).transcribe(b"", "my")


if __name__ == "__main__":
    unittest.main()
