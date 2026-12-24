# What each video costs

Every render (`make_video.py` and `run_channel.py`) writes `cost.json` next to
`final.mp4`, and a short `cost` block into `timeline.json`.

```json
{
  "currency": "USD",
  "this_run": 0.94,
  "full_render": 1.12,
  "by_stage": {"images": 0.16, "motion": 0.86, "voice": 0.1},
  "cached_items": 2,
  "unpriced": [],
  "items": [{"stage": "motion", "provider": "kling-1080p", "scene": 1, "units": 6.0, "unit": "second", "price": 0.112, "cost": 0.672, "cached": false}]
}
```

* `this_run` is what this render paid for. Scenes reused from the cache (an
  unchanged voice line, image or motion clip) cost nothing.
* `full_render` is what the same video costs from scratch.
* `unpriced` lists providers with no known price. They are never counted as $0
  silently.

Script-writing and art-direction LLM calls are not counted; they are a few cents
at most next to images and motion.

## Before rendering

`--sample 1` renders just the first scene, the cheapest way to see a real result
(see [script-to-video.md](script-to-video.md), "Trying one scene first").

```bash
python3 make_video.py my_script.txt --estimate              # price it, make nothing
python3 make_video.py my_script.txt --max-cost 2            # refuse if estimated over $2
python3 run_channel.py psych --max-cost 1
```

`STUDIO_MAX_COST=2` in `.env` sets the same limit for every render. The check
prices the whole video from scratch with the providers that would run, so it
errs on the safe side, and it happens before any voice, image or motion call.
With a limit set, a provider without a price also stops the render, because
the limit can't be checked.

Motion is billed for the seconds the provider generates, not the scene length:
Kling 3.0 rounds each scene up to whole seconds (at least 3), and fal's Wan 2.2
bills `frames / 16` seconds.

## Totals

```bash
python3 scripts/video_costs.py            # every video in data/videos and data/channels
python3 scripts/video_costs.py --json
```

## Prices

`studio/rates.json` holds the prices, checked on 2026-12-13 against each
provider's pricing page (Kling again on 2026-12-23):

| Stage | Provider | Price |
|---|---|---|
| Voice | Edge, Kokoro, Voicebox, silent | free |
| Voice | ElevenLabs Multilingual v2/v3 | $0.08 per 1,000 characters |
| Voice | ElevenLabs Flash/Turbo (`ELEVENLABS_MODEL`) | $0.04 per 1,000 characters |
| Voice | OpenAI gpt-4o-mini-tts | about $0.015 per minute (OpenAI bills audio tokens; this is the widely reported figure) |
| Images | Pollinations, placeholder | free |
| Images | Runware FLUX.1 dev | about $0.006 per image |
| Images | fal FLUX.1 dev | $0.025 per megapixel, rounded up (1 MP for 9:16 and 16:9, 2 MP for 1:1) |
| Images | OpenAI gpt-image-1 | $0.063 (medium quality, portrait) |
| Images | Gemini 2.5 Flash Image | $0.039 |
| Images | Kling Image 3.0 | $0.028 at 1K or 2K |
| Motion | Ken Burns, moving layers | free |
| Motion | fal Wan 2.2 | $0.08 per second at 720p, $0.04 at 480p |
| Motion | Kling 3.0, audio off | $0.084 per second at 720p, $0.112 at 1080p (default), $0.42 at 4K |

Each price is for the provider's default model. If you switch model with
`OPENAI_IMAGE_MODEL`, `STUDIO_FAL_IMAGE_MODEL`, `KLING_VIDEO_MODEL` and the like,
that provider is reported under `<provider>@<model>` (for example
`openai@gpt-image-1.5`) with no price until you add one, so a pricier model is
never counted at the default's rate.

Prices change. To use your own, write a file in the same shape with only the
entries you want to change, and point `STUDIO_RATES` at it:

```json
{"images": {"kling": {"unit": "image", "price": 0.035},
            "openai@gpt-image-1.5": {"unit": "image", "price": 0.05}}}
```
