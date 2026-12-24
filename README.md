# Capital Architects — YouTube Shorts Automation Pipeline

**Project classification:** Python content-automation service (CLI / scheduled job).
This repository is **not** infrastructure-as-code.

**Infrastructure scope:** there is no Terraform, Kubernetes, Helm, Pulumi, or
Ansible. The only container files are `Dockerfile` and `docker-compose.yml`,
used to run this Python app and its tests in isolation. OpenClaw schedules
`python3 run_pipeline.py` on the host. See `docs/architecture.md`.

Autonomous finance news Shorts factory for the **Capital Architects** YouTube channel.

- **Audience:** India
- **Topic:** Finance, RBI, SEBI, taxation, budget, inflation, investing
- **Format:** Vertical 1080×1920, ≤60 seconds
- **Cadence:** Every 6 hours via OpenClaw scheduler

License: [MIT](LICENSE). See [CONTRIBUTING.md](CONTRIBUTING.md) for the offline test workflow (`pytest --disable-socket`), ruff/mypy gates, and branch naming. Release notes live in [CHANGELOG.md](CHANGELOG.md).

---

## Script → Video (`make_video.py`)

Turn any script (for example one written by ChatGPT) into a finished video with
AI voiceover, AI visuals, motion and word-highlighted captions:

```bash
python3 make_video.py --check                              # confirm ElevenLabs/Kling keys
python3 make_video.py --ui                                 # do all of this in your browser
python3 make_video.py my_script.txt --storyboard           # only the pictures, on one page
python3 make_video.py my_script.txt --sample 1              # first scene only: a cheap test
python3 make_video.py examples/sample_script.md            # vertical Short
python3 make_video.py --from-plan data/videos/<slug>/plan.json --redo 3   # new picture for scene 3
python3 make_video.py --from-plan data/videos/<slug>/plan.json --picture 3=photo.jpg   # your own picture, free
python3 make_video.py --recaption data/videos/<slug> --caption-look boxed   # new captions on a finished video, free
python3 make_video.py my_script.txt --aspect 16:9 --animate fal
```

It writes `final.mp4`, a caption-free `clean.mp4` for adding sound effects in
an editor, `voiceover.wav`, `captions.srt`, a `timeline.json` with the
script's SFX cues and a `thumbnail.jpg` to `data/videos/<slug>/`. Works with no API keys (free Edge
voices + Pollinations images); add keys in `.env` for better providers. Full
details, provider list and design notes: [docs/script-to-video.md](docs/script-to-video.md).

