"""Offline speech recognition for Burmese using the freococo Conformer CTC model."""
import io
import json
import subprocess
import wave
from functools import lru_cache
from pathlib import Path

from cli_translation import Problem

NAME = "Burmese ASR"
DIR = Path(__file__).resolve().parent / "engine" / "burmese"
RUNNER = DIR / "recognize"
MODEL = DIR / "freococo.onnx"


@lru_cache(maxsize=1)
def vocabulary():
    try:
        tokens = json.loads((DIR / "vocab.json").read_text(encoding="utf-8"))
        if tokens["<blank>"] != 0 or tokens["<unk>"] != 1:
            raise ValueError
        return {idx: syllable for syllable, idx in tokens.items()}
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise Problem("Burmese vocabulary unavailable. Reinstall the Burmese model.") from exc


def decode(ids):
    tokens = vocabulary()
    result = []
    prev = None
    for i in ids:
        if i not in tokens:
            raise Problem("Burmese model output does not match its vocabulary.")
        if i != prev and i > 1:
            result.append(tokens[i])
        prev = i
    # A CTC token is usually a single syllable, not a complete word.
    return "".join(result)


@lru_cache(maxsize=1)
def check():
    vocabulary()
    if not MODEL.is_file() or not RUNNER.is_file():
        raise Problem("Burmese model or runner missing. Run install.sh again.")
    try:
        subprocess.run([RUNNER, "--check"], check=True, timeout=8, capture_output=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Problem("Burmese ASR requires ONNX Runtime 1.20 or later. Run install.sh.") from exc


def transcribe(audio):
    check()
    try:
        with wave.open(io.BytesIO(audio), "rb") as wav:
            if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1,2,16000):
                raise Problem("Burmese ASR expects 16 kHz, mono, 16-bit audio.")
            pcm = wav.readframes(wav.getnframes())
        if len(pcm) < 16000:
            return "", "my"
        result = subprocess.run([RUNNER, MODEL], input=pcm, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, check=True, timeout=30)
        return decode(map(int, result.stdout.split())), "my"
    except (OSError, ValueError, EOFError, wave.Error, subprocess.SubprocessError) as exc:
        raise Problem("Burmese speech recognition failed. Check the local model and runtime.") from exc
