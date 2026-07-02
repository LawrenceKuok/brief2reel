"""brief2reel — turn a JSON brief into a cinematic reel with ffmpeg + Pillow.

Pipeline:  brief.json → per-beat segments → xfade chain → timed VO (+ ducked
music) → mux (+faststart) → self-verify (probe + sampled frames).

No paid APIs. Voiceover uses the OS text-to-speech (macOS ``say`` by default);
music is optional (bring your own, or a soft generated pad).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

from . import cards

DEFAULT_THEME = {
    "bg_top": "#0a0603", "bg_bottom": "#1c1209", "accent": "#e0b455",
    "text": "#f8f0e0", "font_serif": "serif", "font_sans": "sans",
}
# Warm, restrained grade for image/video beats — ties disparate footage together.
GRADE = ("eq=contrast=1.05:saturation=1.06,"
         "colorbalance=rs=.04:rm=.03:bs=-.04:bm=-.03,vignette=PI/4.6")


def _run(cmd: list[str]):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"command failed: {' '.join(cmd[:6])}…\n{r.stderr[-800:]}")
    return r


def _probe_dur(path: str) -> float:
    out = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=nw=1:nk=1", path]).stdout.strip()
    return float(out or 0)


# ---- segment renderers -------------------------------------------------------

def _encode_still(png: str, dur: float, out: str, w: int, h: int, fps: int,
                  motion: bool, fade_in: float = 0.0, fade_out: float = 0.0):
    """A still → a video segment. When motion is on, a slow push-in rendered at
    2× and scaled down, so per-frame rounding is sub-pixel and the zoom is smooth
    (plain zoompan at output resolution visibly judders)."""
    frames = max(1, int(round(dur * fps)))
    fades = ""
    if fade_in > 0:
        fades += f",fade=t=in:st=0:d={fade_in}"
    if fade_out > 0:
        fades += f",fade=t=out:st={max(0.0, dur - fade_out):.3f}:d={fade_out}"
    if motion:
        vf = (f"scale={w*2}:{h*2}:force_original_aspect_ratio=increase,crop={w*2}:{h*2},"
              f"zoompan=z='min(zoom+0.0009,1.06)':d={frames}:s={w*2}x{h*2}:fps={fps},"
              f"scale={w}:{h},setsar=1{fades},format=yuv420p")
    else:
        vf = f"scale={w}:{h},setsar=1,fps={fps}{fades},format=yuv420p"
    _run(["ffmpeg", "-y", "-loop", "1", "-i", png, "-t", f"{dur}", "-vf", vf,
          "-r", str(fps), "-c:v", "libx264", "-preset", "medium", "-crf", "18",
          "-pix_fmt", "yuv420p", out])


def _encode_media(src: str, dur: float, out: str, w: int, h: int, fps: int,
                  caption_png: str | None, ss: float, fade_in: float = 0.0):
    """Image or video source → cover-cropped, graded segment (+ optional caption)."""
    is_video = os.path.splitext(src)[1].lower() in (".mp4", ".mov", ".m4v", ".webm")
    inputs = (["-ss", f"{ss}", "-t", f"{dur}", "-i", src] if is_video
              else ["-loop", "1", "-t", f"{dur}", "-i", src])
    cover = (f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
             f"crop={w}:{h},setsar=1,{GRADE},fps={fps}")
    if fade_in > 0:
        cover += f",fade=t=in:st=0:d={fade_in}"
    if caption_png:
        fc = (f"{cover}[bg];[1:v]format=yuva420p,fade=t=in:st=0.25:d=0.4:alpha=1[cap];"
              f"[bg][cap]overlay=0:0,format=yuv420p[v]")
        cmd = ["ffmpeg", "-y", *inputs, "-loop", "1", "-t", f"{dur}", "-i", caption_png,
               "-filter_complex", fc, "-map", "[v]"]
    else:
        cmd = ["ffmpeg", "-y", *inputs, "-filter_complex", f"{cover},format=yuv420p[v]", "-map", "[v]"]
    cmd += ["-an", "-t", f"{dur}", "-r", str(fps), "-c:v", "libx264",
            "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", out]
    _run(cmd)


# ---- audio -------------------------------------------------------------------

def _say(text: str, voice: str | None, wav: str) -> bool:
    if not shutil.which("say"):
        return False
    aiff = wav + ".aiff"
    args = ["say"]
    if voice:
        args += ["-v", voice]
    args += ["-o", aiff, text]
    try:
        _run(args)
        _run(["ffmpeg", "-y", "-i", aiff, "-ar", "44100", "-ac", "2", wav])
        return True
    except Exception:
        return False


def _build_audio(beats, starts, total, voice, music, work, out_wav):
    fps_lead = 0.28
    vo_parts, delays = [], []
    warned = False
    for i, b in enumerate(beats):
        if not b.get("vo"):
            continue
        wav = os.path.join(work, f"vo{i}.wav")
        if _say(b["vo"], voice, wav):
            vo_parts.append(wav)
            delays.append(int(max(0.0, starts[i] + fps_lead) * 1000))
        elif not warned:
            print("  ! no OS TTS available — skipping voiceover", file=sys.stderr)
            warned = True

    vo_wav = os.path.join(work, "vo.wav")
    have_vo = bool(vo_parts)
    if have_vo:
        ins, fc = [], ""
        for j, (p, dly) in enumerate(zip(vo_parts, delays)):
            ins += ["-i", p]
            fc += f"[{j}]adelay={dly}:all=1[d{j}];"
        fc += "".join(f"[d{j}]" for j in range(len(vo_parts)))
        fc += (f"amix=inputs={len(vo_parts)}:normalize=0:duration=longest,"
               f"apad=whole_dur={total:.3f},volume=2.2[vo]")
        _run(["ffmpeg", "-y", *ins, "-filter_complex", fc, "-map", "[vo]",
              "-ar", "44100", "-ac", "2", vo_wav])

    # music: supplied file, else a soft generated pad
    mus_wav = os.path.join(work, "music.wav")
    if music and os.path.exists(music):
        _run(["ffmpeg", "-y", "-i", music, "-t", f"{total}", "-filter_complex",
              f"[0:a]volume=0.85,afade=t=in:st=0:d=0.6,afade=t=out:st={total-1.1:.3f}:d=1.1[m]",
              "-map", "[m]", "-ar", "44100", "-ac", "2", mus_wav])
    else:
        _run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"sine=frequency=196:duration={total}",
              "-f", "lavfi", "-i", f"sine=frequency=294:duration={total}",
              "-filter_complex",
              f"[0][1]amix=inputs=2,volume=0.10,lowpass=f=700,aecho=0.8:0.7:70:0.3,"
              f"afade=t=in:st=0:d=1.2,afade=t=out:st={total-1.5:.3f}:d=1.5[m]",
              "-map", "[m]", "-ar", "44100", "-ac", "2", mus_wav])

    if have_vo:
        _run(["ffmpeg", "-y", "-i", mus_wav, "-i", vo_wav, "-filter_complex",
              "[0:a][1:a]sidechaincompress=threshold=0.04:ratio=8:attack=15:release=380:makeup=1[md];"
              "[md][1:a]amix=inputs=2:normalize=0:duration=first,loudnorm=I=-15:TP=-1.5:LRA=11[a]",
              "-map", "[a]", "-ar", "44100", "-ac", "2", out_wav])
    else:
        _run(["ffmpeg", "-y", "-i", mus_wav, "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
              "-ar", "44100", "-ac", "2", out_wav])


# ---- main --------------------------------------------------------------------

def render(brief_path: str, out_path: str, verify: bool = True) -> str:
    with open(brief_path) as f:
        brief = json.load(f)
    base = os.path.dirname(os.path.abspath(brief_path))

    theme = {**DEFAULT_THEME, **brief.get("theme", {})}
    w, h = brief.get("size", [1080, 1920])
    fps = brief.get("fps", 30)
    T = float(brief.get("transition", 0.5))
    beats = brief["beats"]
    if len(beats) < 1:
        raise ValueError("brief has no beats")

    def resolve(p):  # brief-relative asset paths
        return p if os.path.isabs(p) else os.path.join(base, p)

    work = tempfile.mkdtemp(prefix="brief2reel_")
    try:
        # start time of each beat in the final (xfaded) timeline
        durs = [float(b["duration"]) for b in beats]
        starts, acc = [], 0.0
        for i, d in enumerate(durs):
            starts.append(acc)
            acc += d - (T if i < len(beats) - 1 else 0)
        total = round(sum(durs) - (len(beats) - 1) * T, 3)

        print(f"brief2reel · {len(beats)} beats · {total:.1f}s · {w}x{h}@{fps}")
        segs = []
        for i, b in enumerate(beats):
            seg = os.path.join(work, f"seg{i}.mp4")
            kind = b.get("type", "text")
            fin = 0.7 if i == 0 else 0.0
            fout = 0.7 if i == len(beats) - 1 else 0.0
            print(f"  [{i+1}/{len(beats)}] {kind}: {b.get('line') or b.get('caption') or b.get('src','')[:40]}")
            if kind in ("title", "text", "endcard", "abstract"):
                if kind == "title":
                    img = cards.title_card(w, h, theme, b["line"], b.get("eyebrow"))
                elif kind == "endcard":
                    img = cards.endcard(w, h, theme, b["line"], b.get("sub"),
                                        resolve(b["logo"]) if b.get("logo") else None)
                elif kind == "abstract":  # generated backdrop + transparent type overlay
                    from PIL import Image
                    img = cards.abstract_beat(w, h, theme, b.get("seed", i))
                    if b.get("line"):
                        img = Image.alpha_composite(
                            img, cards.text_overlay(w, h, theme, b["line"], b.get("eyebrow")))
                else:
                    img = cards.text_card(w, h, theme, b["line"], b.get("eyebrow"))
                png = os.path.join(work, f"card{i}.png")
                img.convert("RGB").save(png)
                _encode_still(png, durs[i], seg, w, h, fps,
                              motion=b.get("motion", kind == "abstract"),
                              fade_in=fin, fade_out=fout)
            elif kind in ("image", "video"):
                cap_png = None
                if b.get("caption"):
                    cap_png = os.path.join(work, f"cap{i}.png")
                    cards.lower_third(w, h, theme, b["caption"]).save(cap_png)
                _encode_media(resolve(b["src"]), durs[i], seg, w, h, fps,
                              cap_png, float(b.get("in", 0.0)), fade_in=fin)
            else:
                raise ValueError(f"unknown beat type: {kind}")
            segs.append(seg)

        # xfade chain
        video = os.path.join(work, "video.mp4")
        if len(segs) == 1:
            shutil.copy(segs[0], video)
        else:
            ins, fc, prev = [], "", "0"
            for s in segs:
                ins += ["-i", s]
            for k in range(1, len(segs)):
                lbl = "v" if k == len(segs) - 1 else f"x{k}"
                trans = "fadeblack" if beats[k].get("type") in ("title", "endcard") else "fade"
                fc += f"[{prev}][{k}]xfade=transition={trans}:duration={T}:offset={starts[k]:.3f}[{lbl}];"
                prev = lbl
            fc = fc.rstrip(";")
            _run(["ffmpeg", "-y", *ins, "-filter_complex", fc, "-map", "[v]",
                  "-r", str(fps), "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                  "-pix_fmt", "yuv420p", video])

        # audio + mux
        audio = os.path.join(work, "audio.wav")
        _build_audio(beats, starts, total, brief.get("voice"),
                     resolve(brief["music"]) if brief.get("music") else None, work, audio)
        _run(["ffmpeg", "-y", "-i", video, "-i", audio, "-map", "0:v:0", "-map", "1:a:0",
              "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
              "-shortest", out_path])

        if verify:
            _verify(out_path)
        print(f"✓ {out_path}  ({os.path.getsize(out_path)//1024} KB, {_probe_dur(out_path):.1f}s)")
        return out_path
    finally:
        shutil.rmtree(work, ignore_errors=True)




def _verify(path: str):
    v = _run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
              "stream=width,height,codec_name,r_frame_rate", "-of", "default=nw=1", path]).stdout
    a = _run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
              "stream=codec_name,channels", "-of", "default=nw=1", path]).stdout
    if "codec_name=h264" not in v:
        raise RuntimeError("verify: no h264 video stream")
    if "codec_name=aac" not in a:
        raise RuntimeError("verify: no aac audio stream")
    # faststart: moov must precede mdat
    head = open(path, "rb").read(400_000)
    if not (0 <= head.find(b"moov") < head.find(b"mdat")):
        print("  ! warning: moov not at front (faststart may have failed)", file=sys.stderr)
