# Script banks

A script bank is a JSON list of finished scripts that need no writing step.
`make_from_bank.py` renders them through the studio, one at a time or in a
batch, in a channel's look and voice.

## Where it came from

The idea and the scripts come from the triple-perigee repo, a moviepy CLI that
turned a list of scripts into videos with Edge voices, blank stills and a Ken
Burns zoom. The studio already does each of those steps (with word-timed
captions, AI images and more voices), so none of triple-perigee's code came
over. What came over:

| triple-perigee | here |
| --- | --- |
| `input_scripts.json`, 98 mindset and resilience scripts | `data/script_banks/resilience.json` |
| one run renders every script in the file | `--count`, `--all`, `--name` |
| a failed script is logged and the run goes on | same; the exit code is 1 if any failed |
| `project_name` / `script_text` fields | read as they are, as well as `name` / `script` |

The scripts are 35 to 121 words, so most make a 15 to 25 second Short.

## Running it

```bash
python3 make_from_bank.py --list                      # ✓ marks scripts already rendered
python3 make_from_bank.py                             # the next unused script
python3 make_from_bank.py --count 5                   # the next five
python3 make_from_bank.py --name "The Broken Bowl"    # by name, title or unique prefix
python3 make_from_bank.py --all --plan-only           # plan.json for everything left
python3 make_from_bank.py --tts silent --images placeholder --no-llm   # free offline preview
python3 make_from_bank.py --bank ../triple-perigee/input_scripts.json
```

The channel is Psychology Shorts unless `--channel` names another. Each video
lands in `data/channels/<channel>/videos/<entry-name>/` with the studio's files,
`script.json` (the entry as written) and `metadata.json` (title, description,
tags and publish slots, in the same shape as the channel's own videos).

To put the rendered videos on YouTube a few a day, use
`python3 run_channel.py psych --publish-next 3` (see "The upload queue" in
`docs/channels.md`).

A script counts as used once its video is rendered. That is recorded in
`data/channels/<channel>/script_bank_state.json`, per bank file (by its path), apart from the
channel's concept rotation in `state.json`. `--plan-only` uses nothing up.

## Voice retries

Like triple-perigee, the voice step tries a failed call again: 3 tries in all,
waiting 2 s then 4 s (`STUDIO_VOICE_RETRIES`, `STUDIO_VOICE_RETRY_DELAY`). An
empty audio file counts as a failure. A missing key, a missing package or a
request the service refuses (4xx other than 408 and 429) fails at once. If the
last try fails, a batch run skips that script and carries on.
