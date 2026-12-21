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

### Uploading

Each channel signs in to YouTube with its own login, kept apart from the
finance channel's `youtube_token.json`:

```bash
python3 auth_youtube.py --channel psych       # once; writes data/channels/psych/youtube_token.json
python3 run_channel.py psych --upload         # render, then upload
python3 run_channel.py psych --publish data/channels/psych/videos/<slug>   # upload one already made
```

In the browser, sign in with the Google account that owns Psychology Shorts and,
for a brand channel, pick it when Google asks which channel to use.
`PSYCH_YOUTUBE_TOKEN` points to the login file if you keep it elsewhere; a
channel set to the finance channel's file is refused, so a psychology video can
never land on Capital Architects.

The video goes up private and is scheduled for the channel's next free publish
slot (12:00, 15:00 or 19:00 New York time, daylight saving included) from
tomorrow on, skipping slots already taken by scheduled videos. Title,
description and tags come from `metadata.json`, and `thumbnail.jpg` is set when
YouTube allows it. `upload.json` in the video folder records the video id and
publish time; a folder with one is never uploaded again. With `--upload` and no
login, the run stops before rendering and says how to sign in.

### Captions

Every upload also gets the video's own `captions.srt` as its English caption
track on YouTube. Those captions come from the voice's word timings, so names,
numbers and terms are spelled the way the script wrote them, where YouTube's
automatic captions often get them wrong, and YouTube can read the words for
search. `upload.json` notes the outcome under `captions` (`added`, `exists` or
`failed`). A refusal never fails the upload.

```bash
python3 run_channel.py psych --add-captions   # the same for uploads made before this
```

`--add-captions` goes through every upload whose `upload.json` doesn't say
`added` or `exists`, skips a video that already has an uploaded English track
(YouTube's automatic one doesn't count) and prints a count at the end. It uses
the same login and permission as uploading. Each track costs 400 of the
YouTube API's 10,000 daily quota units (an upload costs 1,600).

The finance channel (`run_pipeline.py`, `rerun_approved.py --upload`) does the
same with the stitcher's `<hash>_<name>_final.srt`, or with OpenLens's own
subtitles when the OpenLens cut is the video that went up. Set
`UPLOAD_CAPTIONS=0` to leave its uploads on YouTube's automatic captions, for
instance on a day the quota is tight.

### Results

```bash
python3 run_channel.py psych --stats          # fetch each upload's results and print the ranking
```

This reads every `upload.json` under `data/channels/psych/`, asks YouTube for
each video's views, likes and comments and, when the login allows it, the
average share of the video people watched (YouTube Analytics). It writes
`stats.json` in each video folder (with a history of every fetch) and
`data/channels/psych/performance.json` for the channel. Every `--upload` run
does the same before it picks a topic; if that fails, the video is still made.

Score per video: views x share watched, plus 5 per like and 10 per comment.
Without a watch share the channel's average is used (50% if none is known).
Videos scheduled but not public yet are listed but not ranked.

With results for at least three concepts, the topic picker is told the best
and weakest concepts and leans toward the first. When every concept has been
made, the next cycle starts with the best performers. Results older than 30
days are ignored.

Watch share needs the YouTube Analytics permission, which `auth_youtube.py`
now asks for. A login made before this change works for views, likes and
comments; to add watch share, enable the YouTube Analytics API for your Google
Cloud project and run `python3 auth_youtube.py --channel psych` again.

### Where viewers leave

```bash
python3 run_channel.py psych --dropoff
```

For each public upload, this reads YouTube's audience-retention curve and
lines it up with the scenes in the video's `timeline.json`. The curve is
YouTube's watch ratio: how many times each moment was played, divided by the
video's views. It reads roughly as the share still watching, but it can go
above 100% where people rewind, and those scenes are marked as rewatched. It
prints, worst hook first:

* the watch ratio three seconds in, and at the end
* the scene with the biggest drop, with its narration

and, across the channel, the average three-second hold and the average drop
for scene 1, 2, 3 and 4. Psychology Shorts always uses the same four beats, so
that line shows which beat to rework. Each video's numbers and full curve are
saved to `retention.json` in its folder, and the channel summary to
`data/channels/psych/dropoff.json`.

It needs the same YouTube Analytics permission as the results above, and
YouTube only shares a curve once a video has had some views, usually a day or
two after it goes public. Videos without one are listed as skipped.

### Schedule

`openclaw_psych_task.yaml` runs `run_channel.py psych --upload` once a day
(21:30 IST, morning in New York). Sign in and do one run by hand first, then
`openclaw register openclaw_psych_task.yaml`.

### The upload queue

Videos rendered without `--upload` (a script-bank batch, a `--plan-only`
review rendered later, an upload that failed) wait in their folders. Two
commands deal with them:

```bash
python3 run_channel.py psych --queue            # scheduled uploads, then what's waiting
python3 run_channel.py psych --publish-next 3   # upload the 3 oldest waiting videos
```

`--queue` lists every upload whose publish time is still ahead, soonest first,
in the channel's own time zone, then the rendered videos with no `upload.json`,
oldest render first. It reads only local files.

`--publish-next N` uploads the N oldest waiting videos, one after another, each
into its own publish slot, exactly as `--publish` would. It stops at the first
failure, so a refused upload (for example YouTube's daily API quota, about five
uploads a day on a new Google Cloud project) leaves the rest waiting for the
next run. Run it daily, for example from a second OpenClaw task, to drain a
backlog at a steady pace.

When the next four days of slots are full, the next free slot further out is
taken (up to 60 days ahead, with a warning in the log). Before, a full four
days put every further upload into the same fallback slot, so several videos
would publish at the same moment.

## Adding a channel

Write a `Channel` in `channels/<key>.py` (audience, niche, look, script brief,
voices, tags, concept list, time zone) and add it to `CHANNELS` in
`channels/__init__.py`. `<KEY>_CHANNEL_NAME` and `<KEY>_VOICE` override the
name and voice from `.env`.
