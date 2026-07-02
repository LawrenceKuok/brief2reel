"""Frame rendering for brief2reel.

Every text overlay is drawn with Pillow rather than ffmpeg's ``drawtext``. Many
Homebrew ffmpeg builds ship *without* libfreetype, so ``drawtext`` silently
isn't available — rendering type in Pillow sidesteps that entirely and gives
pixel-level control over kerning, shadows and gradients.
"""
from __future__ import annotations

import os
from PIL import Image, ImageDraw, ImageFont, ImageFilter

# ---- fonts -------------------------------------------------------------------

# Reasonable cross-platform fallbacks. A brief's theme can override these with
# any .ttf/.ttc path; if a path is missing we fall back to Pillow's default so
# the tool never hard-crashes on a machine without these exact fonts.
_FONT_CANDIDATES = {
    "serif": [
        "/System/Library/Fonts/NewYork.ttf",           # macOS
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        "/Library/Fonts/Georgia.ttf",
    ],
    "sans": [
        "/System/Library/Fonts/SFNS.ttf",               # macOS
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ],
}


def _first_existing(paths: list[str]) -> str | None:
    return next((p for p in paths if os.path.exists(p)), None)


def load_font(kind_or_path: str, size: int) -> ImageFont.FreeTypeFont:
    """Load a font by role ("serif"/"sans") or by explicit path, with fallbacks."""
    path = kind_or_path
    if kind_or_path in _FONT_CANDIDATES:
        path = _first_existing(_FONT_CANDIDATES[kind_or_path])
    try:
        if path and os.path.exists(path):
            return ImageFont.truetype(path, size)
    except Exception:
        pass
    try:
        return ImageFont.truetype("DejaVuSans.ttf", size)  # Pillow bundles this
    except Exception:
        return ImageFont.load_default()


# ---- colour helpers ----------------------------------------------------------

def hex_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _rgba(h: str, a: int = 255) -> tuple[int, int, int, int]:
    return (*hex_rgb(h), a)


# ---- primitives --------------------------------------------------------------

def gradient(w: int, h: int, top: str, bottom: str) -> Image.Image:
    t, b = hex_rgb(top), hex_rgb(bottom)
    col = Image.new("RGB", (1, h))
    for y in range(h):
        f = y / max(h - 1, 1)
        col.putpixel((0, y), tuple(int(t[i] + (b[i] - t[i]) * f) for i in range(3)))
    return col.resize((w, h)).convert("RGBA")


