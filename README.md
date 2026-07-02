# brief2reel

**A JSON brief in, a cinematic reel out.** Turn a short text file into a finished
vertical (or square, or widescreen) video ad — footage, animated title cards,
text-to-speech voiceover and ducked music, assembled automatically in
**pure ffmpeg + Pillow**. No editor, no timeline, no paid APIs.

<p align="center">
  <img src="demo/preview.gif" width="300" alt="brief2reel demo — a reel generated from a JSON brief">
</p>

> The clip above was produced entirely by `python -m brief2reel demo/brief.json`
> from [`demo/brief.json`](demo/brief.json) — every frame, the voiceover, and the
> music bed are generated on the fly. Nothing was edited by hand.

---

## Why

Making a 15–30s promo reel usually means opening an editor and nudging clips for
an hour. But most short ads follow the same shape: a few beats, some on-screen
text, a voiceover, a music bed, crossfades, and a web-ready export. That's a
*pipeline*, not a craft — so `brief2reel` treats it as one. Describe the reel in
JSON; get a deterministic, reproducible `.mp4`.

Handy for indie app makers, marketers, and anyone who wants to A/B a dozen ad
variants by editing text instead of dragging clips.

## Quickstart

```bash
git clone https://github.com/LawrenceKuok/brief2reel && cd brief2reel
pip install -r requirements.txt          # just Pillow; ffmpeg must be on PATH
python -m brief2reel demo/brief.json -o reel.mp4
```

Requirements: **Python 3.9+**, **ffmpeg/ffprobe** on your `PATH`, and (for
voiceover) an OS text-to-speech command — macOS `say` works out of the box.

## The brief

```jsonc
{
  "size": [1080, 1920],          // any WxH — 9:16, 1:1, 16:9…
  "fps": 30,
  "transition": 0.5,             // crossfade seconds between beats
  "voice": "Samantha",           // macOS `say` voice (omit for none)
  "music": "assets/bed.mp3",     // optional; omitted → a soft generated pad
  "theme": { "bg_top": "#0a0603", "bg_bottom": "#1c1209",
             "accent": "#e0b455", "text": "#f8f0e0",
             "font_serif": "/path/to.ttf", "font_sans": "/path/to.ttf" },
  "beats": [
    { "type": "title",   "duration": 3.2, "eyebrow": "INTRODUCING", "line": "Big idea.", "vo": "Spoken over this beat." },
    { "type": "image",   "duration": 3.0, "src": "assets/shot.jpg", "caption": "A lower-third caption", "vo": "…" },
    { "type": "video",   "duration": 3.0, "src": "assets/clip.mp4", "in": 2.0, "caption": "…", "vo": "…" },
    { "type": "text",    "duration": 3.0, "line": "A one-liner.", "vo": "…" },
    { "type": "abstract","duration": 3.0, "seed": 7, "line": "Generated backdrop.", "vo": "…" },
    { "type": "endcard", "duration": 3.4, "logo": "assets/logo.png", "line": "Brand", "sub": "download link", "vo": "…" }
  ]
}
```

| beat type | what it renders |
|---|---|
| `title` / `text` | a headline (auto-wrapped) on a warm gradient, optional gold `eyebrow` |
| `image` / `video` | your asset, cover-cropped to frame + graded, with an optional lower-third `caption` (`in` = seek seconds for video) |
| `abstract` | a generated warm backdrop (from `seed`) + optional text — used by the demo so the repo ships **zero third-party media** |
| `endcard` | logo + brand line + subtitle |

Any beat with a `vo` string is narrated (OS TTS) and the line is placed on the
timeline automatically. Bring your own footage/music, or lean on the generated
backdrops + pad to prototype with nothing but the brief.

## How it works

```
brief.json
   │  Pillow renders title/caption/endcard PNGs   (ffmpeg often lacks drawtext)
   ▼
per-beat .mp4 segments  ── cover-crop • warm grade • smooth Ken-Burns • fades
   │  xfade chain (offsets computed from durations − transition)
   ▼
video.mp4
   │  OS TTS per beat → placed by timeline offset → amix
   │  music (yours, or generated pad) → sidechain-ducked under VO → loudnorm
   ▼
mux + faststart  →  self-verify (probe streams, check moov-before-mdat)
```

Everything runs through `subprocess` calls to `ffmpeg`; the only Python
dependency is Pillow.

## Notes from the trenches

Small things that quietly break auto-generated video, and how `brief2reel`
handles them:

- **ffmpeg's `drawtext` is often missing.** Many Homebrew builds ship without
  libfreetype, so burning text with ffmpeg silently fails. All type is rendered
  in **Pillow** instead — which also gives real kerning, shadows and wrapping.
- **`zoompan` visibly judders.** A slow push-in with `zoompan` rounds the crop to
  whole pixels each frame, so the motion stutters. Fix: render the zoom at **2×**
  and scale down, making the per-frame rounding sub-pixel. (`_encode_still`.)
- **Overlays need `-loop 1 -t`.** A caption PNG fed as a plain `-i` only appears on
  frame 0 and vanishes; it must be looped for the beat's duration.
- **`xfade` offsets are cumulative.** Each transition shortens the timeline by its
  duration, so beat *k* starts at `Σ(durations) − k·transition` — both the video
  offsets and the voiceover delays are derived from that.
- **`+faststart` or it won't stream.** Without it the `moov` atom lands at the end
  and the file won't play until fully downloaded. The verifier checks `moov`
  precedes `mdat`.
- **Ducking + loudness.** Music is `sidechaincompress`ed under the VO and the mix
  is `loudnorm`ed to a consistent −15 LUFS.

## Bring your own

- **Footage** — any local image/video via `image`/`video` beats. (A thin Pexels
  fetcher is on the roadmap; the API is free.)
- **Voice** — defaults to macOS `say`; swap in `espeak`, Piper, or pre-rendered
  MP3s by pointing `vo` beats at audio files (roadmap) or editing `_say`.
- **Music** — drop an MP3 path in `music`; omit it for the generated pad.

## Roadmap

- [ ] Pexels/Pixabay stock fetch from a keyword in the brief
- [ ] Pluggable TTS backends (Piper, ElevenLabs, pre-rendered audio)
- [ ] Captions/subtitles track (`.srt`) from the VO text
- [ ] `--dry-run` storyboard (contact sheet of beats)

## License

MIT © Lawrence Kuok. The demo ships no third-party media — its footage is
generated and its voice is your OS. If you add stock/music, mind their licenses.
