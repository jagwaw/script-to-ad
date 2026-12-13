"""Scene backgrounds, drawn once per scene as a still image.

The still is rendered a bit larger than the 1080x1920 frame so the render
step can pan across it (a cheap Ken Burns move with no per-frame drawing).
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from .models import Brand

W, H = 1080, 1920
OVERSCAN = 1.10
CW, CH = int(W * OVERSCAN) // 2 * 2, int(H * OVERSCAN) // 2 * 2


def _rgb(hex_rgb: str) -> tuple[int, int, int]:
    h = hex_rgb.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _gradient(top: str, bottom: str) -> Image.Image:
    a = np.array(_rgb(top), dtype=np.float32)
    b = np.array(_rgb(bottom), dtype=np.float32)
    t = np.linspace(0, 1, CH, dtype=np.float32)[:, None]
    col = (a * (1 - t) + b * t).astype(np.uint8)
    arr = np.repeat(col[:, None, :], CW, axis=1)
    return Image.fromarray(arr, "RGB")


def _cover(img: Image.Image) -> Image.Image:
    return ImageOps.fit(img.convert("RGB"), (CW, CH), Image.LANCZOS)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_w: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if draw.textlength(trial, font=font) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _fit_text(draw, text, font_path, max_w, max_lines, start=140, floor=60):
    size = start
    while size >= floor:
        font = ImageFont.truetype(font_path, size)
        lines = _wrap(draw, text, font, max_w)
        if len(lines) <= max_lines and all(draw.textlength(l, font=font) <= max_w for l in lines):
            return font, lines
        size -= 6
    font = ImageFont.truetype(font_path, floor)
    return font, _wrap(draw, text, font, max_w)


def _draw_block(draw, lines, font, cx, top, fill, shadow=(0, 0, 0)):
    """Centred multi-line text. shadow=None draws no drop shadow."""
    asc, desc = font.getmetrics()
    lh = int((asc + desc) * 1.05)
    y = top
    for line in lines:
        w = draw.textlength(line, font=font)
        x = cx - w / 2
        if shadow is not None:
            draw.text((x + 4, y + 5), line, font=font, fill=shadow + (150,))
        draw.text((x, y), line, font=font, fill=fill)
        y += lh
    return y


def _lift(hex_rgb: str, amount: float) -> tuple[int, int, int]:
    return tuple(int(c + (255 - c) * amount) for c in _rgb(hex_rgb))


def scene_background(out_path: Path, brand: Brand, *, index: int,
                     image: Optional[Path] = None, accent: Optional[str] = None) -> Path:
    """Oversized background that the renderer pans across."""
    accent = accent or brand.accent
    if image and Path(image).exists():
        base = _cover(Image.open(image))
        # darker top and bottom so headline and captions stay readable
        alpha = np.concatenate([
            np.linspace(150, 40, CH // 2), np.linspace(40, 190, CH - CH // 2)
        ]).astype(np.uint8)
        mask = Image.fromarray(np.repeat(alpha[:, None], CW, axis=1), "L")
        base = Image.composite(Image.new("RGB", (CW, CH), "black"), base, mask)
    else:
        base = _gradient(brand.primary, brand.secondary)
        glow = Image.new("RGB", (CW // 8, CH // 8), "black")
        gd = ImageDraw.Draw(glow)
        gw, gh = glow.size
        r = int(gw * 0.6)
        cx, cy = (gw * 0.9, gh * 0.15) if index % 2 else (gw * 0.1, gh * 0.85)
        gd.ellipse((cx - r, cy - r, cx + r, cy + r), fill=_lift(brand.secondary, 0.35))
        r2 = int(gw * 0.22)
        cx2, cy2 = (gw * 0.15, gh * 0.55) if index % 2 else (gw * 0.85, gh * 0.45)
        gd.ellipse((cx2 - r2, cy2 - r2, cx2 + r2, cy2 + r2), fill=_rgb(accent))
        glow = glow.filter(ImageFilter.GaussianBlur(16)).resize((CW, CH), Image.BILINEAR)
        # screen blend: brightens without turning the colours muddy
        a = np.asarray(base, dtype=np.uint16)
        b = (np.asarray(glow, dtype=np.uint16) * 0.55).astype(np.uint16)
        base = Image.fromarray((255 - (255 - a) * (255 - b) // 255).astype(np.uint8), "RGB")
    base.save(out_path, quality=92)
    return out_path


def scene_overlay(out_path: Path, brand: Brand, *, headline: Optional[str], index: int,
                  total: int, accent: Optional[str] = None) -> Path:
    """Static 1080x1920 transparent layer: progress bar, brand name, headline."""
    accent = accent or brand.accent
    over = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(over)

    seg_w = (W - 120 - (total - 1) * 12) / total
    for i in range(total):
        x0 = 60 + i * (seg_w + 12)
        fill = _rgb(accent) + (255,) if i <= index else (255, 255, 255, 70)
        d.rounded_rectangle((x0, 90, x0 + seg_w, 100), radius=5, fill=fill)

    small = ImageFont.truetype(brand.font, 40)
    d.text((60, 130), brand.name.upper(), font=small, fill=(255, 255, 255, 210))

    if headline:
        font, lines = _fit_text(d, headline, brand.font, W - 160, 4)
        asc, desc = font.getmetrics()
        block_h = len(lines) * int((asc + desc) * 1.05)
        top = int(H * 0.34) - block_h // 2
        d.rounded_rectangle((W // 2 - 60, top - 50, W // 2 + 60, top - 36), radius=7,
                            fill=_rgb(accent) + (255,))
        _draw_block(d, lines, font, W // 2, top, _rgb(brand.text) + (255,))
    over.save(out_path)
    return out_path


def blank_overlay(out_path: Path) -> Path:
    Image.new("RGBA", (W, H), (0, 0, 0, 0)).save(out_path)
    return out_path


def end_card(out_path: Path, brand: Brand, *, cta: str, disclaimer: Optional[str]) -> Path:
    base = _gradient(brand.secondary, brand.primary).convert("RGBA")
    over = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    ox, oy = (CW - W) // 2, (CH - H) // 2

    name_font = ImageFont.truetype(brand.font, 64)
    nw = d.textlength(brand.name, font=name_font)
    d.text((CW / 2 - nw / 2, oy + int(H * 0.30)), brand.name, font=name_font, fill=(255, 255, 255, 230))

    font, lines = _fit_text(d, cta, brand.font, W - 260, 3, start=96, floor=56)
    asc, desc = font.getmetrics()
    lh = int((asc + desc) * 1.05)
    bh = lh * len(lines) + 90
    bw = max(d.textlength(l, font=font) for l in lines) + 140
    top = oy + int(H * 0.44)
    d.rounded_rectangle((CW / 2 - bw / 2, top, CW / 2 + bw / 2, top + bh), radius=48,
                        fill=_rgb(brand.accent) + (255,))
    _draw_block(d, lines, font, CW // 2, top + 40, _rgb(brand.primary) + (255,), shadow=None)

    if disclaimer:
        dfont = ImageFont.truetype(brand.font, 34)
        dlines = _wrap(d, disclaimer, dfont, W - 160)
        y = oy + H - 140 - len(dlines) * 46
        for l in dlines:
            w = d.textlength(l, font=dfont)
            d.text((CW / 2 - w / 2, y), l, font=dfont, fill=(255, 255, 255, 190))
            y += 46

    Image.alpha_composite(base, over).convert("RGB").save(out_path, quality=92)
    return out_path
