"""Thumbnail stage, ported from IntelliThumb (the Google-AI-Studio repo).

Two steps, as in IntelliThumb:

1. **Design.** Gemini looks at a frame and the title and answers in IntelliThumb's
   "TOON" format: text colour, outline, shadow, font, filters, palette, a 1-10
   aesthetic score and an optional call-to-action style. Without
   ``GEMINI_API_KEY`` (or when the call fails) a local design is derived from the
   image's own colours, so the stage always produces a thumbnail.
2. **Render.** Pillow applies the filters, writes the title as large as it fits
   in the calmest third of the frame (the band with the least detail, so text
   does not cover the subject), with a thick outline and drop shadow, and adds
   the CTA box if asked. Rendering locally keeps the title spelled exactly right.

The words drawn are short thumbnail text, not the whole video title: a few words
read at a glance on a phone, while a 10-word title shrinks to small print. The
text is, in order: what the caller gives (``--text``, a script's
``thumbnail_text``), Gemini's suggestion (checked so it brings in no number the
title doesn't have), or the title's own headline part, cut at a colon, dash or
bracket ("RBI Repo Rate Cut: What It Means for Your EMI" -> "RBI Repo Rate Cut").

Outputs ``thumbnail.jpg`` plus ``thumbnail.json`` (the design and where it came
from). Run on its own with::

    python3 -m studio.thumbnail frame.png "Why Gold Keeps Rising" --out thumb.jpg
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import textwrap
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image, ImageColor, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageStat
from pydantic import BaseModel, Field

from pipeline import http_client
from pipeline.logger import get_logger

log = get_logger("thumbnail")

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_MODEL = "gemini-2.5-flash"

# YouTube's recommended custom thumbnail is 1280x720; other shapes keep that scale.
SIZES = {"16:9": (1280, 720), "9:16": (720, 1280), "1:1": (1080, 1080)}

FONT_CANDIDATES = [
    "Anton-Regular.ttf",
    "Impact.ttf",
    "impact.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Impact.ttf",
    "/Library/Fonts/Arial Bold.ttf",
    "C:/Windows/Fonts/impact.ttf",
    "DejaVuSans-Bold.ttf",
    "Arial Bold.ttf",
]

FONT_SCALE = {"medium": 0.6, "large": 0.8, "extra-large": 1.0, "huge": 1.0}

# Thumbnail text: at most this many words, which still reads at a glance.
MAX_TEXT_WORDS = 5
MAX_SUGGESTED_WORDS = 6


class CtaStyle(BaseModel):
    placement: str = "bottom right"
    text_color: str = "#FFFFFF"
    box_color: str = "#E50914"


class DesignSpec(BaseModel):
    """IntelliThumb's ``DesignMetadata``, in Python."""

    text_color: str = "#FFFFFF"
    text_shadow: str = "4px 4px 0 #000000"
    text_outline: str = "6px solid #000000"
    font_family: str = "Impact"
    font_weight: str = "900"
    font_size: str = "extra-large"
    image_filters: List[str] = Field(
        default_factory=lambda: ["increase-vibrance", "sharpen-details"]
    )
    aesthetic_score: int = 8
    aesthetic_reasoning: str = ""
    color_palette: List[str] = Field(default_factory=list)
    cta: Optional[CtaStyle] = None
    source: str = "local"
    # Gemini's suggested thumbnail words (IntelliThumb's title suggestion); "" if none.
    thumbnail_text: str = ""


# ── Design ───────────────────────────────────────────────────────────────────
def design_prompt(title: str, cta_text: str = "") -> str:
    """IntelliThumb's analysis prompt (TOON answer format)."""
    cta_ask = (
        f'7.  **Call to Action (CTA)**: Design a small but punchy CTA for "{cta_text}".'
        if cta_text
        else ""
    )
    cta_keys = (
        "ctaPlacementDescription: [description]\n"
        "ctaTextColor: [hex color code]\n"
        'ctaBoxColor: [hex or rgba color or "none"]'
        if cta_text
        else ""
    )
    return f"""You are an expert thumbnail designer for a top YouTube creator. Your goal is to create thumbnails that are impossible to ignore.
Analyze the provided image and the title "{title}".
Prioritize extreme color saturation, high contrast, and a 'larger-than-life' aesthetic. The text must be huge, bold, and pop off the screen.
Consider:
1.  **Image Analysis**: Main subject, background, and high-contrast zones for text.
2.  **Color Theory**: A 5-color vibrant palette. Suggest a bright text color that pops.
3.  **Typography**: A bold, thick, sans-serif font (like Impact or Anton), weight, and size.
4.  **Enhancements**: Filters like 'increase-vibrance' and 'sharpen'. A text shadow and a thick text outline are critical for readability.
5.  **Scoring & Reasoning**: An "aesthetic score" (1-10) with a brief, bulleted reasoning (use '*' for bullets).
6.  **Thumbnail Text**: 2 to 5 punchy words to print on the thumbnail instead of the full title. Use only words, names and numbers from the title; never invent a number or a claim.
{cta_ask}

Provide your analysis ONLY in the TOON format below. Each key MUST be on a new line. Do not output any other text.

--- TOON FORMAT ---
textColor: [hex color code]
textShadow: [css shadow value or "none"]
textOutline: [css outline value, e.g., "2px solid black"]
fontFamily: [font name]
fontWeight: [font weight]
fontSize: [relative size]
imageFilters: [semicolon; separated; list]
aestheticScore: [number from 1 to 10]
aestheticScoreReasoning: [brief explanation]
colorPalette: [comma, separated, list, of, 5, hex, codes]
thumbnailText: [2 to 5 words]
{cta_keys}
"""


