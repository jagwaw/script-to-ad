"""End-to-end: renders a real (short) video with the offline voice."""
import json
import shutil
from pathlib import Path

import pytest

from adpipe.ffmpeg import probe_video
from adpipe.pipeline import Settings, render_batch

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


def _script(tmp_path, **over):
    data = {
        "id": "e2e-test",
        "approved": True,
        "scenes": [{"voiceover": "This is a short test ad that checks the whole pipeline from script to finished video.", "headline": "Test ad"}],
        "cta": "Learn more today",
    }
    data.update(over)
    p = tmp_path / f"{data['id']}.yaml"
    import yaml
    p.write_text(yaml.safe_dump(data))
    return p


def test_render_skip_and_reject(tmp_path):
    out = tmp_path / "out"
    s = Settings(root=ROOT, out_dir=out)
    good = _script(tmp_path)
    bad = _script(tmp_path, id="e2e-bad", approved=False)

    results = {r.id: r for r in render_batch([good, bad], s)}
    assert results["e2e-test"].status == "rendered", results["e2e-test"].issues
    assert results["e2e-bad"].status == "rejected"
    assert not (out / "e2e-bad.mp4").exists()

    info = probe_video(out / "e2e-test.mp4")
    v = next(x for x in info["streams"] if x["codec_type"] == "video")
    assert (v["width"], v["height"]) == (1080, 1920)
    assert any(x["codec_type"] == "audio" for x in info["streams"])
    assert json.loads((out / "e2e-test.json").read_text())["status"] == "rendered"

    # unchanged script -> skipped
    again = render_batch([good], s)[0]
    assert again.status == "skipped"


def test_bad_scripts_do_not_stop_the_batch(tmp_path):
    out = tmp_path / "out"
    s = Settings(root=ROOT, out_dir=out, workers=2)
    good = _script(tmp_path, id="still-renders")
    bad_id = _script(tmp_path, id="Bad ID")
    missing = _script(tmp_path, id="missing-img",
                      scenes=[{"voiceover": "x " * 12, "image": "assets/images/nope.jpg"}])
    unknown = _script(tmp_path, id="unknown-brand", brand="no-such-brand")
    broken = tmp_path / "broken.yaml"
    broken.write_text("id: broken\nscenes: [\n  - oops\n")

    results = {r.id: r for r in render_batch([good, bad_id, missing, unknown, broken], s)}
    assert results["still-renders"].status == "rendered"
    for k in ("missing-img", "unknown-brand", "broken"):
        assert results[k].status == "rejected", results[k]
    assert any("File not found" in i for i in results["missing-img"].issues)
    assert any("line" in i for i in results["broken"].issues)
    assert not list(out.glob(".*partial*"))
