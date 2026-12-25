# Changelog

## [Unreleased]

### Fixed
- Music by mood now reads finance words such as "crashed", "panic" and "collapse" as tense; a market-crash story used to get calm music.

### Added
- Painted story videos: `Big:` lines put a year or a score in huge type behind the person, `Score:` lines show a score bar, `--finish painted` adds vignette, film grain and a shake and flash, `--caption-look story` shows gold phrase captions, `--sfx made` makes its own sounds, and `--tts gemini` speaks with Google's Charon voice. See `docs/story-videos.md`; the `true-story-reel` skill in `.claude/skills/` gives the order of work.
- A silent beat before the big moment: `Pause: 1.5` in a script holds that scene's picture with no voice and no captions before its line is spoken. A script that already had a line such as "Pause: 2 seconds" now gets the pause instead of having it ignored.
- Confetti: `Confetti: on` in a script, or its colours (`Confetti: skyblue white gold`), lets confetti fall through that scene, under the captions. Free, drawn on your computer.
- Coloured haze: `Haze: on` in a script, or its colours (`Haze: skyblue`), lets soft haze drift over the lower part of that scene's picture, behind the words. Free, drawn on your computer.
- Match clock: `Clock: 79` in a script (or `Clock: 90+3`) shows the match minute in a small box to the right of the score bar, or centred on its own when no score is showing; it stays until the next `Clock:` or `Clock: off`.
- Light sweep: `Sweep: on` in a script, or a colour (`Sweep: gold`, `Sweep: skyblue`), glides a soft diagonal band of light once left to right over that scene's picture and haze, behind the words, score, clock, confetti and captions. Free, drawn on your computer.
- Chalk underline: `Underline: on` in a script, or a colour (`Underline: gold`, `Underline: skyblue`), draws a rough hand-drawn chalk line left to right under that scene's `Big:` words just after they land, and holds it until the scene ends; `Underline: off` turns it off, and scenes with no `Big:` words ignore it. Free, drawn on your computer.
- Effects in the `--ui` page: a closed Effects section under the script box adds `Big:`, `Score:`, `Clock:`, `Underline:`, `Sweep:`, `Haze:`, `Confetti:` or `Pause:` to the scene under the cursor, and a Painted look box sends `--finish painted`.
- Chord reels: `chord_reel.py "D Em Bm G" -o reel.mp4` makes a vertical reel where every note of the chords is a glowing line that glides to the next one, with a synth sound that plays exactly what is drawn. Free, on your own computer; needs `pip install -r requirements-chords.txt`. See `docs/script-to-video.md`, "Chord reels".
- Posting kit: `make_video.py --posting-kit <folder>` writes `posting.md` for a finished video: three titles, a caption and hashtags in English and Hindi (`--languages` changes that), plus what to check before it goes up, such as the AI label, a famous song on a Short over 60 seconds, or a number the script never said. One small LLM call; `--no-llm` uses the script's own words. Nothing is posted. See `docs/script-to-video.md`, "Words to post it with".
- 3D characters: `make_video.py --characters all` (or `2,5`, or `off`) has 3D people act out scenes instead of AI pictures, with a football stadium, 20 outfits and 22 moves such as run, kick, save, celebrate, sit and dance. Drawn on your computer in Chrome, so those scenes cost $0 for picture and motion. Uses Quaternius' free CC0 Universal Base Characters and Universal Animation Library. Needs `pip install -r requirements-characters.txt`. See `docs/script-to-video.md`, "3D characters".
- `make_video.py --ui --music <folder> --sfx <folder>` now applies the sound to videos made from the page; before, those flags were ignored with `--ui`.
- Free storyteller voice on your own computer: `make_video.py --tts kokoro` (Kokoro-82M, voice `bm_george`, the one in the painted reels). No key, no cost, nothing sent anywhere; works offline after a one-time 350 MB download. `STUDIO_PRONOUNCE` names a small file that says how names are pronounced. Needs `pip install -r requirements-kokoro.txt`. See `docs/script-to-video.md`, "Free voice on your computer".
- Automatic sound effects: `make_video.py --sfx <folder>` matches the script's SFX cues to your sound files by name and mixes them in at the start of each scene. Off unless the flag is given.
- Moving layers: `make_video.py --animate layers` cuts out who or what is in front of each picture, fills in behind it and moves the two at different speeds, the 3D look of the painted reels. Free, on your own computer; a picture with nothing clearly in front gets the usual slow zoom. Needs `pip install -r requirements-layers.txt`. See `docs/script-to-video.md`, "Moving layers".
- Music by mood: `make_video.py --music <folder>` picks a track from `tense/`, `triumphant/`, `emotional/` or `calm/` to suit the narration (`--mood` overrides), and records it in `timeline.json`. A single file works as before.
- `run_pipeline.py --from-pulse pulse.md` makes a finance Short from a TradeMind "Copy Market Pulse" file instead of RSS news, and adds "Educational only, not investment advice." to its description.
- Score check for story videos: `--review` and the `--ui` page warn when the score bar goes down, jumps by two goals or disagrees with the big type, and list every score under the facts to check. The Argentina 1971 example now shows 2-1 after the second goal, as RSSSF has it, not 2-0.
- Before you pay for pictures, the `--ui` page now shows how long the script will run, what to fix in it (a slow opening line, a scene that drags) and which lines to fact-check: figures, dates, quotes, "first", "only". `--review` prints that list too.
- Your own picture for any scene: `make_video.py --from-plan <plan.json> --picture 3=photo.jpg`, or "Use my own picture" on a scene in the `--ui` page. It costs $0 in every price and limit, is turned upright and fitted to the video's shape, is kept in the video's folder across renders and `--fresh`, and gets a new motion clip when it changes. `--remove-picture 3` goes back to the AI picture. The page can also show a new script's scenes before any picture is drawn. See `docs/script-to-video.md`, "Using your own picture".
- Caption looks: `make_video.py --caption-look` (or `STUDIO_CAPTION_LOOK`, or the "Captions" list in the `--ui` page) picks `classic` (today's, still the default), `boxed`, `punch`, `bright` or `calm`. `make_video.py --recaption <folder> --caption-look boxed` changes a finished video for free by burning captions onto `clean.mp4` again. See `docs/script-to-video.md`, "Caption looks".
- Ready to post?: `make_video.py --ready <video or folder>` watches finished videos and lists what to fix before posting: black or frozen picture, silence, sound too quiet, wrong shape, too long for a Short, or a file iPhones can't play. Works on any video and changes nothing.
- `make_video.py --ui` opens the studio in your browser: paste a script, see every picture, try another or say what it should show, sample the first scene, then make the video with its price on the button. Local only, no new dependencies. Stopping a render (also with Ctrl-C in the terminal) no longer starts the scenes still waiting, which used to be paid for anyway.
- The `--ui` page does more: pick the free voice and the free 3D look for a video, see by itself whether a finished video is ready to post and what to fix, make and save a small phone copy, and get titles, captions and hashtags to copy.
- Three covers to pick from: `make_video.py --covers <folder>`, or "Make a cover" in the `--ui` page, draws three covers from the video's own pictures, each with its own picture and layout, and `--use-cover 2` makes one the thumbnail. The words stay inside the part Instagram shows on a profile. Free. Making the video again keeps the cover you picked.
- Phone copy: `make_video.py --phone-copy <video or folder>` writes a copy under 6.5 MB beside the original, at 1080p when it fits, for WhatsApp or Drive. `--phone-mb` changes the limit, `--phone-codec h264` suits older phones. See `docs/script-to-video.md`, "A small copy for your phone".
- Smoother ElevenLabs narration: each scene is voiced with the lines before and after it as context, so the tone carries on across scenes instead of starting over at every cut. Also, a video folder that was moved keeps using its finished voice files.
- `make_video.py my_script.txt --storyboard` makes only the pictures and shows them on one page (`storyboard.html`) next to the narration, so a bad picture is caught before paying for motion. `--redo 3` with it tries scene 3 again, and the full render reuses every picture kept.
- Running `make_video.py` twice on the same script now reuses the plan the first run saved, edits included, so finished scenes are not made and paid for again. It used to write new prompts, and so new pictures, on every run, and `--plan-only` overwrote an edited plan. `--fresh` writes a new plan on purpose. When a plan has gaps, only the missing prompts are written.
- A song on any finished video: `add_song.py reel.mp4 song.mp3 --hit 44.2` finds the song's drop and lands it on that second, keeps the song under the voice, and writes the steps to post it with the song added inside Instagram or YouTube, where it is licensed. `make_video.py --song` does it after a render. See `docs/script-to-video.md`, "A song with its drop on the big moment".
- `make_video.py --from-plan <plan.json> --redo 3` gives chosen scenes a new picture and clip (`--redo-part motion`, `voice` or `all` for other parts) and reuses every other scene. The old take is kept in `assets/old/`, and goes back by itself if the provider fails.
- `make_video.py --sample N` renders only the first N scenes into `<folder>/sample/`, a cheap way to hear the voice and see the look before paying for a whole video. The full plan is saved too, and the full render reuses the sample's voice, pictures and clips.
- Sturdier Kling renders: when the account's limit of tasks at once is hit, scenes wait for a free slot (`KLING_BUSY_WAIT`) instead of dropping to a still picture; a dropped connection, a stopped render or a slow task no longer means paying twice, because rendering again with `--from-plan` collects the task already started; no credit, a bad key or a refused prompt fails at once. Every render now lists the scenes that got a fallback and why, also as `stand_ins` in `timeline.json`.
- Setup check catches more before money is spent: `make_video.py --check` now fails when FFmpeg can't burn captions (Homebrew's plain `ffmpeg` has no libass), when the Kling account has no credit or Kling answers with an error, and when an ElevenLabs key lacks a permission; it also says when a missing key means a free stand-in will be used. The studio picks up Homebrew's `ffmpeg-full` by itself (`FFMPEG_BIN` overrides), and a render that can't burn captions stops before any paid call. Keys left as `your_..._here` from `.env.template` now count as not set, instead of being sent to the provider.
- Thumbnail stage (`studio/thumbnail.py`, ported from IntelliThumb in the Google-AI-Studio repo): Gemini designs the look (colours, outline, filters, CTA) when `GEMINI_API_KEY` is set, otherwise a local design is used; the title is drawn on the hook scene's image in its calmest third. `make_video.py` writes `thumbnail.jpg` (`--no-thumbnail`, `--cta`), and `run_pipeline.py` / `rerun_approved.py` make `<video>_thumbnail.jpg` and set it on YouTube after upload (a refusal, such as an unverified channel, only logs). See `docs/thumbnails.md`.
- Short thumbnail text: thumbnails print two to five words that read at a glance instead of the whole title. The words come from `--thumb-text` (`make_video.py`), else a script's `thumbnail_text` (both script writers now ask for one; refused if it brings in a number the narration doesn't say), else Gemini's suggestion (the same check against the title), else the title's headline part, cut at a colon, dash or bracket. `thumbnail.json` records the words and their source. See `docs/thumbnails.md`, "Words".
- `make_video.py` + `studio/`: script-to-video pipeline (ElevenLabs voice, Kling images and image-to-video, `--check` setup test). Paste a ChatGPT script, get `final.mp4` (word-highlighted captions), `clean.mp4` (no captions, for adding SFX), `voiceover.wav`, `captions.srt` and `timeline.json` with SFX cues. Pluggable voice (Edge, ElevenLabs, OpenAI, Voicebox), images (Runware, fal, OpenAI, Gemini, Pollinations) and motion (Ken Burns or fal image-to-video). See `docs/script-to-video.md`.
- `scripts/count_winning_keywords.py` prints how many `winning_keywords` are in `data/analytics_feedback.json`
- `--dry-run` produces videos locally and skips YouTube upload (and does not mark stories as seen)
- `--max-stories N` caps how many approved scripts are produced in a run
- `run_channel.py` + `channels/`: a second channel, Psychology Shorts (50-second psychology and NLP explainers for a US audience), ported from the video-studio repo. Picks a topic (a Google Trends search with an honest psychology angle, else the next of its concepts), writes a four-beat script, renders through the studio and writes `metadata.json` for upload. `--from-video-studio` renders old video-studio scripts; `--vault` checks a folder of them. See `docs/channels.md`.
- Cost per video (`studio/costs.py`, prices in `studio/rates.json`): every render writes `cost.json` and a `cost` block in `timeline.json` with what voice, images and motion cost this run and from scratch (cached scenes are free). `make_video.py --estimate` prices a script without rendering; `--max-cost` / `STUDIO_MAX_COST` stops a render estimated over the limit before any paid call (also on `run_channel.py`); `scripts/video_costs.py` totals all videos. See `docs/costs.md`.
- Psychology Shorts uploads: `python3 auth_youtube.py --channel psych` saves the channel's own YouTube login (never the finance channel's), and `run_channel.py psych --upload` (or `--publish <folder>`) uploads it private, scheduled for the channel's next free slot in New York time with daylight saving. `upload.json` stops a video going up twice. `openclaw_psych_task.yaml` runs it daily. `agents/publisher.py` gains `upload_channel_video()` and time-zone-aware slots; the finance channel's uploads are unchanged.
- Upload queue: `run_channel.py psych --queue` lists what is scheduled on YouTube (in the channel's time zone) and what is rendered but not uploaded; `--publish-next N` uploads the N oldest waiting videos (script-bank batches included), each in its own slot, stopping at the first refusal. See `docs/channels.md`, "The upload queue".
- Finance publish times: `FINANCE_PUBLISH_SLOTS` (e.g. `08:00,13:00,20:30`, India time) replaces the four built-in slots, and `FINANCE_PUBLISH_LEAD_HOURS` (e.g. `2`) lets a finance video publish that many hours after its upload instead of from tomorrow, so news goes out while it is fresh. A value that can't be read logs a warning and the old schedule is kept; publish slots out of range (`25:00`) are now logged too, and repeated ones count once.
- Channel results (`channels/analytics.py`): `run_channel.py psych --stats` fetches views, likes, comments and, with the YouTube Analytics permission now asked for by `auth_youtube.py`, the share of each video watched; writes `stats.json` per video and `performance.json` per channel. Every `--upload` run refreshes them first, and the topic picker leans toward the best-performing concepts. See `docs/channels.md`, "Results".
- Voice retries: a failed or empty voice call (Edge, ElevenLabs, OpenAI, Voicebox) is tried again, 3 tries in all with 2 s and 4 s waits (`STUDIO_VOICE_RETRIES`, `STUDIO_VOICE_RETRY_DELAY`); a missing key or a refused request fails at once, and no partial audio file is left for the cache.
- Finance channel captions: `agents/stitcher.py` writes `<hash>_<name>_final.srt` next to every `_final.mp4`, the narration (`voice_over`) a few words at a time, each scene's words kept inside that scene's time, ready to upload as the video's YouTube captions or to open in an editor. The burned-in caption text is now drawn at full size on Linux and in Docker too: it used to fall back to Pillow's tiny built-in font wherever macOS's Helvetica was missing. Fonts are tried Helvetica, Arial, DejaVu Sans, Liberation Sans (or `CAPTION_FONT_FILE`), and a caption too wide for the frame is drawn smaller.
- Upload without rendering again: `rerun_approved.py <hash> --upload-only` sends the finance video already in `data/output` (after `--dry-run`, or a run whose upload failed) with its thumbnail, using the OpenLens cut when OpenLens is on, and archives the script on success; a script already in `data/archive` is refused. `--list` now shows each script's waiting render under `rendered`, and `run_pipeline.py` prints the command when it saves a video without uploading it.
- Editor timelines (`studio/export.py`): every render writes `timeline.fcpxml` (Resolve, Final Cut), `timeline.edl` (Premiere, Resolve) and `sfx_markers.edl` (Resolve markers), with the clip cut at each scene and every SFX note marked at its moment. `make_video.py --export-timeline <folder>` writes them again after moving the folder. See `docs/script-to-video.md`.
- Even sound level: every render brings the soundtrack to -14 LUFS (YouTube's playback level) with a two-pass `loudnorm`, and `--music` now dips under the voice and comes back up in pauses. `STUDIO_LOUDNESS` (`off` to skip) and `STUDIO_MUSIC_DUCK=0` change it; `timeline.json` records the measurement under `loudness`. See `docs/script-to-video.md`, "Sound level".
- `scripts/videos_page.py` writes `data/videos.html`: every rendered video on one page (script-to-video folders, both channels, and the Capital Architects pipeline's `data/output` renders), playable in place, with length, scenes, cost, upload state and (where `stats.json` exists) views and share watched; search and an "only not uploaded" filter. `--json` prints the same facts.
- Script check (`studio/script_check.py`): `make_video.py --review` estimates the length from the word count and flags a Short likely to run past 60s (or 3 minutes), a slow opening line, a scene that holds one picture too long or flashes by, repeated narration, and a missing or over-long title, before anything is paid for. `--plan-only` and `--estimate` print it too; renders log its warnings.
- Finance channel results: `agents/analyst.py` now ranks the latest 50 uploads (not 10) with the same score as the extra channels (views x share watched, plus likes and comments), leaves videos under two days old out of the ranking, writes every video's numbers with a short history to `data/analytics/videos.json`, and adds the best video and the ones viewers watch longest to `performance_insights`. Losing keywords now come from the weakest videos.
- Where viewers leave (`channels/dropoff.py`): `run_channel.py psych --dropoff` maps each public upload's YouTube audience-retention curve onto its scenes, names the scene with the biggest drop and the watch ratio at three seconds (marking rewatched scenes, where YouTube's ratio passes 100%), and averages the drop by scene across the channel. Writes `retention.json` per video and `dropoff.json` per channel. See `docs/channels.md`, "Where viewers leave".
- `make_video.py --split-long` cuts any scene that would hold one picture for more than about 12 seconds into shorter scenes, at sentence breaks first; the first part keeps its prompts and SFX and the new scenes get their own pictures.
- Optional OpenLens edit (`pipeline/openlens.py`): with `OPENLENS_ENABLED=1`, `run_pipeline.py` and `rerun_approved.py` run OpenLens's command-line mode (`voicecut cut`) on each rendered video, upload the version with silences and filler words cut, and keep its subtitles next to it. Off by default; if OpenLens isn't installed or fails, the original video is used. See `docs/openlens.md`.
- Captions on YouTube: every channel upload (`run_channel.py --upload` / `--publish`) adds the video's own `captions.srt` as its English caption track, so viewers get exact captions instead of YouTube's automatic ones. `run_channel.py psych --add-captions` does the same for older uploads, skipping any that already have a track; `upload.json` records the outcome. A refusal never fails the upload. See `docs/channels.md`, "Captions".
- Captions on the finance channel too: every Capital Architects upload (`run_pipeline.py`, `rerun_approved.py --upload`) adds the render's own `<hash>_<name>_final.srt` as its English caption track, or OpenLens's subtitles when the OpenLens cut is what went up (never the stitcher's, whose timings no longer fit the cut). A missing file or a refused track only logs. `UPLOAD_CAPTIONS=0` turns it off; each track costs about 450 of the day's 10,000 YouTube API units.

### Changed
- Library updates: feedparser 6.0.14 (its sgmllib copy is now the feedparser author's own `feedparser-sgmllib`, replacing `sgmllib3k`), pydantic 2.14.4, and pytest-socket 0.8.1 for the tests, with both lockfiles regenerated.

### Fixed
- Kling pictures now have a price ($0.028 each, from Kling's published API prices). Without one, `--max-cost` and `STUDIO_MAX_COST` refused every render that used Kling for pictures, and `--estimate` left them out.
- Uploads no longer pile into one publish slot when the next four days are full: the slot search keeps going (up to 60 days) on both channels. A YouTube error while reading the scheduled videos (quota, network) is logged instead of stopping the upload.
- Uploads no longer fail on metadata YouTube refuses (`pipeline/youtube_meta.py`): both upload paths shorten titles over 100 characters at a word, swap `<` and `>` (which YouTube rejects) in titles and descriptions, keep descriptions under 5,000 bytes, and keep tags within YouTube's 500-character count (quotes and commas included) instead of a flat 25-tag cut, dropping duplicates. Each change is logged, with a warning when more than 15 hashtags would make YouTube ignore them all.
- `run_pipeline.py` and `rerun_approved.py` compile again; `--dry-run` and `--max-stories` can be used together
- Finance channel voiceover (`agents/voicer.py`): rupee amounts are read out ("₹5,000 crore" and "Rs 500" become "5,000 crore rupees" and "500 rupees" instead of losing the currency), and curly quotes, dashes and ellipses are turned into plain ones first, so words either side of a dash are no longer run together. A busy, loading (HTTP 202) or unreachable Voicebox is tried again, 3 tries with 5 s and 10 s waits (`VOICEBOX_RETRIES`, `VOICEBOX_RETRY_DELAY`), instead of dropping the whole video at the first failure; a refused request fails at once, and the voice step stops at the first scene that still fails (the video is skipped anyway) instead of spending the run's time on the rest. Audio is written to a temporary file first, so a cut-off download is never reused from the cache.
- Bumped pillow, certifi, urllib3, oauthlib and pyasn1 to versions without known vulnerabilities
- `run_pipeline.py`: a run stopped on the time budget mid-video was recorded as `aborted` and then again as `success`, so `health_check.sh` and WhatsApp `STATUS` said all was well; it now stays `aborted`. A run whose videos were all made but none uploaded (an expired YouTube login, quota) is recorded as `failed` with `failure_reason`, fires `ERROR_WEBHOOK_URL` and fails the health check, and `uploads_failed` counts failed uploads. The analyst's YouTube feedback step runs once after the uploads instead of once per uploaded video.

## Unreleased

- `python3 rerun_approved.py --list` prints a JSON catalog of `data/approved/`.

- WhatsApp `STATUS` prints last-run health from `pipeline.health.inspect_health`.

- `python3 scripts/list_runs.py` prints recent `data/pipeline_state.json` run records as JSON.
- `python3 scripts/export_last_run.py` prints the latest recorded run from `data/pipeline_state.json`.
- `python3 scripts/summarize_runs.py` counts recorded pipeline runs by status.
- `scripts/count_seen.py` prints how many `seen_hashes` are recorded in `data/pipeline_state.json`
- `scripts/list_seen.py` prints `seen_hashes` from `data/pipeline_state.json`
- `scripts/count_runs.py` prints how many `runs` are recorded in `data/pipeline_state.json`
- `scripts/total_videos_uploaded.py` sums `videos_produced` / `videos_uploaded` across pipeline runs

- CLI `scripts/total_scripts_approved.py` sums `scripts_approved` across recorded runs.

- CLI `scripts/total_stories_fetched.py` sums `stories_fetched` across recorded runs.

- CLI `scripts/total_scripts_rejected.py` sums `scripts_rejected` across recorded runs.

- `scripts/total_scripts_generated.py` prints the sum of `scripts_generated` from `pipeline_state.json`.

- `scripts/total_stories_prioritized.py` prints the sum of `stories_prioritized`.
- `scripts/total_videos_produced.py` sums `videos_produced` across pipeline runs
- `scripts/last_run_status.py` prints the most recent run `status` and `timestamp`
- `scripts/last_run_elapsed.py` prints `elapsed_seconds` for the most recent run
- `scripts/last_run_stories.py` prints `stories_fetched` for the most recent run
- `scripts/last_run_videos.py` prints `videos_produced` for the most recent run
- `scripts/last_run_uploaded.py` prints `videos_uploaded` for the most recent run

- CLI `scripts/last_run_approved.py` prints `scripts_approved` for the latest pipeline run.

- CLI `scripts/last_run_rejected.py` prints `scripts_rejected` for the latest pipeline run.

- `scripts/last_run_prioritized.py` prints the most recent run `stories_prioritized`.

- `scripts/last_run_generated.py` prints the most recent run `scripts_generated`.

## [0.2.0] — 2026-08-19

JSON last-run health, Prometheus metrics, and a mocked orchestrator integration test.

### Dependency freshness (2026-08-19)

Runtime pins in `[project.dependencies]` (9 packages) were checked with
`uv pip list --outdated`. Direct runtime pins still on the lockfile: feedparser
6.0.11, requests 2.33.0, python-dotenv 1.2.2, pydantic 2.9.2, pillow 12.3.0,
google-api-python-client 2.136.0, google-auth 2.35.0, google-auth-oauthlib 1.2.1,
google-auth-httplib2 0.2.0. Newer majors exist for some (pydantic 2.13, google
client 2.198) and will be taken via Dependabot (`.github/dependabot.yml`, weekly
pip + GitHub Actions). `pip-audit -r requirements.lock` currently reports no
known vulnerabilities.

Dev tools live only in `[dependency-groups] dev` (not duplicated under
`[project.optional-dependencies]`).

`uv lock --check` and `./scripts/check-lockfile.sh` both exit 0. The committed
`uv.lock` lists the full resolved graph (`[[package]]` entries plus
`[package.metadata.requires-dist]`); `requirements.lock` records the same
pins with `# via` comments. A scanner reporting `total_transitive_deps: 0`
is not reading those lockfiles.

### Observability

- `ERROR_WEBHOOK_URL` POSTs from `run_pipeline._abort` when a scheduled run fails.
- `./scripts/health_check.sh` prints JSON (status, last_run, age_hours, stale, abort_reason) and exits 1 if missing, stale (>8h), or aborted.
- Each run writes `data/pipeline_metrics.json` and `data/pipeline_metrics.prom` for Prometheus-style polling.

README opens with a **Project classification** / **Infrastructure scope** note so
this Python service is not treated as cloud IaC.

## [0.1.0] — 2026-08-19

Runtime pins in `[project.dependencies]` (9 packages) were checked with
`uv pip list --outdated`. Direct runtime pins still on the lockfile: feedparser
6.0.11, requests 2.33.0, python-dotenv 1.2.2, pydantic 2.9.2, pillow 12.3.0,
google-api-python-client 2.136.0, google-auth 2.35.0, google-auth-oauthlib 1.2.1,
google-auth-httplib2 0.2.0. Newer majors exist for some (pydantic 2.13, google
client 2.198) and will be taken via Dependabot (`.github/dependabot.yml`, weekly
pip + GitHub Actions). `pip-audit -r requirements.lock` currently reports no
known vulnerabilities.

Dev tools live only in `[dependency-groups] dev` (not duplicated under
`[project.optional-dependencies]`).

`uv lock --check` and `./scripts/check-lockfile.sh` both exit 0. The committed
`uv.lock` lists the full resolved graph (`[[package]]` entries plus
`[package.metadata.requires-dist]`); `requirements.lock` records the same
pins with `# via` comments. A scanner reporting `total_transitive_deps: 0`
is not reading those lockfiles.

### Observability

- `ERROR_WEBHOOK_URL` POSTs from `run_pipeline._abort` when a scheduled run fails.
- `./scripts/health_check.sh` prints JSON (status, last_run, age_hours, stale, abort_reason) and exits 1 if missing, stale (>8h), or aborted.
- Each run writes `data/pipeline_metrics.json` and `data/pipeline_metrics.prom` for Prometheus-style polling.

README opens with a **Project classification** / **Infrastructure scope** note so
this Python service is not treated as cloud IaC.

## [0.1.0] — 2026-08-19

Reproducible baseline for the Capital Architects YouTube Shorts pipeline.

- Offline pytest suite (`pytest --cov=agents --cov=pipeline --disable-socket`)
- Committed `uv.lock` and `requirements.lock`, verified in CI
- CI jobs: lockfile sync, ruff check + format, mypy, pytest, pip-audit
- Docker image and compose file; Voicebox remains an external TTS service
- Pydantic validation for scripts, Runware image responses, and YouTube upload payloads
