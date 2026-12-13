# OpenLens edit (optional)

[OpenLens](https://github.com/SenseiBruce/openLens) finds silences and filler
words in a video, cuts them, and exports the tighter video with subtitles. Its
command-line mode does this without the web app:

```bash
voicecut cut final.mp4 --out final_openlens --formats mp4,srt -q
```

The pipeline can run that on every video it renders. The step is **off by
default** and never stops a run.

## Turn it on

1. Install OpenLens on the machine that runs the pipeline, so `voicecut` is on
   `PATH` (or point `OPENLENS_COMMAND` at it).
2. Set `OPENLENS_ENABLED=1` in `.env`.

`run_pipeline.py` and `rerun_approved.py` then run OpenLens right after the
stitcher (stage 7a). For `data/output/<hash>_final.mp4` it writes
`data/output/<hash>_final_openlens/` with the cut MP4, the subtitles and
`summary.json` (kept parts, transcript, file paths). The thumbnail and the
YouTube upload use the cut MP4.

If OpenLens isn't installed, exits with an error, times out, or produces no
usable MP4, the pipeline logs a warning and carries on with the original video.

## Settings

| Variable | Default | What it does |
| --- | --- | --- |
| `OPENLENS_ENABLED` | off | `1`, `true`, `yes` or `on` turns the step on |
| `OPENLENS_COMMAND` | `voicecut` | How to start OpenLens, e.g. `python3 -m voicecut` |
| `OPENLENS_FORMATS` | `mp4,srt` | Export formats; `mp4` is always included |
| `OPENLENS_LANGUAGE` | OpenLens's own | Passed to `--language` (`en`, `hi`, `hinglish`, `auto`) |
| `OPENLENS_EXTRA_ARGS` | none | Extra flags, e.g. `--min-gap 0.6 --keep-fillers` |
| `OPENLENS_TIMEOUT` | `900` | Seconds before the step gives up |

The stitcher already burns captions into the video, so the subtitle file is
kept next to the cut MP4 for reuse (for example, as YouTube captions) rather
than burned in again.