Thumbnails: every video gets a title thumbnail from its hook image, designed by
Gemini when `GEMINI_API_KEY` is set. It prints two to five punchy words (the
script's `thumbnail_text`, Gemini's suggestion or the title's headline part)
rather than the whole title; `--thumb-text` sets your own. Make one by hand with
`python3 -m studio.thumbnail frame.png "Title" --out thumb.jpg`. See
[docs/thumbnails.md](docs/thumbnails.md).

Costs: every render writes `cost.json` with what the voice, images and motion
cost. `--estimate` prices a script without making anything, `--max-cost 2`
(or `STUDIO_MAX_COST`) refuses a render estimated above $2 before any paid
call, and `python3 scripts/video_costs.py` totals every video. See
[docs/costs.md](docs/costs.md).

Looking them over: `python3 scripts/videos_page.py` writes `data/videos.html`,
one page with every rendered video (both channels) playable in place, with its
length, cost, whether it is uploaded and, once results are in, its views. Tick
"Only not uploaded" to see what is still waiting.

---

## Second channel (`run_channel.py`)

The same studio now runs a second channel, **Psychology Shorts**: 50-second
explainers on psychology and NLP techniques for a US audience, ported from the
video-studio repo.

```bash
python3 run_channel.py --list                 # channels and how many concepts are left
python3 run_channel.py psych                  # pick a topic, write the script, render
python3 run_channel.py psych --plan-only      # stop at plan.json to review it first
python3 run_channel.py psych --from-video-studio path/to/latest.json
python3 auth_youtube.py --channel psych       # once: sign in to the Psychology Shorts channel
python3 run_channel.py psych --upload         # render, then upload with that login
python3 run_channel.py psych --queue          # what's scheduled, what's waiting to go up
python3 run_channel.py psych --publish-next 3 # upload the 3 oldest rendered videos
python3 run_channel.py psych --stats          # views and watch share per upload
python3 run_channel.py psych --dropoff        # which scene loses viewers
python3 run_channel.py psych --add-captions   # captions on older uploads
```

Videos land in `data/channels/psych/videos/<slug>/` with a `metadata.json`
(title, description, tags, publish times). With `--upload` (or
`--publish <folder>` for one already made) the video goes up private on the
channel's own YouTube and publishes at its next free slot in New York time;
`upload.json` records it so it is never sent twice. Each upload gets the
video's own captions as its YouTube caption track. `openclaw_psych_task.yaml`
runs it once a day. Each run first reads the channel's YouTube results and leans
the next topic toward what does well. Details in [docs/channels.md](docs/channels.md).

---

## Folder Structure

```
content-generation-pipeline/
├── agents/               # One Python file per pipeline stage
├── pipeline/             # Shared utilities (http_client, logger, schemas, state)
├── prompts/              # GPT-4o system prompts
├── tests/                # pytest suite (no live API keys required)
├── data/                 # Runtime-generated (gitignored)
├── logs/                 # Daily rotating log files
├── run_pipeline.py       # Main orchestrator
├── auth_youtube.py       # One-time OAuth2 authentication
├── openclaw_task.yaml    # OpenClaw scheduler config
├── LICENSE
├── CONTRIBUTING.md
├── CHANGELOG.md
├── requirements.txt
├── requirements.lock     # pip-compile/uv pins (install with pip)
├── uv.lock               # uv lockfile (recognized by dependency scanners)
├── requirements-dev.txt
└── .env.template
```

---

## Prerequisites

### 1. System Dependencies

```bash
# FFmpeg (required for video stitching)
brew install ffmpeg        # macOS
brew install ffmpeg-full   # macOS, for make_video.py captions (plain ffmpeg has no libass)
# sudo apt-get install -y ffmpeg   # Debian/Ubuntu

# Python 3.11+
python3 --version
```

### 2. Python Environment

From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate

# Reproducible install (preferred)
pip install -r requirements.lock
# equivalent: uv sync --frozen

# Or from the unpinned-to-exact spec
pip install -r requirements.txt
```

CI fails if `requirements.lock` or `uv.lock` is missing or out of sync (`./scripts/check-lockfile.sh`).

Optional Coqui TTS (not required — the voicer agent uses Voicebox over HTTP):

```bash
pip install -r requirements-optional.txt
```

---

## Setup

### Step 1: Configure API Keys

```bash
cp .env.template .env
```

Edit `.env` and fill in:

| Variable | Where to get it |
|---|---|
| `OPENROUTER_API_KEY` | [openrouter.ai/keys](https://openrouter.ai/keys) |
| `OPENROUTER_MODEL` | Keep as `openai/gpt-4o` (or change to `gpt-4o-mini` for lower cost) |
| `RUNWARE_API_KEY` | [runware.ai](https://runware.ai) dashboard |
| `FINANCE_PUBLISH_SLOTS` | Publish times in India time, comma separated (default `07:30,12:30,18:30,21:00`) |
| `FINANCE_PUBLISH_LEAD_HOURS` | Hours from upload to the earliest publish slot, e.g. `2` so news goes out the same day (default: the first slot tomorrow) |
| `VOICEBOX_API_URL` | Voicebox server URL (default `http://localhost:8000`) |
| `VOICEBOX_PROFILE_ID` | Voice profile ID from the Voicebox UI |
| `VOICEBOX_RETRIES` | Tries per scene when Voicebox is busy, loading or unreachable (default `3`; waits 5 s, then 10 s) |
| `VOICEBOX_RETRY_DELAY` | Seconds before the second try, doubling after each failure (default `5`) |
| `ERROR_WEBHOOK_URL` | Optional HTTPS webhook fired when a run aborts (leave empty locally) |
| `UPLOAD_CAPTIONS` | `0` stops finance uploads adding the video's own captions as a YouTube caption track (default on; about 450 API units a video) |

### Step 2: YouTube OAuth Authentication (once only)

1. Go to [Google Cloud Console](https://console.cloud.google.com)
2. Create a project → Enable **YouTube Data API v3**
3. Create OAuth 2.0 credentials → Download as `client_secret.json`
4. Place `client_secret.json` in the project root
5. Run:

```bash
python3 auth_youtube.py
```

A browser window opens → sign in with the Capital Architects Google account → approve permissions.
This saves `youtube_token.json`. You will not need to repeat this step.

### Step 3: Register with OpenClaw

From the OpenClaw dashboard or config, register the task:

```bash
openclaw register openclaw_task.yaml
```

Or manually add the task in the OpenClaw UI, pointing to:
- **Command:** `python3 run_pipeline.py`
- **Working directory:** the repository root
- **Config file:** `openclaw_task.yaml`

---

## Running Manually

```bash
source .venv/bin/activate

# Run the full pipeline once
python3 run_pipeline.py

# Produce videos but skip YouTube upload
python3 run_pipeline.py --dry-run
# Produce at most 2 approved videos this run
python3 run_pipeline.py --max-stories 2
# Make a Short from a copied TradeMind Market Pulse instead of RSS news
python3 run_pipeline.py --from-pulse pulse.md --dry-run
# WhatsApp bridge: last-run health (ok / unhealthy, age, abort reason)
python3 whatsapp_listener.py STATUS
# Recent recorded runs (JSON)
python3 scripts/list_runs.py --limit 10
```

### Running Individual Agents (for debugging)

```bash
# Stage 1: Fetch news only
python3 -m agents.watchtower

# Stage 2: Prioritize stories (requires data/raw/ to have batches)
python3 -m agents.prioritizer

# Stage 3: Generate scripts (requires data/prioritized/)
python3 -m agents.scriptwriter

# Stage 4: Judge scripts (requires data/scripts/)
python3 -m agents.judge
```

Re-render a previously approved script without rerunning the whole pipeline:

```bash
python3 rerun_approved.py --list
python3 rerun_approved.py <story_hash_or_filename>
python3 rerun_approved.py <story_hash_or_filename> --upload
```

Upload a video that is already rendered (after `--dry-run`, or when a run's upload
failed on an expired login or quota) as it is, without rendering it again.
`--list` shows which approved scripts have a render waiting (`rendered`):

```bash
python3 rerun_approved.py <story_hash_or_filename> --upload-only
```

It sends the newest `data/output/<hash>_<name>_final.mp4` for that script (the
OpenLens cut instead when `OPENLENS_ENABLED` is on) with its thumbnail if one was
made, then moves the script to `data/archive` like a normal run does, so a
script already in `data/archive` is never sent again.

---

## Tests

Install the test extras, then run the suite. Tests monkeypatch `pipeline.http_client` and do not need live API keys or network access.

```bash
pip install -r requirements-dev.txt
pytest --cov=agents --cov=pipeline --cov-report=term --disable-socket
```

CI (GitHub Actions) runs `ruff check .` and the same pytest command on every push and pull request.

---

## Docker

```bash
docker build -t content-generation-pipeline .
docker run --rm content-generation-pipeline
docker compose run --rm pipeline
```

The default container command runs the offline test suite. Container files here
are an app runtime, not cloud IaC (see **Infrastructure scope** at the top of
this README). Policy scanning (Checkov/tfsec) does not apply.

---

## Monitoring

Logs are written as JSON lines to `logs/pipeline_YYYYMMDD.log` (fields:
`timestamp`, `level`, `message`, `stage`, `run_id`, `duration_ms`) and as
readable text on the console.

```bash
# Watch live log output
tail -f logs/pipeline_$(date +%Y%m%d).log
```

Pipeline run history (last 100 runs) is stored in `data/pipeline_state.json`.
Aborted runs are recorded with `status: aborted` and `abort_reason`, once: a
run stopped on the time budget is no longer followed by a second `success`
record. A run that made videos but got none of them onto YouTube (for example
an expired login) is recorded as `status: failed` with `failure_reason` and
`uploads_failed`. When `ERROR_WEBHOOK_URL` is set, both POST that payload so a
missed 6-hour OpenClaw slot can still page. The analyst's feedback step runs
once per run, after the uploads.

Poll last-run health as machine-readable JSON (exit 0 = last run succeeded
within 8 hours; exit 1 if missing, stale, aborted, or every upload failed):

```bash
./scripts/health_check.sh
python3 scripts/export_last_run.py
```

`export_last_run.py` prints the most recent `runs[]` record from `data/pipeline_state.json` as JSON.
python3 scripts/summarize_runs.py
```

`summarize_runs.py` prints `{ "total", "by_status" }` from `data/pipeline_state.json`.
python3 scripts/count_seen.py
```

`count_seen.py` prints `{"seen_hashes": N}` from `data/pipeline_state.json`.
python3 scripts/list_seen.py
```

`list_seen.py` prints `{"seen_hashes": [...]}` from `data/pipeline_state.json`.
python3 scripts/count_runs.py
```

`count_runs.py` prints `{"runs": N}` from `data/pipeline_state.json`.
python3 scripts/total_videos_uploaded.py
```

`total_videos_uploaded.py` prints `{"videos_produced": N, "videos_uploaded": M, "runs_with_uploads": K}`.

```

Each `record_run` also writes `data/pipeline_metrics.json` and a Prometheus
text file `data/pipeline_metrics.prom` (`pipeline_runs_total`,
`pipeline_last_run_timestamp_seconds`, `pipeline_last_run_healthy`,
`pipeline_videos_uploaded`) for the same pollers.

---

## Troubleshooting

| Issue | Fix |
|---|---|
| `OPENROUTER_API_KEY not set` | Check `.env` file exists and is populated |
| `YouTube token not found` | Run `python3 auth_youtube.py` |
| `ffmpeg not found` | Install FFmpeg (`brew install ffmpeg` or `apt-get install ffmpeg`) |
| `VOICEBOX_PROFILE_ID is not set` | Create a profile in the Voicebox UI and add its ID to `.env` |
| `Could not connect to Voicebox` / `Voicebox failed 3 time(s)` | Start the Voicebox server and confirm `VOICEBOX_API_URL`; raise `VOICEBOX_RETRIES` if its model takes long to load |
| `No new stories found` | Normal if all stories were seen in the last 6h run |
| Judge keeps rejecting scripts | Lower `APPROVAL_THRESHOLD` in `agents/judge.py` (default 85) |

---

## Security Notes

- `.env`, `youtube_token.json`, and `client_secret.json` are gitignored — never commit them
- All API calls go to HTTPS only (Voicebox may be local HTTP on localhost)
- OpenClaw sandbox restricts file access to the project directory
- No shell exec is allowed from within the pipeline tasks

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

See [LICENSE](LICENSE).