def warm_background(w: int, h: int, theme: dict) -> Image.Image:
    """A gradient with a soft off-centre glow — the base for text beats."""
    base = gradient(w, h, theme["bg_top"], theme["bg_bottom"])
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    r = int(w * 0.9)
    ImageDraw.Draw(glow).ellipse(
        [w // 2 - r, int(h * 0.36) - r, w // 2 + r, int(h * 0.36) + r],
        fill=_rgba(theme["accent"], 34),
    )
    return Image.alpha_composite(base, glow.filter(ImageFilter.GaussianBlur(int(w * 0.16))))


def _center_text(d, cx, cy, text, font, fill, shadow=(0, 0, 0, 150), dx=2, dy=3):
    box = d.textbbox((0, 0), text, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    x, y = cx - tw // 2 - box[0], cy - th // 2 - box[1]
    if shadow:
        d.text((x + dx, y + dy), text, font=font, fill=shadow)
    d.text((x, y), text, font=font, fill=fill)
    return tw, th


def _wrap(d, text, font, max_w):
    words, lines, cur = text.split(), [], ""
    for wd in words:
        trial = f"{cur} {wd}".strip()
        if d.textlength(trial, font=font) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur); cur = wd
    if cur:
        lines.append(cur)
    return lines


def _eyebrow(d, cx, y, text, theme, size):
    """Uppercase, letter-spaced accent label."""
    font = load_font(theme["font_sans"], size)
    text = text.upper()
    track = max(2, size // 6)
    widths = [d.textlength(ch, font=font) for ch in text]
    total = sum(widths) + track * (len(text) - 1)
    x = cx - total / 2
    for ch, wch in zip(text, widths):
        d.text((x, y), ch, font=font, fill=_rgba(theme["accent"]))
        x += wch + track


# ---- beat cards --------------------------------------------------------------

def _centered_message(im, w, h, theme, line, serif_size, eyebrow=None,
                      transparent=False, cy_frac=0.5):
    """Lay out an optional eyebrow + a (wrapped) headline as one vertically
    centred group, so the eyebrow never collides with multi-line text."""
    d = ImageDraw.Draw(im)
    serif = load_font(theme["font_serif"], int(w * serif_size))
    lines = _wrap(d, line, serif, int(w * 0.82))
    line_h = int(w * serif_size * 1.16)
    eb_size = int(w * 0.026)
    eb_gap = int(w * 0.05) if eyebrow else 0
    group_h = (eb_size + eb_gap if eyebrow else 0) + line_h * len(lines)
    top = int(h * cy_frac) - group_h // 2
    shadow = (0, 0, 0, 210) if transparent else (0, 0, 0, 150)
    if eyebrow:
        _eyebrow(d, w // 2, top, eyebrow, theme, eb_size)
        top += eb_size + eb_gap
    y = top + line_h // 2
    for ln in lines:
        _center_text(d, w // 2, y, ln, serif, _rgba(theme["text"]), shadow=shadow)
        y += line_h
    return im


def title_card(w, h, theme, line: str, eyebrow: str | None = None) -> Image.Image:
    im = warm_background(w, h, theme)
    return _centered_message(im, w, h, theme, line, 0.112, eyebrow)


def text_card(w, h, theme, line: str, eyebrow: str | None = None) -> Image.Image:
    im = warm_background(w, h, theme)
    return _centered_message(im, w, h, theme, line, 0.070, eyebrow)


def text_overlay(w, h, theme, line: str, eyebrow: str | None = None) -> Image.Image:
    """Transparent centred message (eyebrow + headline) to composite over an
    image/abstract beat, so the artwork shows through behind the type."""
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    return _centered_message(im, w, h, theme, line, 0.070, eyebrow, transparent=True)


def lower_third(w, h, theme, caption: str) -> Image.Image:
    """Transparent caption plate to overlay on image/video beats."""
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    font = load_font(theme["font_serif"], int(w * 0.05))
    lines = _wrap(d, caption, font, int(w * 0.78))
    lh = int(w * 0.062)
    block_h = lh * len(lines) + int(h * 0.05)
    bw = int(w * 0.86)
    bx, by = (w - bw) // 2, int(h * 0.80) - block_h // 2
    plate = Image.new("RGBA", (bw, block_h), (0, 0, 0, 0))
    ImageDraw.Draw(plate).rounded_rectangle([0, 0, bw, block_h], radius=int(w * 0.04),
                                            fill=(8, 6, 4, 170))
    im.alpha_composite(plate, (bx, by))
    y = by + int(h * 0.025) + lh // 2
    for ln in lines:
        _center_text(d, w // 2, y, ln, font, _rgba(theme["text"]), dx=1, dy=2)
        y += lh
    return im


def endcard(w, h, theme, line: str, sub: str | None = None, logo: str | None = None) -> Image.Image:
    im = warm_background(w, h, theme)
    d = ImageDraw.Draw(im)
    cy = int(h * 0.42)
    if logo and os.path.exists(logo):
        lg = Image.open(logo).convert("RGBA")
        s = int(w * 0.24)
        lg.thumbnail((s, s))
        im.alpha_composite(lg, ((w - lg.width) // 2, cy - lg.height // 2))
        cy = int(h * 0.56)
    _center_text(d, w // 2, cy, line, load_font(theme["font_serif"], int(w * 0.10)), _rgba(theme["text"]))
    if sub:
        _center_text(d, w // 2, cy + int(w * 0.09), sub,
                     load_font(theme["font_sans"], int(w * 0.032)), _rgba(theme["accent"]), shadow=None)
    return im


# ---- generated demo art (keeps the sample 100% original / dependency-free) ---

def abstract_beat(w, h, theme, seed: int) -> Image.Image:
    """A warm abstract backdrop generated from the theme — used by the demo so
    the repo ships with zero third-party footage."""
    import random
    rnd = random.Random(seed)
    im = gradient(w, h, theme["bg_bottom"], theme["bg_top"])
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dr = ImageDraw.Draw(layer)
    for _ in range(5):
        cx, cy = rnd.randint(0, w), rnd.randint(0, h)
        r = rnd.randint(int(w * 0.2), int(w * 0.6))
        a = rnd.randint(18, 46)
        dr.ellipse([cx - r, cy - r, cx + r, cy + r], fill=_rgba(theme["accent"], a))
    layer = layer.filter(ImageFilter.GaussianBlur(int(w * 0.12)))
    im = Image.alpha_composite(im, layer)
    # subtle vignette
    vig = Image.new("L", (w, h), 0)
    ImageDraw.Draw(vig).ellipse([-int(w * .2), -int(h * .1), int(w * 1.2), int(h * 1.1)], fill=255)
    vig = vig.filter(ImageFilter.GaussianBlur(int(w * 0.2)))
    dark = Image.new("RGBA", (w, h), (0, 0, 0, 150))
    dark.putalpha(Image.eval(vig, lambda p: 150 - int(p * 0.6)))
    return Image.alpha_composite(im, dark)
