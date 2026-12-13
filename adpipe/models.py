"""Data models for approved ad scripts, brand settings and compliance rules."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal, Optional

import yaml
from pydantic import BaseModel, Field, field_validator


class Scene(BaseModel):
    """One beat of the ad: a line of voiceover plus what's on screen."""

    voiceover: str = Field(min_length=1, description="What the narrator says.")
    headline: Optional[str] = Field(None, description="Big on-screen text. Defaults to none.")
    image: Optional[str] = Field(
        None, description="Optional background image/clip path, relative to the script file."
    )
    accent: Optional[str] = Field(None, description="Hex colour override for this scene.")

    @field_validator("voiceover")
    @classmethod
    def _strip(cls, v: str) -> str:
        return " ".join(v.split())


class AdScript(BaseModel):
    """An approved script. One file in scripts/ = one video."""

    id: str
    approved: bool = Field(False, description="Must be true or the pipeline refuses to render.")
    approved_by: Optional[str] = None
    brand: str = "default"
    voice: Optional[str] = None
    music: Optional[str] = None
    scenes: list[Scene] = Field(min_length=1, max_length=20)
    cta: Optional[str] = Field(None, description="Call to action shown on the end card.")
    disclaimer: Optional[str] = None

    source_path: Optional[Path] = Field(None, exclude=True)

    @field_validator("id")
    @classmethod
    def _id_ok(cls, v: str) -> str:
        import re
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,63}", v):
            raise ValueError(
                "use 2-64 lowercase letters, numbers, - or _ (e.g. summer-sale-01); "
                "it becomes the video's file name"
            )
        return v

    @property
    def full_voiceover(self) -> str:
        return " ".join(s.voiceover for s in self.scenes)

    def fingerprint(self, *extra: str) -> str:
        """Stable hash used to skip videos that are already rendered."""
        payload = self.model_dump_json(exclude={"source_path"}) + "|".join(extra)
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    @classmethod
    def load(cls, path: Path) -> "AdScript":
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        script = cls.model_validate(data)
        script.source_path = Path(path)
        return script


class Brand(BaseModel):
    name: str = "Brand"
    font: str = "assets/fonts/Poppins-Bold.ttf"
    primary: str = "#111827"
    secondary: str = "#1f2937"
    accent: str = "#facc15"
    text: str = "#ffffff"
    caption_highlight: str = "#facc15"
    logo: Optional[str] = None
    voice: str = "slt"
    music_volume: float = 0.12


class ComplianceRules(BaseModel):
    banned_phrases: list[str] = []
    require_disclaimer_if: list[str] = []
    default_disclaimer: Optional[str] = None
    max_duration_seconds: float = 60.0
    min_duration_seconds: float = 5.0
    max_words_per_scene: int = 40
    require_approval: bool = True
    require_cta: bool = True


class RenderResult(BaseModel):
    id: str
    status: Literal["rendered", "skipped", "rejected", "failed"]
    output: Optional[str] = None
    duration: Optional[float] = None
    fingerprint: Optional[str] = None
    issues: list[str] = []
    seconds_taken: Optional[float] = None

    def to_json(self) -> str:
        return json.dumps(self.model_dump(), indent=2)
