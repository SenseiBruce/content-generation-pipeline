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
2. **Words.** The thumbnail carries a few words, not the whole title: a
   10-word title shrinks to small print on a phone, while two to five words
   read at a glance. The words are, first found:
   * what you give: `--thumb-text` on `make_video.py` or `--text` on
     `studio.thumbnail`, used as written;
   * a script's `thumbnail_text` (the finance and Psychology Shorts script
     writers now ask the model for one), used only if it is six words or fewer
     and has no number that the title, narration or captions don't have;
   * Gemini's suggestion, asked for in the same design call, with the same
     check against the title. So a thumbnail never shows a figure the video
     doesn't;
   * the title's headline part: a title over five words is cut at a colon, a
     spaced dash or a bar, and bracketed asides are dropped ("RBI Repo Rate
     Cut: What It Means for Your EMI" becomes "RBI REPO RATE CUT"). A long title
     with no such break is kept whole rather than cut mid-sentence.

   Hashtags and emoji are left off. `thumbnail.json` records the words under
   `text` and where they came from under `text_source` (`given` for yours or
   the script's, `gemini`, `headline` or `title`).
3. **Render.** Pillow applies the filters (vibrance, sharpen, contrast,
   brightness, vignette), then writes the words in capitals, as large as it
   fits on up to three lines, in the calmest third of the frame so it does not
   cover the subject. IntelliThumb asked an image model to draw the text; drawing
   it locally keeps every letter of the title correct.

Sizes follow the video: 1280x720 for 16:9, 720x1280 for 9:16 Shorts and
1080x1080 for square. Files stay under YouTube's 2 MB limit.

## Where thumbnails appear

| Entry point | Output |
|---|---|
| `make_video.py` | `data/videos/<slug>/thumbnail.jpg` and `thumbnail.json` (`--no-thumbnail` to skip, `--cta "New"` for a badge, `--thumb-text "Rate cut"` for your own words) |
| `run_pipeline.py`, `rerun_approved.py` | `data/output/<hash>_final_thumbnail.jpg`, set on the YouTube video after upload |
| `python3 -m studio.thumbnail frame.png "Title" --out thumb.jpg` | one thumbnail by hand (`--aspect`, `--cta`, `--no-ai`, `--text`) |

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

IntelliThumb's thumbnail-text suggestion is now in (see **Words** above). Its
CTA suggestions, its image-edit step and its YouTube Analytics strategy view are
left for later; the analytics view fits the
roadmap's analytics feedback step.
