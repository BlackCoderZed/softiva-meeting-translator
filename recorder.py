"""Linux audio, incremental WAV recording and asynchronous caption processing."""
import math
import queue
import threading
import wave
from array import array
from datetime import datetime
from pathlib import Path

import gi
gi.require_version("Gst", "1.0")
gi.require_version("GstApp", "1.0")
from gi.repository import Gst, GstApp
import burmese
from providers import RATE, Problem, Profile, Provider, LocalAudioRejected, wav_bytes

Gst.init(None)
BLOCK = RATE // 10
CAPS = "audio/x-raw,format=S16LE,channels=1,rate=16000,layout=interleaved"


def devices():
    provider = Gst.DeviceProviderFactory.get_by_name("pulsedeviceprovider")
    if not provider:
        raise Problem("Install gstreamer1.0-pulseaudio and restart softiva-meeting-translator.")
    outputs, mics = {}, {}
    for d in provider.get_devices() or []:
        if d.get_device_class() == "Audio/Source":
            device = d.create_element(None).get_property("device")
            if device:
                if device.endswith(".monitor"):
                    outputs[device] = d.get_display_name().removeprefix("Monitor of ")
                else:
                    mics[device] = d.get_display_name()
    return outputs, mics


def capture_pipeline(sources, synthetic=False):
    if not sources:
        raise Problem("Choose a speaker output or microphone first.")
    description = ("audiomixer name=mix output-buffer-duration=100000000 ! " + CAPS +
                   " ! appsink name=audio emit-signals=true sync=false max-buffers=10 ")
    for idx in range(len(sources)):
        source = ("audiotestsrc is-live=true wave=sine volume=0.1" if synthetic else
                  "pulsesrc client-name=softiva-meeting-translator")
        description += (f"{source} name=input{idx} ! queue ! audioconvert ! audioresample ! "
                        + CAPS + " ! mix. ")
    pipeline = Gst.parse_launch(description)
    if not synthetic:
        for idx, device in enumerate(sources):
            pipeline.get_by_name(f"input{idx}").set_property("device", device)
    return pipeline


def timestamp(seconds):
    seconds = int(seconds)
    return f"{seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}"


def subtime(samples):
    return f"{timestamp(samples/RATE)},{(samples%RATE)*1000//RATE:03}"


