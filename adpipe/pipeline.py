"""Script -> video orchestration, single and batch."""
from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import yaml

from . import __version__
from .captions import build_ass, estimate_word_timings
from .compliance import check
from .ffmpeg import duration, probe_video, require_binaries, run_ffmpeg
from .models import AdScript, Brand, ComplianceRules, RenderResult
from .render import render_video
from .tts import WordTiming, get_provider
from .visuals import blank_overlay, end_card, scene_background, scene_overlay

log = logging.getLogger("adpipe")
END_PAD = 0.25  # silence the TTS step appends to each clip


def _code_hash() -> str:
    """Hash of this package's source, so a code change re-renders everything."""
    import hashlib
    h = hashlib.sha256()
    for f in sorted(Path(__file__).parent.glob("*.py")):
        h.update(f.read_bytes())
    return h.hexdigest()[:12]


def _asset_hash(*paths: Optional[Path]) -> str:
    """Size + mtime of referenced assets, so swapping an image or font re-renders."""
    parts = []
    for p in paths:
        if p and Path(p).exists():
            st = Path(p).stat()
            parts.append(f"{p}:{st.st_size}:{int(st.st_mtime)}")
    return "|".join(parts)


@dataclass
class Settings:
    root: Path
    out_dir: Path
    tts: str = "flite"
    workers: int = 1
    force: bool = False
    keep_work: bool = False

    def brand(self, name: str) -> Brand:
        path = self.root / "config" / "brands" / f"{name}.yaml"
        if not path.exists() and name != "default":
            raise ValueError(f'Unknown brand "{name}" (no config/brands/{name}.yaml)')
        data = yaml.safe_load(path.read_text()) if path.exists() else {}
        brand = Brand.model_validate(data or {})
        brand.font = str((self.root / brand.font).resolve())
        return brand

    def rules(self) -> ComplianceRules:
        path = self.root / "config" / "compliance.yaml"
        data = yaml.safe_load(path.read_text()) if path.exists() else {}
        return ComplianceRules.model_validate(data or {})


def _resolve_asset(script: AdScript, rel: Optional[str], root: Path) -> Optional[Path]:
    if not rel:
        return None
    for base in (script.source_path.parent if script.source_path else None, root):
        if base and (base / rel).exists():
            return (base / rel).resolve()
    raise FileNotFoundError(f"File not found: {rel}")


def _write_manifest(out_dir: Path, result: RenderResult, extra: dict | None = None) -> None:
    data = result.model_dump()
    if extra:
        data.update(extra)
    (out_dir / f"{result.id}.json").write_text(json.dumps(data, indent=2))


def _describe(e: Exception) -> str:
    """Short, human-readable reason for an invalid script."""
    from pydantic import ValidationError
    if isinstance(e, ValidationError):
        return "Invalid script: " + "; ".join(
            f"{'.'.join(str(x) for x in err['loc']) or 'file'}: {err['msg'].removeprefix('Value error, ')}" for err in e.errors()
        )
    if isinstance(e, yaml.MarkedYAMLError) and e.problem_mark is not None:
        mk = e.problem_mark
        return f"Invalid YAML at line {mk.line + 1}, column {mk.column + 1}: {e.problem}"
    if isinstance(e, yaml.YAMLError):
        return f"Invalid YAML: {str(e).splitlines()[0]}"
    return str(e)


