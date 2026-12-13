# Thumbnails

Every video now gets a YouTube thumbnail. The stage is a Python port of
IntelliThumb (the `Google-AI-Studio` repo), which replaces the separate
`youtube-thumbnail-genertor` service.

## How it works

1. **Design.** The hook scene's image and the title go to Gemini
   (`gemini-2.5-flash`, or `THUMBNAIL_MODEL`) with IntelliThumb's prompt. Gemini
   answers in IntelliThumb's TOON format: text colour, shadow, outline, font,
   image filters, a 5-colour palette, a 1-10 aesthetic score with reasons, and a
   call-to-action style when one is asked for.
   Without `GEMINI_API_KEY`, or if the call fails, a local design is used: a
   yellow or white title (whichever contrasts with the frame) with a thick
   black outline.
2. **Render.** Pillow applies the filters (vibrance, sharpen, contrast,
   brightness, vignette), then writes the title in capitals, as large as it
   fits on up to three lines, in the calmest third of the frame so it does not
   cover the subject. IntelliThumb asked an image model to draw the text; drawing
   it locally keeps every letter of the title correct.

Sizes follow the video: 1280x720 for 16:9, 720x1280 for 9:16 Shorts and
1080x1080 for square. Files stay under YouTube's 2 MB limit.

## Where thumbnails appear

| Entry point | Output |
|---|---|
| `make_video.py` | `data/videos/<slug>/thumbnail.jpg` and `thumbnail.json` (`--no-thumbnail` to skip, `--cta "New"` for a badge) |
| `run_pipeline.py`, `rerun_approved.py` | `data/output/<hash>_final_thumbnail.jpg`, set on the YouTube video after upload |
| `python3 -m studio.thumbnail frame.png "Title" --out thumb.jpg` | one thumbnail by hand (`--aspect`, `--cta`, `--no-ai`) |

`thumbnail.json` records the design and whether it came from Gemini or the
local fallback.

YouTube accepts custom thumbnails only on verified channels. If it refuses, the
publisher logs a warning and the upload still counts as a success.

## Settings

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | empty | turns on the Gemini design step |
| `THUMBNAIL_MODEL` | `gemini-2.5-flash` | `gemini-2.5-pro` for a deeper look |
| `THUMBNAIL_FONT` | Impact, then DejaVu Sans Bold | path to a bold font such as Anton |

## Not ported (yet)

IntelliThumb's title and CTA suggestions, its image-edit step and its YouTube
Analytics strategy view are left for later; the analytics view fits the
roadmap's analytics feedback step.