def parse_toon(text: str) -> DesignSpec:
    """Parse a TOON answer, filling gaps with defaults (IntelliThumb's parseToonMetadata)."""
    data: dict[str, str] = {}
    for line in text.strip().splitlines():
        key, sep, value = line.partition(":")
        if sep:
            data[key.strip().strip("-* ")] = value.strip()

    try:
        score = int(data.get("aestheticScore", "8").split("/")[0].strip())
    except ValueError:
        score = 8
    filters = [f.strip() for f in data.get("imageFilters", "").split(";") if f.strip()]
    palette = [c.strip() for c in data.get("colorPalette", "").split(",") if c.strip()]
    cta = None
    if data.get("ctaPlacementDescription"):
        cta = CtaStyle(
            placement=data["ctaPlacementDescription"],
            text_color=data.get("ctaTextColor") or "#FFFFFF",
            box_color=data.get("ctaBoxColor") or "none",
        )
    return DesignSpec(
        text_color=data.get("textColor") or "#FFFFFF",
        text_shadow=data.get("textShadow") or "none",
        text_outline=data.get("textOutline") or "6px solid #000000",
        font_family=data.get("fontFamily") or "Impact",
        font_weight=data.get("fontWeight") or "900",
        font_size=data.get("fontSize") or "extra-large",
        image_filters=filters or ["increase-vibrance", "sharpen-details"],
        aesthetic_score=max(1, min(score, 10)),
        aesthetic_reasoning=data.get("aestheticScoreReasoning", ""),
        color_palette=palette,
        cta=cta,
        source="gemini",
        thumbnail_text=data.get("thumbnailText", "").strip().strip("\"'[]").strip(),
    )


def analyze_with_gemini(image_path: Path, title: str, cta_text: str = "") -> DesignSpec:
    key = os.getenv("GEMINI_API_KEY", "")
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not set")
    model = os.getenv("THUMBNAIL_MODEL", DEFAULT_MODEL)
    with Image.open(image_path) as img:
        frame = img.convert("RGB")
        frame.thumbnail((1024, 1024))
        tmp = image_path.with_name(image_path.stem + ".analysis.jpg")
        frame.save(tmp, "JPEG", quality=88)
    try:
        b64 = base64.b64encode(tmp.read_bytes()).decode()
    finally:
        tmp.unlink(missing_ok=True)
    resp = http_client.post(
        GEMINI_URL.format(model=model),
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
        json={
            "contents": [
                {
                    "parts": [
                        {"inlineData": {"mimeType": "image/jpeg", "data": b64}},
                        {"text": design_prompt(title, cta_text)},
                    ]
                }
            ]
        },
        timeout=90,
    )
    resp.raise_for_status()
    parts = resp.json()["candidates"][0]["content"]["parts"]
    text = "\n".join(p.get("text", "") for p in parts)
    if "textColor" not in text:
        raise RuntimeError("Gemini answer had no design")
    return parse_toon(text)


def _hex(rgb: Tuple[int, int, int]) -> str:
    return "#{:02X}{:02X}{:02X}".format(*rgb)


