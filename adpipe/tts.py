"""Text-to-speech providers.

Every provider writes a 44.1 kHz mono WAV and may return word timings.
When a provider gives no timings, captions fall back to an estimate
(see captions.estimate_word_timings).

- flite: offline, free, robotic. Ships inside ffmpeg. Good for tests and drafts.
- elevenlabs: natural voices with real character-level timestamps, so captions
  line up exactly. Needs ELEVENLABS_API_KEY.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Protocol

from .ffmpeg import run_ffmpeg


_CURRENCY = {"₱": "pesos", "$": "dollars", "€": "euros", "£": "pounds", "¥": "yen"}


def speech_text(text: str) -> str:
    """What the narrator should actually say: symbols spelled out, emoji dropped.

    "₱2,000" -> "2,000 pesos", "50%" -> "50 percent", "&" -> "and".
    """
    import re
    import unicodedata

    def money(m):
        return f"{m.group(2)} {_CURRENCY[m.group(1)]}"

    t = re.sub(r"([₱$€£¥])\s?(\d[\d,]*(?:\.\d+)?)", money, text)
    t = re.sub(r"(\d)\s?%", r"\1 percent", t)
    t = t.replace("&", " and ").replace("…", ".").replace("—", ", ").replace("–", ", ")
    t = "".join(ch for ch in t if unicodedata.category(ch) not in ("So", "Cs", "Co")
                and ch not in "\ufe0f\u200d")
    t = re.sub(r"[{}\\]", " ", t)
    t = " ".join(t.split())
    return re.sub(r"\s+([,.!?;:])", r"\1", t)


@dataclass
class WordTiming:
    word: str
    start: float
    end: float


class TTSProvider(Protocol):
    name: str

    def synthesize(self, text: str, out_wav: Path, voice: Optional[str] = None) -> Optional[list[WordTiming]]:
        ...


FLITE_VOICES = {"slt", "rms", "awb", "kal", "kal16"}


class FliteTTS:
    """Offline voice built into ffmpeg (voices: slt, rms, awb, kal, kal16)."""

    name = "flite"

    def __init__(self, default_voice: str = "slt"):
        self.default_voice = default_voice

    def synthesize(self, text, out_wav, voice=None):
        voice = voice if voice in FLITE_VOICES else self.default_voice
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
            f.write(speech_text(text))
            txt = f.name
        try:
            # Pad 0.25s of silence at the end so scenes don't feel clipped.
            run_ffmpeg([
                "-f", "lavfi", "-i", f"flite=textfile={txt}:voice={voice}",
                "-af", "apad=pad_dur=0.25,aresample=44100",
                "-ac", "1", str(out_wav),
            ])
        finally:
            os.unlink(txt)
        return None


class ElevenLabsTTS:
    """ElevenLabs with-timestamps endpoint: audio + exact character timings."""

    name = "elevenlabs"
    URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice}/with-timestamps"

    def __init__(self, api_key: Optional[str] = None, default_voice: Optional[str] = None,
                 model_id: str = "eleven_multilingual_v2"):
        self.api_key = api_key or os.environ.get("ELEVENLABS_API_KEY")
        if not self.api_key:
            raise RuntimeError("ELEVENLABS_API_KEY is not set")
        self.default_voice = default_voice or os.environ.get("ELEVENLABS_VOICE_ID")
        self.model_id = model_id

    def synthesize(self, text, out_wav, voice=None):
        # Brand files name an offline flite voice by default; that's not an ElevenLabs id.
        if voice in FLITE_VOICES:
            voice = None
        voice_id = voice or self.default_voice
        if not voice_id:
            raise RuntimeError("No ElevenLabs voice id (set ELEVENLABS_VOICE_ID or script voice)")
        body = json.dumps({"text": speech_text(text), "model_id": self.model_id}).encode()
        req = urllib.request.Request(
            self.URL.format(voice=voice_id), data=body, method="POST",
            headers={"xi-api-key": self.api_key, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.load(resp)
        except urllib.error.HTTPError as e:
            raise RuntimeError(_elevenlabs_error(e)) from None

        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
            f.write(base64.b64decode(data["audio_base64"]))
            mp3 = f.name
        try:
            run_ffmpeg(["-i", mp3, "-af", "apad=pad_dur=0.25,aresample=44100", "-ac", "1", str(out_wav)])
        finally:
            os.unlink(mp3)
        return chars_to_words(data.get("alignment") or {})


def _elevenlabs_error(e) -> str:
    """Turn an ElevenLabs HTTP error into one line with their own reason."""
    detail = ""
    try:
        body = json.loads(e.read().decode("utf-8", "replace"))
        d = body.get("detail", body)
        if isinstance(d, dict):
            detail = d.get("message") or d.get("status") or json.dumps(d)
        else:
            detail = str(d)
    except Exception:  # noqa: BLE001
        pass
    hint = {
        401: "check ELEVENLABS_API_KEY is set in this terminal and the key has Text to Speech access",
        402: "out of credits or the plan doesn't allow this",
        404: "voice id not found; check ELEVENLABS_VOICE_ID",
        422: "the request was rejected; check the voice id and text",
        429: "rate limited; try again with fewer --workers",
    }.get(e.code, "")
    parts = [f"ElevenLabs HTTP {e.code}"]
    if detail:
        parts.append(detail[:300])
    if hint:
        parts.append(f"({hint})")
    return ": ".join(parts[:2]) + (" " + parts[2] if len(parts) > 2 else "")


def chars_to_words(alignment: dict) -> Optional[list[WordTiming]]:
    """Turn ElevenLabs character alignment into word timings."""
    chars = alignment.get("characters") or []
    starts = alignment.get("character_start_times_seconds") or []
    ends = alignment.get("character_end_times_seconds") or []
    if not chars or len(chars) != len(starts) or len(chars) != len(ends):
        return None
    words: list[WordTiming] = []
    buf, w_start, w_end = "", None, None
    for ch, s, e in zip(chars, starts, ends):
        if ch.isspace():
            if buf:
                words.append(WordTiming(buf, w_start, w_end))
            buf, w_start = "", None
            continue
        if w_start is None:
            w_start = s
        buf += ch
        w_end = e
    if buf:
        words.append(WordTiming(buf, w_start, w_end))
    return words


def get_provider(name: str, default_voice: str = "slt") -> TTSProvider:
    name = (name or "flite").lower()
    if name == "flite":
        return FliteTTS(default_voice)
    if name == "elevenlabs":
        return ElevenLabsTTS()
    raise ValueError(f"Unknown TTS provider: {name}")
