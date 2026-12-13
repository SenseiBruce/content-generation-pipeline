# Channels

`run_pipeline.py` makes Capital Architects, the finance news channel. Other
channels run through `run_channel.py` and the script-to-video studio
(`studio/`), so they share its voices, image providers, motion and captions.

## Psychology Shorts (`psych`)

Ported from the video-studio repo (a Node and Remotion project). What came over:

| video-studio | here |
| --- | --- |
| Google Trends (US) topic scraping | `channels/topics.py`, which may also decline a trend |
| `script-gen.js`, 4 beats of a 50-second script | `channels/scriptwriter.py` |
| 110 concept compositions | the concept list in `channels/psych.py` |
| voice "nova" (OpenAI) | `en-US-AriaNeural` on Edge, `nova` on OpenAI; change with `PSYCH_VOICE` |
| AI images, Ken Burns, captions (the V6 approach) | the studio, unchanged |
| 82 `list_*` / `count_*` vault scripts | `run_channel.py --vault <folder>` |

The hand-animated Remotion scenes were not ported. The studio's AI images with
slow camera motion cover the same ground, and video-studio's own latest
renderer had moved to that approach.

### How a run works

1. **Topic.** With `OPENROUTER_API_KEY` set, today's US trending searches and
   the unused concepts go to the model, which picks a trend only if it has an
   honest link to a concept (no tragedies, crimes, elections, medical news or
   real people's private lives). Otherwise, or offline, the next unused concept
   is taken. `--topic` skips this.
2. **Script.** Four beats: hook (0-10s), context (10-25s), transformation
   (25-40s), call to action (40-50s), each with an image prompt and on-screen
   words. The prompt rules out diagnosis, cures, medication and manipulation.
   Without a key a plain template script is used, which is fine for a preview.
3. **Plan and render.** The script becomes a studio `VideoPlan` in the
   channel's look, then `studio.run.render` makes the video.
4. **Output.** `data/channels/psych/videos/<slug>/` gets the studio's files plus
   `script.json` and `metadata.json`. The topic is recorded in
   `data/channels/psych/state.json` only after a full render, so `--plan-only`
   never uses one up.

### Old video-studio scripts

Both of video-studio's script shapes are read:

* scene scripts (`title`, `hook`, `script`, `call_to_action`, `scenes[]` with
  `time`, `text`, `overlayConcepts`, `imagePrompt`), and
* timed-prompt scripts (`visual_prompts: ["0-10s: ..."]`, `voiceover_tone`,
  `hashtags`, `keywords`), from `.json` or `src/script.ts`.

```bash
python3 run_channel.py --vault ../video-studio/vault/scripts
python3 run_channel.py psych --from-video-studio ../video-studio/script.json --plan-only
```

### Not done yet

* **Upload.** The publisher signs in to one YouTube channel. Uploading
  Psychology Shorts needs a second OAuth token for that channel; until then,
  upload by hand using `metadata.json`.
* **Schedule.** `metadata.json` carries suggested publish slots (12:00, 15:00
  and 19:00 New York time), but nothing runs `run_channel.py` on a timer yet.

## Adding a channel

Write a `Channel` in `channels/<key>.py` (audience, niche, look, script brief,
voices, tags, concept list, time zone) and add it to `CHANNELS` in
`channels/__init__.py`. `<KEY>_CHANNEL_NAME` and `<KEY>_VOICE` override the
name and voice from `.env`.