class Session:
    """The audio thread only stores PCM. Queued jobs reference ranges on disk."""
    def __init__(self, folder, title, speech, source, notify):
        now = datetime.now()
        self.path = Path(folder) / now.strftime("%Y-%m-%d_%H-%M-%S_%f")
        self.path.mkdir(mode=0o700, parents=True)
        self.notify, self.speech, self.source = notify, speech, source
        self.target = None
        self.lock = threading.Lock()
        self.jobs = queue.Queue()
        self.frames = self.start = self.voiced = self.trailing = self.number = 0
        self.level = 0
        self.error = None
        self.cancel = threading.Event()
        self.pipe = None
        self.stopped = False
        self.wav = self.path / "meeting.wav"
        self.txt = self.path / "transcript.txt"
        self.srt = self.path / "captions.srt"
        self.txt.write_text(f"{title}\n{now:%Y-%m-%d  %H:%M}\n\n", encoding="utf-8")
        self.srt.touch()
        self.audio = wave.open(str(self.wav), "wb")
        self.audio.setparams((1, 2, RATE, 0, "NONE", ""))
        self.audio.writeframes(b"")
        threading.Thread(target=self._process, daemon=True).start()

    def set_translation(self, provider=None, target=None):
        with self.lock:
            # Split at the switch. Old or disabled segments cannot be sent later.
            self._cut()
            self.target = (provider, target) if provider else None

    def resume(self, sources, synthetic=False):
        self.pipe = capture_pipeline(sources, synthetic)
        self.pipe.get_by_name("audio").connect("new-sample", self._sample)
        if self.pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            raise Problem("Cannot start audio. Refresh devices and try again.")

    def check_audio(self):
        if self.error:
            raise Problem(self.error)
        if self.pipe:
            msg = self.pipe.get_bus().pop_filtered(Gst.MessageType.ERROR | Gst.MessageType.EOS)
            if msg:
                raise Problem("Audio input disconnected. Check devices before starting again.")

    def pause(self):
        if self.pipe:
            self.pipe.set_state(Gst.State.NULL)
            self.pipe = None
        with self.lock:
            self.level = 0
            self._cut()

    def stop(self):
        if self.stopped:
            return
        self.stopped = True
        self.pause()
        try:
            self.audio.close()
        finally:
            self.jobs.put(None)

    def _sample(self, sink):
        buf = sink.emit("pull-sample").get_buffer()
        try:
            self.feed(buf.extract_dup(0, buf.get_size()))
            return Gst.FlowReturn.OK
        except Problem as exc:
            self.error = str(exc)
            return Gst.FlowReturn.ERROR
        except (OSError, ValueError, wave.Error, OverflowError):
            self.error = "Audio write failed. Check disk space and folder permissions."
            return Gst.FlowReturn.ERROR

    def feed(self, data):
        samples = array("h", data)
        if not samples:
            return
        rms = math.sqrt(sum(x*x for x in samples)/len(samples))
        with self.lock:
            if self.frames + len(samples) > RATE * 36 * 3600:
                raise Problem("WAV size limit reached. Start another recording.")
            self.audio.writeframes(data)
            self.frames += len(samples)
            self.level = min(1, (rms/6000)**0.55)
            if rms >= 85:
                self.voiced += len(samples)
                self.trailing = 0
            else:
                self.trailing += len(samples)
            length = self.frames - self.start
            if not self.voiced:
                self.start = max(self.start, self.frames - 2*BLOCK)
            elif length >= 7*RATE or (length >= 2*RATE and self.trailing >= 5*BLOCK):
                self._cut()

    def _cut(self):
        if self.voiced >= BLOCK:
            self.jobs.put((self.start, self.frames, self.target))
        self.start = self.frames
        self.voiced = self.trailing = 0

    def _process(self):
        try:
            while (job := self.jobs.get()) is not None:
                if self.cancel.is_set():
                    break
                try:
                    self._caption(*job)
                except Problem as exc:
                    self.notify("warning", str(exc))
                except Exception as exc:
                    self.notify("warning", f"Caption error ({type(exc).__name__}). Check audio and settings.")
        finally:
            self.notify("finished", self.path)

    def _caption(self, start, end, mode):
        with wave.open(str(self.wav), "rb") as recording:
            recording.setpos(start)
            data = recording.readframes(end-start)
        audio = wav_bytes(data.ljust(RATE*2, b"\0"))
        try:
            text, lang = self.speech.transcribe(audio, self.source)
        except LocalAudioRejected:
            name = burmese.NAME if self.source == "my" else "Whisper"
            self.speech = Provider(Profile.default(name, "speech"))
            self.notify("fallback", name)
            text, lang = self.speech.transcribe(audio, self.source)
        text = " ".join(text.split())
        if not text:
            return
        at = timestamp(start/RATE)
        self.number += 1
        self.notify("original", (at, text))
        with self.txt.open("a", encoding="utf-8") as f:
            f.write(f"[{at}] {text}\n")
        translated = ""
        if mode is not None and self.target is mode and not self.cancel.is_set():
            provider, target = mode
            if target != lang:
                try:
                    value = provider.translate(audio, text, lang, target)
                    if self.target is mode:
                        translated = " ".join(value.split())
                except Problem as exc:
                    self.notify("warning", str(exc))
        if translated:
            self.notify("translation", translated)
            with self.txt.open("a", encoding="utf-8") as f:
                f.write(f"  {translated}\n")
        with self.srt.open("a", encoding="utf-8") as f:
            f.write(f"{self.number}\n{subtime(start)} --> {subtime(end)}\n{text}\n")
            f.write((translated + "\n" if translated else "") + "\n")