def local_design(image: Image.Image) -> DesignSpec:
    """Pick a punchy text colour that contrasts with the picture, no network needed."""
    small = image.convert("RGB").resize((64, 64))
    quant = small.quantize(colors=5)
    raw_palette = quant.getpalette() or []
    colours = [tuple(raw_palette[i : i + 3]) for i in range(0, 15, 3) if len(raw_palette) >= i + 3]
    brightness = ImageStat.Stat(small.convert("L")).mean[0]
    # Yellow reads on almost anything; on very bright frames use white with a heavy outline.
    text = "#FFE600" if brightness < 170 else "#FFFFFF"
    return DesignSpec(
        text_color=text,
        color_palette=[_hex((c[0], c[1], c[2])) for c in colours],
        aesthetic_reasoning="Local design: high-contrast yellow or white title with black outline.",
        source="local",
    )


def design(image_path: Path, title: str, cta_text: str = "", use_ai: bool = True) -> DesignSpec:
    if use_ai and os.getenv("GEMINI_API_KEY"):
        try:
            return analyze_with_gemini(image_path, title, cta_text)
        except Exception as exc:  # noqa: BLE001 - any failure falls back to the local design
            log.warning("Gemini thumbnail design failed (%s); using local design.", exc)
    with Image.open(image_path) as img:
        spec = local_design(img)
    if cta_text:
        spec.cta = CtaStyle()
    return spec


# ── Thumbnail text ───────────────────────────────────────────────────────────
_HASHTAG = re.compile(r"(?<!\w)#\w+")
# Letters, digits, spaces and the punctuation a headline uses; drops emoji and symbols.
_NOT_HEADLINE = re.compile(r"[^\w\s'’%$₹€£?!&:|,.()\[\]+\-–—/]")
_BRACKETS = re.compile(r"\s*[(\[][^)\]]*[)\]]")
_SEPARATORS = re.compile(r"\s*(?::|\||\s[-–—]\s)\s*")
_EDGE_PUNCT = " ,.:;-–—|"


def _tidy(text: str) -> str:
    text = _NOT_HEADLINE.sub("", _HASHTAG.sub("", text))
    return re.sub(r"\s+", " ", text).strip(_EDGE_PUNCT)


def short_text(title: str, max_words: int = MAX_TEXT_WORDS) -> str:
    """The title's headline part, for the thumbnail, without calling any model.

    A title of ``max_words`` words or fewer is kept whole. A longer one is cut at
    a colon, a spaced dash or a bar, and bracketed asides are dropped; the first
    part of 2 to ``max_words`` words wins, else a one-word part (a concept name).
    With no such part the whole title is kept, since cutting a sentence midway
    would change what it says.
    """
    clean = _tidy(title) or title.strip()
    if len(clean.split()) <= max_words:
        return clean
    unbracketed = _tidy(_BRACKETS.sub("", clean)) or clean
    if len(unbracketed.split()) <= max_words:
        return unbracketed
    parts = [_tidy(p) for p in _SEPARATORS.split(unbracketed)]
    parts = [p for p in parts if p]
    for wanted in (range(2, max_words + 1), range(1, 2)):
        for part in parts:
            if len(part.split()) in wanted:
                return part
    return unbracketed


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:[.,]\d+)*", text))


def usable_suggestion(suggestion: str, source: str, who: str = "Gemini's") -> str:
    """A model's thumbnail words if they are short and bring in no number ``source`` lacks.

    ``source`` is what the video actually says: the title for Gemini, the title
    and narration for a script writer's ``thumbnail_text``.
    """
    text = _tidy(suggestion)
    words = text.split()
    if not words or len(words) > MAX_SUGGESTED_WORDS or len(text) > 40:
        return ""
    if not _numbers(text) <= _numbers(source):
        log.info("Ignoring %s thumbnail text %r: a number the video doesn't say.", who, text)
        return ""
    return text


def script_text(suggestion: str, title: str, narration: str) -> str:
    """A script writer's ``thumbnail_text``, checked like Gemini's against what is said."""
    if not suggestion.strip():
        return ""
    return usable_suggestion(suggestion, f"{title} {narration}", "the script's")


def choose_text(title: str, spec: DesignSpec, given: str = "") -> Tuple[str, str]:
    """``(text, where it came from)``: the caller's words, Gemini's, or the title's headline."""
    if given.strip():
        return given.strip(), "given"
    suggested = usable_suggestion(spec.thumbnail_text, title) if spec.thumbnail_text else ""
    if suggested:
        return suggested, "gemini"
    short = short_text(title)
    return short, ("title" if short == (_tidy(title) or title.strip()) else "headline")


# ── Render ───────────────────────────────────────────────────────────────────
def _colour(value: str, fallback: Tuple[int, int, int]) -> Tuple[int, int, int]:
    """Read a colour from a CSS-ish value such as ``#FFF`` or ``2px solid black``."""
    value = (value or "").strip()
    if value.lower() in ("", "none", "transparent"):
        return fallback
    for token in reversed(value.replace(",", " ").split()):
        try:
            rgb = ImageColor.getrgb(token)
        except ValueError:
            continue
        return (rgb[0], rgb[1], rgb[2])
    return fallback


