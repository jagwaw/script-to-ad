"""Final assembly: scene stills + voiceover + captions (+ music) -> vertical MP4.

One ffmpeg call per video. Each still is panned slowly, scenes are joined
with hard cuts on the voiceover boundaries, captions are burned in with
libass, and music (if any) is ducked under the voice.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from .ffmpeg import run_ffmpeg
from .visuals import CH, CW, H, W

FPS = 30


def render_video(
    workdir: Path,
    stills: list[Path],
    overlays: list[Path],
    durations: list[float],
    voice_wav: Path,
    captions_ass: Path,
    fonts_dir: Path,
    out_mp4: Path,
    *,
    music: Optional[Path] = None,
    music_volume: float = 0.12,
    threads: Optional[int] = None,
    crf: int = 21,
    preset: str = "veryfast",
) -> Path:
    assert len(stills) == len(durations) == len(overlays)
    n = len(stills)
    args: list[str] = []
    for still, d in zip(stills, durations):
        args += ["-loop", "1", "-framerate", str(FPS), "-t", f"{d:.3f}", "-i", str(still.resolve())]
    for ov, d in zip(overlays, durations):
        args += ["-loop", "1", "-framerate", str(FPS), "-t", f"{d:.3f}", "-i", str(ov.resolve())]
    vi = 2 * n
    args += ["-i", str(voice_wav.resolve())]
    if music:
        args += ["-stream_loop", "-1", "-i", str(Path(music).resolve())]

    parts = []
    dx, dy = CW - W, CH - H
    for i, d in enumerate(durations):
        # alternate pan direction each scene; eased so it doesn't feel mechanical
        p = f"(0.5-0.5*cos(PI*min(t/{d:.3f},1)))"
        if i % 2 == 0:
            x, y = f"{dx}*{p}", f"{dy}*(1-{p})"
        else:
            x, y = f"{dx}*(1-{p})", f"{dy}*{p}"
        parts.append(
            f"[{i}:v]crop={W}:{H}:x='{x}':y='{y}',setsar=1,fps={FPS}[bg{i}];"
            f"[bg{i}][{n + i}:v]overlay=0:0:format=auto,format=yuv420p[v{i}]"
        )
    concat_in = "".join(f"[v{i}]" for i in range(len(stills)))
    fonts = str(fonts_dir.resolve()).replace(":", r"\:")
    parts.append(f"{concat_in}concat=n={len(stills)}:v=1:a=0[vc]")
    parts.append(f"[vc]ass={captions_ass.name}:fontsdir={fonts}[vout]")

    parts.append(f"[{vi}:a]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100,asplit=2[voice][key]")
    if music:
        parts.append(f"[{vi + 1}:a]aresample=44100,volume={music_volume}[bed]")
        parts.append("[bed][key]sidechaincompress=threshold=0.05:ratio=8:attack=20:release=300[ducked]")
        parts.append("[voice][ducked]amix=inputs=2:duration=first:normalize=0[aout]")
    else:
        parts.append("[key]anullsink")
        parts.append("[voice]anull[aout]")

    total = sum(durations)
    args += [
        "-filter_complex", ";".join(parts),
        "-map", "[vout]", "-map", "[aout]",
        "-t", f"{total:.3f}",
        "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p",
        "-profile:v", "high", "-r", str(FPS),
        "-c:a", "aac", "-b:a", "160k", "-ar", "44100",
        "-movflags", "+faststart",
        str(out_mp4.resolve()),
    ]
    run_ffmpeg(args, threads=threads, cwd=workdir)
    return out_mp4
