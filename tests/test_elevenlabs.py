"""ElevenLabs provider against a local fake server that answers in the API's format.

This proves the request, decoding, timing and caption path end to end without a
real key. It cannot prove ElevenLabs itself is reachable: run one real render
with ELEVENLABS_API_KEY set before relying on it.
"""
import base64
import json
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from adpipe import tts as tts_mod
from adpipe.pipeline import Settings, render_batch

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


def _fake_mp3(text: str) -> bytes:
    """Make a real MP3 of roughly the right length using the offline voice."""
    return subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"flite=text='{text}':voice=rms",
         "-f", "mp3", "-"], capture_output=True, check=True).stdout


class FakeElevenLabs(BaseHTTPRequestHandler):
    calls: list = []

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeElevenLabs.calls.append({"path": self.path, "key": self.headers.get("xi-api-key"), **body})
        text = body["text"]
        chars = list(text)
        step = 0.06
        resp = {
            "audio_base64": base64.b64encode(_fake_mp3(text.replace("'", ""))).decode(),
            "alignment": {
                "characters": chars,
                "character_start_times_seconds": [i * step for i in range(len(chars))],
                "character_end_times_seconds": [(i + 1) * step for i in range(len(chars))],
            },
        }
        data = json.dumps(resp).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture
def fake_server(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), FakeElevenLabs)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(tts_mod.ElevenLabsTTS, "URL",
                        f"http://127.0.0.1:{srv.server_port}/v1/text-to-speech/{{voice}}/with-timestamps")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-key")
    monkeypatch.setenv("ELEVENLABS_VOICE_ID", "voice123")
    FakeElevenLabs.calls = []
    yield
    srv.shutdown()


def test_render_with_elevenlabs(tmp_path, fake_server):
    import yaml
    p = tmp_path / "el.yaml"
    p.write_text(yaml.safe_dump({
        "id": "el-test", "approved": True, "voice": "voice123",
        "scenes": [{"voiceover": "Only ₱500 for a full week of coffee."},
                   {"voiceover": "Order today and pick it up on the way."}],
        "cta": "Get the app",
    }))
    r = render_batch([p], Settings(root=ROOT, out_dir=tmp_path / "out", tts="elevenlabs"))[0]
    assert r.status == "rendered", r.issues
    assert len(FakeElevenLabs.calls) == 3  # two scenes + CTA
    first = FakeElevenLabs.calls[0]
    assert first["key"] == "test-key" and "/voice123/" in first["path"]
    assert first["text"] == "Only 500 pesos for a full week of coffee."
    assert json.loads((tmp_path / "out" / "el-test.json").read_text())["tts"] == "elevenlabs"


def test_missing_key_is_reported(tmp_path, monkeypatch):
    import yaml
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    p = tmp_path / "k.yaml"
    p.write_text(yaml.safe_dump({"id": "no-key", "approved": True, "cta": "Go",
                                 "scenes": [{"voiceover": "word " * 15}]}))
    r = render_batch([p], Settings(root=ROOT, out_dir=tmp_path / "out", tts="elevenlabs"))[0]
    assert r.status == "failed" and "ELEVENLABS_API_KEY" in r.issues[0]


def test_brand_flite_voice_falls_back_to_env_voice_id(tmp_path, fake_server):
    """Brands say voice: slt (offline voice); with ElevenLabs that must use ELEVENLABS_VOICE_ID."""
    import yaml
    p = tmp_path / "b.yaml"
    p.write_text(yaml.safe_dump({"id": "brand-voice", "approved": True, "brand": "default",
                                 "cta": "Learn more",
                                 "scenes": [{"voiceover": "This uses the brand voice, which is set to slt."}]}))
    r = render_batch([p], Settings(root=ROOT, out_dir=tmp_path / "out", tts="elevenlabs"))[0]
    assert r.status == "rendered", r.issues
    assert all("/voice123/" in c["path"] for c in FakeElevenLabs.calls)


def test_auth_error_shows_elevenlabs_reason(tmp_path, monkeypatch):
    import yaml

    class Reject(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            body = json.dumps({"detail": {"status": "invalid_api_key", "message": "Invalid API key"}}).encode()
            self.send_response(401)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Reject)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(tts_mod.ElevenLabsTTS, "URL",
                        f"http://127.0.0.1:{srv.server_port}/v1/text-to-speech/{{voice}}/with-timestamps")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "wrong")
    monkeypatch.setenv("ELEVENLABS_VOICE_ID", "v1")
    p = tmp_path / "a.yaml"
    p.write_text(yaml.safe_dump({"id": "auth", "approved": True, "cta": "Go",
                                 "scenes": [{"voiceover": "word " * 15}]}))
    r = render_batch([p], Settings(root=ROOT, out_dir=tmp_path / "out", tts="elevenlabs"))[0]
    srv.shutdown()
    assert r.status == "failed"
    assert "ElevenLabs HTTP 401" in r.issues[0] and "Invalid API key" in r.issues[0]
