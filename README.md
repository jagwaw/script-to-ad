# script-to-ad

Turns approved ad scripts into finished **vertical (9:16) video ads** with no manual editing:
voiceover → scene visuals → word-by-word captions → music → rendered MP4, plus a compliance
gate that blocks anything not approved or not allowed.

Write a YAML script, run one command, and get a 1080×1920 MP4 ready for TikTok, Reels or Shorts.

```
scripts/*.yaml ──► compliance check ──► voiceover (TTS) ──► scene visuals ──► captions ──► render ──► verify ──► out/*.mp4
                        │ rejected                                                                    + out/*.json manifest
                        ▼                                                                             + out/report.csv
                 out/<id>.json (reasons)
```

## Sample output

The three scripts in `scripts/` render to the videos in [`samples/`](samples/).
They use three fictional brands to show brand switching, an image background, generated
music with ducking, and an automatic disclaimer.

## Throughput

Measured on a **2-core cloud VM with no GPU**: 20 ads of ~17 seconds each rendered in 215 seconds,
about **330 videos an hour** (~8,000 a day) with `--workers 2`. Rendering is CPU-bound ffmpeg, so
it scales roughly linearly with cores. With a paid TTS provider, the API's rate limit becomes
the bottleneck instead.

## Quick start

Requirements: Python 3.11+ and ffmpeg 6+ built with `libass`, `libfreetype`, `libx264` and
`libflite` (the standard Ubuntu/Debian `ffmpeg` package has all of these).

```bash
pip install -r requirements.txt
python -m adpipe check scripts/                # compliance only, nothing rendered
python -m adpipe render scripts/ --workers 2   # render everything to out/
```

Or with Docker (no Python or ffmpeg setup needed):

```bash
docker build -t script-to-ad .
docker run --rm -v "$PWD/scripts:/app/scripts" -v "$PWD/out:/app/out" script-to-ad
```

## For the team running it (no developer needed)

1. **Add a script**: copy any file in `scripts/` and edit the text. One file = one video.
2. **Mark it approved**: set `approved: true` and `approved_by:`. Unapproved scripts never render.
3. **Run** `python -m adpipe render scripts/` (or the Docker command).
4. **Collect** the videos from `out/`. Open `out/report.csv` to see what rendered, what was
   rejected and why.

A bad script never stops the batch. It's reported in `report.csv` with a plain reason, e.g.
`File not found: assets/images/hero.jpg`, `Invalid YAML at line 4, column 3`,
`Unknown brand "brnad-typo"` or `Voiceover is 74.2s (max 60s)`. Missing files are caught
before any voiceover is generated, so nothing is spent on a script that can't finish.

Running it again only renders what changed. Unchanged scripts are skipped; editing a script,
its brand, an image, the music or the pipeline code re-renders just the affected videos. Use
`--force` to re-render everything.

### Script format

```yaml
id: brightside-solar-01            # becomes out/brightside-solar-01.mp4
approved: true
approved_by: marketing@brightside.example
brand: default                     # config/brands/<name>.yaml
music: assets/music/soft-pulse.m4a # optional, ducked under the voice
scenes:
  - voiceover: Your electric bill went up again, didn't it?
    headline: Bill went up again?  # optional big on-screen text
    image: assets/images/photo.jpg # optional background (else brand gradient)
  - voiceover: ...
cta: Get your free roof check today  # voiced and shown on the end card
disclaimer: Terms apply.             # optional; auto-added when rules require it
```

### Brands

`config/brands/<name>.yaml` sets the brand name, colours, font, caption highlight, voice and
music level. Adding a brand means adding one file.

### Compliance rules

`config/compliance.yaml` is edited by the team, not by developers:

- `banned_phrases`: whole-word match across voiceover, headlines and CTA. Any hit blocks the render.
- `require_disclaimer_if` + `default_disclaimer`: e.g. a script mentioning "save" or "%" gets
  the standard disclaimer on its end card.
- Approval required, CTA required, max words per scene, min/max duration (checked against the
  real voiceover length).

Every rendered video gets a JSON manifest recording who approved it, the voice, the disclaimer
used, any warnings, and a fingerprint of the exact inputs, for audit.

## Voices

| Provider | Flag | Notes |
|---|---|---|
| flite | `--tts flite` (default) | Offline and free, but robotic. Used for drafts, CI and these samples. |
| ElevenLabs | `--tts elevenlabs` | Natural voices with exact word timings for captions. Set `ELEVENLABS_API_KEY` and `ELEVENLABS_VOICE_ID` (or `voice:` per brand/script). |

Providers implement one method (`synthesize(text, out_wav, voice) -> word timings | None`) in
`adpipe/tts.py`, so adding OpenAI, Azure or Google TTS is a small class.

## How it works

| Step | File | What it does |
|---|---|---|
| Load + validate | `models.py` | Pydantic schema; bad YAML fails with a clear message |
| Compliance | `compliance.py` | Blocks unapproved/banned content before spending anything on TTS |
| Voiceover | `tts.py` | One clip per scene, so scene cuts land exactly on sentence breaks |
| Visuals | `visuals.py` | Panning background plus a static text layer (progress bar, brand, headline) |
| Captions | `captions.py` | 1–3 word groups with the spoken word highlighted (ASS subtitles) |
| Render | `render.py` | One ffmpeg pass: pan, overlay, captions, loudness normalisation, music ducking, H.264/AAC |
| Verify | `pipeline.py` | Checks size, audio track and duration before the file appears in `out/` |
| Batch | `pipeline.py` | Parallel workers; one failing script never stops the batch |

Text handling: symbols are spelled out for the narrator (`₱2,000` → "2,000 pesos", `50%` →
"50 percent", `&` → "and") and emoji are dropped from speech. On screen, characters missing
from the brand font (₱, emoji) fall back to DejaVu Sans instead of showing as boxes.

Caption timing: real word timestamps from ElevenLabs when available. With flite, timings are
estimated per scene from word length and punctuation, so any drift resets at every scene cut.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

21 tests cover:

- compliance rules
- caption timing and grouping
- symbol-to-speech conversion and the fallback font
- end-to-end renders: a real MP4 checked to be 1080×1920 with audio, rejected when
  unapproved, skipped when unchanged
- a mixed batch of broken scripts (bad YAML, bad id, missing image, unknown brand) where
  the valid ones still render
- the ElevenLabs path against a local fake server that answers in the API's format
  (request, key, voice id, decoding and timings)

CI runs them on every push.

Rendered output was also checked frame by frame: H.264 High / yuv420p / 30 fps / AAC 44.1 kHz,
`faststart` for web playback, audio and video lengths within 0.1s, loudness at −14 LUFS with a
true peak of −1.5 dBFS (TikTok/Reels/Shorts targets), every scene cut within 25 ms of the
voiceover break, captions on screen in every scene, and music present only when configured.

## Licences

Code: MIT. Fonts: Poppins, SIL Open Font License (`assets/fonts/OFL.txt`); DejaVu Sans
fallback, free licence (`assets/fonts/DejaVu-LICENSE.txt`). The music bed and
sample image are generated by code for this repo.