def _px(value: str, default: int) -> int:
    for token in (value or "").replace(",", " ").split():
        if token.endswith("px"):
            try:
                return int(float(token[:-2]))
            except ValueError:
                continue
    return default


def _cover(image: Image.Image, size: Tuple[int, int]) -> Image.Image:
    w, h = size
    src_w, src_h = image.size
    scale = max(w / src_w, h / src_h)
    resized = image.resize((max(w, round(src_w * scale)), max(h, round(src_h * scale))))
    left = (resized.width - w) // 2
    top = (resized.height - h) // 2
    return resized.crop((left, top, left + w, top + h))


def apply_filters(image: Image.Image, filters: List[str]) -> Image.Image:
    out = image
    for name in (f.lower() for f in filters):
        if "vibran" in name or "saturat" in name:
            out = ImageEnhance.Color(out).enhance(1.35)
        elif "sharp" in name:
            out = out.filter(ImageFilter.UnsharpMask(radius=2, percent=120, threshold=3))
        elif "contrast" in name:
            out = ImageEnhance.Contrast(out).enhance(1.2)
        elif "bright" in name or "exposure" in name:
            out = ImageEnhance.Brightness(out).enhance(1.1)
        elif "vignette" in name:
            out = _vignette(out)
    return out


def _vignette(image: Image.Image) -> Image.Image:
    mask = Image.new("L", image.size, 0)
    draw = ImageDraw.Draw(mask)
    w, h = image.size
    draw.ellipse((-w * 0.15, -h * 0.15, w * 1.15, h * 1.15), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(min(w, h) // 6))
    dark = ImageEnhance.Brightness(image).enhance(0.55)
    return Image.composite(image, dark, mask)


def calmest_band(image: Image.Image) -> int:
    """Index (0 top, 1 middle, 2 bottom) of the third with the least detail."""
    edges = image.convert("L").resize((160, 160)).filter(ImageFilter.FIND_EDGES)
    scores = []
    for i in range(3):
        band = edges.crop((0, i * 53, 160, (i + 1) * 53))
        scores.append(ImageStat.Stat(band).mean[0])
    # The subject is usually centred, so the middle wins only when it is far calmer.
    scores[1] *= 2.0
    return min(range(3), key=lambda i: (scores[i], i == 1))


def load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    custom = os.getenv("THUMBNAIL_FONT", "")
    for candidate in ([custom] if custom else []) + FONT_CANDIDATES:
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _wrap(title: str, chars: int) -> List[str]:
    return textwrap.wrap(title.upper(), width=max(chars, 4)) or [title.upper()]


def fit_title(
    title: str, box: Tuple[int, int], scale: float = 1.0
) -> Tuple[List[str], ImageFont.FreeTypeFont | ImageFont.ImageFont]:
    """Largest font and line split (at most 3 lines) that fits ``box``."""
    box_w, box_h = box
    best: Optional[Tuple[List[str], ImageFont.FreeTypeFont | ImageFont.ImageFont]] = None
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    for lines_wanted in (1, 2, 3):
        chars = max(len(title) // lines_wanted + 2, 4)
        lines = _wrap(title, chars)
        while len(lines) > 3:  # never drop words: widen the lines instead
            chars += 2
            lines = _wrap(title, chars)
        size = int(box_h / max(len(lines), 1) * 0.9 * scale)
        while size > 18:
            font = load_font(size)
            widths = [probe.textlength(line, font=font) for line in lines]
            height = len(lines) * size * 1.08
            if max(widths) <= box_w and height <= box_h:
                break
            size -= 4
        font = load_font(size)
        if best is None or getattr(font, "size", 0) > getattr(best[1], "size", 0):
            best = (lines, font)
    assert best is not None
    return best


def render(
    image_path: Path,
    title: str,
    spec: DesignSpec,
    out: Path,
    size: Tuple[int, int] = SIZES["16:9"],
    cta_text: str = "",
) -> Path:
    with Image.open(image_path) as src:
        canvas = _cover(src.convert("RGB"), size)
    canvas = apply_filters(canvas, spec.image_filters)
    w, h = canvas.size
    band = calmest_band(canvas)
    margin = int(w * 0.05)
    band_h = int(h * 0.36)
    top = {0: int(h * 0.04), 1: (h - band_h) // 2, 2: h - band_h - int(h * 0.04)}[band]
    scale = FONT_SCALE.get(spec.font_size.lower().strip(), 1.0)
    lines, font = fit_title(title, (w - 2 * margin, band_h), scale)
    font_size = getattr(font, "size", 40)

    draw = ImageDraw.Draw(canvas)
    fill = _colour(spec.text_color, (255, 230, 0))
    outline_col = _colour(spec.text_outline, (0, 0, 0))
    stroke = max(_px(spec.text_outline, 6), 2) * font_size // 80 + 2
    shadow_off = _px(spec.text_shadow, 4) if spec.text_shadow.lower() != "none" else 0
    shadow_off = shadow_off * font_size // 60
    line_h = int(font_size * 1.08)
    y = top + (band_h - line_h * len(lines)) // 2
    for line in lines:
        x = (w - draw.textlength(line, font=font)) // 2
        if shadow_off:
            draw.text(
                (x + shadow_off, y + shadow_off),
                line,
                font=font,
                fill=(0, 0, 0),
                stroke_width=stroke,
                stroke_fill=(0, 0, 0),
            )
        draw.text((x, y), line, font=font, fill=fill, stroke_width=stroke, stroke_fill=outline_col)
        y += line_h

    if cta_text:
        _draw_cta(canvas, cta_text, spec.cta or CtaStyle(), avoid_band=band)

    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out, "JPEG", quality=90, optimize=True)
    # YouTube rejects custom thumbnails over 2 MB.
    quality = 85
    while out.stat().st_size > 2_000_000 and quality > 40:
        canvas.save(out, "JPEG", quality=quality, optimize=True)
        quality -= 10
    return out


def _draw_cta(canvas: Image.Image, text: str, style: CtaStyle, avoid_band: int) -> None:
    w, h = canvas.size
    draw = ImageDraw.Draw(canvas)
    font = load_font(max(h // 16, 18))
    pad = max(h // 60, 6)
    text = text.upper()
    tw = int(draw.textlength(text, font=font))
    th = getattr(font, "size", 20)
    place = style.placement.lower()
    right = "left" not in place
    at_top = "top" in place and avoid_band != 0
    if avoid_band == 2:
        at_top = True
    x = w - tw - 2 * pad - w // 30 if right else w // 30
    y = h // 30 if at_top else h - th - 3 * pad - h // 30
    box = _colour(style.box_color, (0, 0, 0))
    if style.box_color.lower() not in ("none", "transparent", ""):
        draw.rounded_rectangle((x, y, x + tw + 2 * pad, y + th + 2 * pad), radius=pad, fill=box)
    draw.text(
        (x + pad, y + pad // 2),
        text,
        font=font,
        fill=_colour(style.text_color, (255, 255, 255)),
        stroke_width=2,
        stroke_fill=(0, 0, 0),
    )


def make_thumbnail(
    image_path: Path,
    title: str,
    out: Path,
    aspect: str = "16:9",
    cta_text: str = "",
    use_ai: bool = True,
    text: str = "",
) -> Path:
    """Design and render a thumbnail; writes ``out`` and ``out`` with a .json suffix.

    ``title`` is the video's title, which Gemini reads; ``text`` is what to print,
    if the caller already knows (else see :func:`choose_text`).
    """
    spec = design(image_path, title, cta_text, use_ai=use_ai)
    words, text_source = choose_text(title, spec, text)
    render(image_path, words, spec, out, SIZES.get(aspect, SIZES["16:9"]), cta_text)
    out.with_suffix(".json").write_text(
        json.dumps(
            {
                "title": title,
                "text": words,
                "text_source": text_source,
                "source_image": str(image_path),
                **spec.model_dump(),
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    log.info(
        "Thumbnail '%s' (%s design, score %d): %s",
        words,
        spec.source,
        spec.aesthetic_score,
        out,
    )
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Make a YouTube thumbnail from a frame and a title.")
    p.add_argument("image", type=Path)
    p.add_argument("title")
    p.add_argument("--out", type=Path, default=Path("thumbnail.jpg"))
    p.add_argument("--aspect", default="16:9", choices=sorted(SIZES))
    p.add_argument("--cta", default="", help='optional call to action, e.g. "Watch now"')
    p.add_argument("--no-ai", action="store_true", help="skip Gemini; use the local design")
    p.add_argument(
        "--text", default="", help="words to print (default: a short headline from the title)"
    )
    args = p.parse_args(argv)
    make_thumbnail(
        args.image, args.title, args.out, args.aspect, args.cta, not args.no_ai, args.text
    )
    print(args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
