"""Compliance gate. Runs before anything is rendered.

Errors block the render. Warnings are logged in the manifest but don't block.
The rules live in config/compliance.yaml so the ops team can edit them without
touching code.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .models import AdScript, ComplianceRules


@dataclass
class ComplianceReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    disclaimer: str | None = None

    @property
    def ok(self) -> bool:
        return not self.errors


def _all_text(script: AdScript) -> str:
    parts = [s.voiceover for s in script.scenes]
    parts += [s.headline or "" for s in script.scenes]
    parts += [script.cta or ""]
    return " \n".join(parts)


def _contains(text: str, phrase: str) -> bool:
    """Whole-word, case-insensitive match ("cure" doesn't match "secure")."""
    p = phrase.lower()
    left = r"\b" if p[:1].isalnum() else ""
    right = r"\b" if p[-1:].isalnum() else ""
    return re.search(left + re.escape(p) + right, text.lower()) is not None


def check(script: AdScript, rules: ComplianceRules, *, estimated_seconds: float | None = None) -> ComplianceReport:
    rep = ComplianceReport()
    text = _all_text(script)

    if rules.require_approval and not script.approved:
        rep.errors.append("Script is not marked approved: true")

    for phrase in rules.banned_phrases:
        if _contains(text, phrase):
            rep.errors.append(f'Banned phrase: "{phrase}"')

    if rules.require_cta and not (script.cta and script.cta.strip()):
        rep.errors.append("Missing call to action (cta)")

    for i, scene in enumerate(script.scenes, 1):
        n = len(scene.voiceover.split())
        if n > rules.max_words_per_scene:
            rep.errors.append(f"Scene {i} has {n} words (max {rules.max_words_per_scene})")

    for i, scene in enumerate(script.scenes, 1):
        if scene.headline and len(scene.headline) > 60:
            rep.warnings.append(f"Scene {i} headline is {len(scene.headline)} chars; it will be shrunk to fit")

    triggers = [p for p in rules.require_disclaimer_if if _contains(text, p)]
    rep.disclaimer = script.disclaimer
    if triggers and not script.disclaimer:
        if rules.default_disclaimer:
            rep.disclaimer = rules.default_disclaimer
            rep.warnings.append(
                f"Added default disclaimer because of: {', '.join(triggers)}"
            )
        else:
            rep.errors.append(f"Disclaimer required because of: {', '.join(triggers)}")

    if estimated_seconds is not None:
        if estimated_seconds > rules.max_duration_seconds:
            rep.errors.append(
                f"Voiceover is {estimated_seconds:.1f}s (max {rules.max_duration_seconds:.0f}s)"
            )
        if estimated_seconds < rules.min_duration_seconds:
            rep.errors.append(
                f"Voiceover is {estimated_seconds:.1f}s (min {rules.min_duration_seconds:.0f}s)"
            )
    return rep