def render_one(script_path: Path, s: Settings, threads: Optional[int] = None) -> RenderResult:
    """Never raises: every outcome comes back as a RenderResult."""
    t0 = time.time()
    try:
        script = AdScript.load(script_path)
        brand = s.brand(script.brand)
        rules = s.rules()
        images = [_resolve_asset(script, sc.image, s.root) for sc in script.scenes]
        music = _resolve_asset(script, script.music, s.root)
    except Exception as e:  # noqa: BLE001 - bad input must not stop the batch
        res = RenderResult(id=Path(script_path).stem, status="rejected", issues=[_describe(e)],
                           seconds_taken=round(time.time() - t0, 2))
        s.out_dir.mkdir(parents=True, exist_ok=True)
        _write_manifest(s.out_dir, res)
        return res
    fp = script.fingerprint(__version__, _code_hash(), s.tts, brand.model_dump_json(),
                            _asset_hash(Path(brand.font), *images, music))
    out_mp4 = s.out_dir / f"{script.id}.mp4"
    manifest = s.out_dir / f"{script.id}.json"

    if not s.force and out_mp4.exists() and manifest.exists():
        try:
            if json.loads(manifest.read_text()).get("fingerprint") == fp:
                return RenderResult(id=script.id, status="skipped", output=str(out_mp4), fingerprint=fp)
        except json.JSONDecodeError:
            pass

    pre = check(script, rules)
    if not pre.ok:
        res = RenderResult(id=script.id, status="rejected", issues=pre.errors, fingerprint=fp,
                           seconds_taken=round(time.time() - t0, 2))
        _write_manifest(s.out_dir, res)
        return res

    work = Path(tempfile.mkdtemp(prefix=f"adpipe-{script.id}-"))
    try:
        tts = get_provider(s.tts, brand.voice)
        voice = script.voice or brand.voice

        # 1. voiceover, one clip per scene + one for the CTA end card
        lines = [sc.voiceover for sc in script.scenes] + [script.cta]
        clips, durs, words = [], [], []
        t = 0.0
        for i, text in enumerate(lines):
            wav = work / f"vo_{i:02d}.wav"
            timings = tts.synthesize(text, wav, voice)
            d = duration(wav)
            if timings:
                words += [WordTiming(w.word, w.start + t, w.end + t) for w in timings]
            else:
                words += estimate_word_timings(text, t, max(d - END_PAD, 0.2))
            clips.append(wav)
            durs.append(d)
            t += d

        total = sum(durs)
        post = check(script, rules, estimated_seconds=total)
        if not post.ok:
            res = RenderResult(id=script.id, status="rejected", issues=post.errors, fingerprint=fp,
                               duration=round(total, 2), seconds_taken=round(time.time() - t0, 2))
            _write_manifest(s.out_dir, res)
            return res

        voice_wav = work / "voice.wav"
        (work / "voice.txt").write_text("".join(f"file '{c.name}'\n" for c in clips))
        run_ffmpeg(["-f", "concat", "-safe", "0", "-i", "voice.txt", "-c", "copy", voice_wav.name], cwd=work)

        # 2. visuals
        stills, overlays = [], []
        n = len(script.scenes)
        for i, sc in enumerate(script.scenes):
            stills.append(scene_background(work / f"bg_{i:02d}.jpg", brand, index=i,
                                           image=images[i], accent=sc.accent))
            overlays.append(scene_overlay(work / f"ov_{i:02d}.png", brand, headline=sc.headline,
                                          index=i, total=n, accent=sc.accent))
        stills.append(end_card(work / "end.jpg", brand, cta=script.cta, disclaimer=post.disclaimer))
        overlays.append(blank_overlay(work / "ov_end.png"))

        # 3. captions (not on the end card: the CTA is already on screen)
        cta_words = len(script.cta.split())
        build_ass(words[:-cta_words] if cta_words else words, work / "captions.ass",
                  text_colour=brand.text, highlight_colour=brand.caption_highlight)

        # 4. render
        s.out_dir.mkdir(parents=True, exist_ok=True)
        tmp_out = s.out_dir / f".{script.id}.partial.mp4"
        render_video(work, stills, overlays, durs, voice_wav, work / "captions.ass",
                     s.root / "assets" / "fonts", tmp_out,
                     music=music, music_volume=brand.music_volume, threads=threads)

        # 5. verify before publishing the file
        info = probe_video(tmp_out)
        v = next(st for st in info["streams"] if st["codec_type"] == "video")
        has_audio = any(st["codec_type"] == "audio" for st in info["streams"])
        out_d = float(info["format"]["duration"])
        problems = []
        if (v["width"], v["height"]) != (1080, 1920):
            problems.append(f"Wrong size {v['width']}x{v['height']}")
        if not has_audio:
            problems.append("No audio track")
        if abs(out_d - total) > 0.5:
            problems.append(f"Duration {out_d:.2f}s differs from voiceover {total:.2f}s")
        if problems:
            raise RuntimeError("; ".join(problems))
        tmp_out.replace(out_mp4)

        res = RenderResult(id=script.id, status="rendered", output=str(out_mp4),
                           duration=round(out_d, 2), fingerprint=fp, issues=post.warnings,
                           seconds_taken=round(time.time() - t0, 2))
        _write_manifest(s.out_dir, res, {
            "approved_by": script.approved_by, "tts": s.tts, "voice": voice,
            "disclaimer": post.disclaimer, "scenes": len(script.scenes),
            "script": str(script_path), "pipeline_version": __version__,
        })
        return res
    except Exception as e:  # noqa: BLE001 - one bad script must not stop the batch
        if isinstance(e, RuntimeError) and str(e).startswith("ElevenLabs"):
            log.error("Failed %s: %s", script.id, e)
        else:
            log.exception("Failed %s", script.id)
        res = RenderResult(id=script.id, status="failed", issues=[str(e)[:500]], fingerprint=fp,
                           seconds_taken=round(time.time() - t0, 2))
        _write_manifest(s.out_dir, res)
        return res
    finally:
        if s.keep_work:
            log.info("Kept work dir %s", work)
        else:
            shutil.rmtree(work, ignore_errors=True)


def _worker(args):
    path, settings, threads = args
    try:
        return render_one(Path(path), settings, threads)
    except Exception as e:  # noqa: BLE001 - last line of defence for the batch
        return RenderResult(id=Path(path).stem, status="failed", issues=[str(e)[:500]])


def render_batch(paths: list[Path], s: Settings) -> list[RenderResult]:
    require_binaries()
    s.out_dir.mkdir(parents=True, exist_ok=True)
    cpus = os.cpu_count() or 2
    threads = max(1, cpus // max(1, s.workers))
    results: list[RenderResult] = []
    if s.workers <= 1:
        for p in paths:
            r = render_one(p, s, threads)
            log.info("%-28s %-9s %s", r.id, r.status, "; ".join(r.issues))
            results.append(r)
        return results
    with ProcessPoolExecutor(max_workers=s.workers) as ex:
        futs = [ex.submit(_worker, (str(p), s, threads)) for p in paths]
        for f in as_completed(futs):
            r = f.result()
            log.info("%-28s %-9s %s", r.id, r.status, "; ".join(r.issues))
            results.append(r)
    return results
