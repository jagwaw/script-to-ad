"""Burned-in captions: short word groups with the spoken word highlighted.

Uses real word timings when the TTS provider returns them. Otherwise it
estimates them from word length and punctuation pauses inside each scene's
own audio, so any drift resets at every scene boundary.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .tts import WordTiming

PAUSE_AFTER = {",": 1.5, ";": 2.0, ":": 2.0, ".": 3.0, "!": 3.0, "?": 3.0}


def estimate_word_timings(text: str, start: float, speech_seconds: float) -> list[WordTiming]:
    words = text.split()
    if not words:
        return []
    weights = []
    for w in words:
        core = re.sub(r"[^\w]", "", w)
        wt = max(len(core), 2) + 1.0
        if re.search(r"\d", core):  # numbers are spoken long ("2,000" -> "two thousand")
            wt += len(core) * 1.5
        wt += PAUSE_AFTER.get(w[-1], 0.0)
        weights.append(wt)
    total = sum(weights)
    t = start
    out = []
    for w, wt in zip(words, weights):
        d = speech_seconds * wt / total
        trailing = PAUSE_AFTER.get(w[-1], 0.0) / wt * d if w[-1] in PAUSE_AFTER else 0.0
        out.append(WordTiming(w, t, t + d - trailing))
        t += d
    return out


@dataclass
class Chunk:
    words: list[WordTiming]

    @property
    def start(self) -> float:
        return self.words[0].start

    @property
    def end(self) -> float:
        return self.words[-1].end


def chunk_words(words: list[WordTiming], max_words: int = 3, max_chars: int = 18) -> list[Chunk]:
    chunks: list[Chunk] = []
    cur: list[WordTiming] = []
    for w in words:
        would = " ".join(x.word for x in cur + [w])
        if cur and (len(cur) >= max_words or len(would) > max_chars):
            chunks.append(Chunk(cur))
            cur = []
        cur.append(w)
        if w.word[-1] in ".!?,;:":
            chunks.append(Chunk(cur))
            cur = []
    if cur:
        chunks.append(Chunk(cur))
    return chunks


def _ass_time(t: float) -> str:
    t = max(t, 0.0)
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _ass_colour(hex_rgb: str) -> str:
    h = hex_rgb.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H00{b}{g}{r}".upper()


def _esc(s: str) -> str:
    return s.replace("\\", "").replace("{", "(").replace("}", ")")


def build_ass(
    words: list[WordTiming],
    out_path: Path,
    *,
    font_family: str = "Poppins",
    text_colour: str = "#ffffff",
    highlight_colour: str = "#facc15",
    font_size: int = 104,
    margin_v: int = 600,
    uppercase: bool = True,
) -> Path:
    """Write an .ass file. One Dialogue line per spoken word, so the highlight moves."""
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font_family},{font_size},{_ass_colour(text_colour)},&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,3,2,80,80,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    hi = _ass_colour(highlight_colour)
    lines = []
    chunks = chunk_words(words)
    for ci, chunk in enumerate(chunks):
        # Keep the group on screen until the next group starts (no flicker).
        chunk_end = chunks[ci + 1].start if ci + 1 < len(chunks) else chunk.end + 0.3
        for wi, w in enumerate(chunk.words):
            start = w.start
            end = chunk.words[wi + 1].start if wi + 1 < len(chunk.words) else chunk_end
            parts = []
            for j, x in enumerate(chunk.words):
                txt = _esc(x.word.upper() if uppercase else x.word)
                if j == wi:
                    parts.append(f"{{\\c{hi}&\\fscx108\\fscy108}}{txt}{{\\r}}")
                else:
                    parts.append(txt)
            pop = "{\\fad(0,0)}" if wi else "{\\fscx92\\fscy92\\t(0,90,\\fscx100\\fscy100)}"
            lines.append(
                f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Cap,,0,0,0,,{pop}{' '.join(parts)}"
            )
    out_path.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    return out_path
