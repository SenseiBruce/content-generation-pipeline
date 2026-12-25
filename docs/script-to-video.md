# Script-to-video pipeline: research, analysis and plan

Goal: paste one script (written by ChatGPT) and get a finished video where the
voice, visuals, motion and captions are all AI-generated. Sound effects are the
one thing added by hand in an editor, so the pipeline also exports what an
editor needs for that.

## 1. Research

### The four attached repos

| Repo | What it does | Worth reusing |
|---|---|---|
| **content-generation-pipeline** (this repo, Python) | Finance-news Shorts factory: RSS → LLM scoring → GPT script → judge → Voicebox TTS → Runware images → FFmpeg stitch → YouTube upload. | `pipeline/http_client` (mockable HTTP), logger, Runware schema, Voicebox call, FFmpeg Ken Burns idea, offline pytest style. |
| **video-studio** (Node + Remotion) | NLP-topic Shorts. Gemini "Nano Banana" images with Pollinations fallback, OpenAI `tts-1`, Remotion word-by-word kinetic captions, many hand-coded compositions. | Word-by-word highlighted caption style, Gemini + Pollinations image providers, the `{title, scenes:[{text, imagePrompt}]}` script shape. |
| **triple-perigee** (Python + moviepy) | JSON `script_text` → sentence split → `edge-tts` → placeholder images → Ken Burns. Telegram intake idea. | `edge-tts` as a free, keyless voice; sentence-based scene splitting; pluggable generator protocol. |
| **openLens / VoiceCut** (FastAPI + React) | Speech-aware editor: Silero VAD, WhisperX word timestamps, auto-editor cuts, SRT/VTT export. | Word-level alignment with Whisper when a TTS gives no timings; SRT export for editors. |

### Open-source projects looked at

* **MoneyPrinterTurbo** (harry0703): topic → script → TTS (Edge, ElevenLabs, Kokoro, Chatterbox…) → stock or AI footage → subtitles (Edge timings, or faster-whisper) → music → MP4, 9:16 / 16:9 / 1:1, batch mode. Borrowed: provider-agnostic TTS with Edge as the free default, subtitles from TTS word timings with Whisper as the fallback, aspect presets.
* **ShortGPT** (RayVentura): LLM "editing engine" that plans assets per segment. Borrowed: one LLM call that plans visuals for the whole video rather than per scene in isolation.
* Open TTS landscape (Kokoro-82M, Chatterbox, Qwen3-TTS, Pocket TTS): Qwen3-TTS is what Voicebox already runs, so local cloned voices are covered through the existing Voicebox provider.
* Image-to-video: **Wan 2.2** (open weights) and **LTX-2** are the current open models; both are hosted on fal.ai with a simple queue API, so real motion is one API key away without a local GPU.

## 2. Analysis: what was missing for script-in, video-out

The existing pipeline writes its own scripts from news, and its schema forces
exactly five scenes of 15–22 words, so it cannot take an arbitrary ChatGPT
script. Specifically missing:

1. **A script parser** for the formats ChatGPT actually produces (labeled
   Visual/Voiceover blocks, markdown tables, plain prose), that keeps the
   narration word for word and pulls stage directions out of what is spoken.
2. **Visual consistency**: per-scene prompts written in isolation drift in look.
3. **Timing from the voice**: scenes must last exactly as long as the narration.
4. **Word-timed captions** (video-studio had them in Remotion only).
5. **Real motion** beyond Ken Burns.
6. **Editor handoff** for manual SFX: a caption-free cut, separate voice track,
   SRT, and the SFX notes from the script with timestamps.
7. **Provider choice** without code changes, and a free path with no keys.

## 3. Plan (as built)

```
script.txt ─▶ parse ─▶ art direct ─▶ voice ─┐
                                    images ─┼─▶ time ─▶ motion ─▶ assemble ─▶ export
```

| Stage | Module | Default | Alternatives |
|---|---|---|---|
| Parse script into scenes | `studio/parser.py` | rules (labels, tables, prose, JSON) | — |
| Art direction (style guide + per-scene image & motion prompts) | `studio/director.py` | OpenRouter `gpt-4o` if `OPENROUTER_API_KEY` | rule-based prompts |
| Voiceover + word timings | `studio/voice.py` | Edge neural voices (free) | ElevenLabs, OpenAI `gpt-4o-mini-tts`, Kokoro (on this computer), Voicebox/Qwen3-TTS, silent |
| Images | `studio/visuals.py`, `studio/kling.py` | first provider with a key: Kling → Runware → fal FLUX → OpenAI `gpt-image-1` → Gemini; else Pollinations (free) | placeholder |
| Motion | `studio/visuals.py`, `studio/kling.py`, `studio/assemble.py` | Kling image-to-video if keyed, else fal (Wan 2.2) if keyed, else Ken Burns (local FFmpeg) | — |
| Timing & assembly | `studio/assemble.py` | scene = narration + 0.35s; 0.4s crossfades kept in sync | hard cuts |
| Captions | `studio/captions.py` | ASS, 3 words at a time, spoken word highlighted; other looks with `--caption-look` | SRT for editors |
| Orchestration & cache | `studio/run.py`, `make_video.py` | | |

Build order followed: models → parser → director → voice → visuals → assembly
→ captions → CLI → offline tests (silent voice + placeholder images render a
real MP4 in CI).

### Checking a script first (free)

```bash
python3 make_video.py my_script.txt --review
```

Prints the estimated length (about 2.6 spoken words a second) and flags what
tends to cost views on Shorts: a vertical video likely to run past 60 seconds
(or past 3 minutes, when YouTube stops counting it as a Short), an opening
line that takes more than about 4 seconds to say, a scene that keeps one
picture up for more than about 12 seconds, a scene that flashes by, repeated
narration, and a missing or over-long title. Nothing is generated and no key is
needed. `--plan-only` and `--estimate` print the same check, and a render logs
its warnings before it starts. `STUDIO_WORDS_PER_SECOND` changes the pace.

`--review` also lists the spoken lines most worth a fact check: figures, dates,
quotes, and claims such as "first" or "only". It can't tell what is true, and it
doesn't list names. The `--ui` page shows both under a video until it is made.

Add `--split-long` (to a script or to `--from-plan`) and any scene that would
hold one picture for more than about 12 seconds is cut into shorter scenes, at
sentence breaks where it can, then at commas. The first part keeps the scene's
prompts and SFX; the new scenes get their own pictures from the art director.

### Setup for ElevenLabs + Kling

0. On a Mac, `brew install ffmpeg-full`. Homebrew's plain `ffmpeg` is built
   without libass, so it can't burn captions. `ffmpeg-full` is found by itself;
   `FFMPEG_BIN` points at any other build. A render without it stops before any
   paid call (`--no-captions` skips the need).
1. `cp .env.template .env`, then fill in `ELEVENLABS_API_KEY`, `KLING_API_KEY`
   (or `KLING_ACCESS_KEY` + `KLING_SECRET_KEY`) and `OPENROUTER_API_KEY`.
2. `python3 make_video.py --check`. It makes one free call per service, lists
   your ElevenLabs voices, and generates nothing. Put the voice id you want in
   `STUDIO_VOICE` and run the check again until every line says OK.

With those keys set, `auto` picks ElevenLabs for the voice and Kling for both
the stills and the motion. Kling clips are requested at the scene's length
(3–15s on Kling 3.0) with Kling's own audio off, because the voice comes from
ElevenLabs and SFX are added by hand.

When something goes wrong at Kling:

* **Too many tasks at once** (each plan has a limit): new scenes wait for a free
  slot, up to `KLING_BUSY_WAIT` seconds (600).
* **The connection drops, the render is stopped, or a task takes too long:** the
  task id is kept next to the scene's file (`assets/*.task`), and rendering
  again with `--from-plan data/videos/<slug>/plan.json` collects the result
  instead of paying for a new one.
* **No credit, a bad key or a refused prompt:** the scene falls back at once to
  a free picture or Ken Burns move. The end of the run lists every scene that
  got a stand-in and why (also `stand_ins` in `timeline.json`); `--from-plan`
  retries only those.

### Running the same script twice

The second run uses the plan the first one saved, with any edits you made to it,
so finished scenes are free. (The art director words its prompts a little
differently each time; a new plan would mean paying for every picture again.)
`--fresh` writes a new plan on purpose. Changing the script, title, `--aspect`
or `--split-long`, or adding an `OPENROUTER_API_KEY`, also makes a new one.
Empty a scene's `visual_prompt` in `plan.json` to have just that one rewritten.

### Trying one scene first

```bash
python3 make_video.py my_script.txt --sample 1
```

Renders only the first scene (or the first N) with the real voice, picture and
motion, captions included, into `data/videos/<slug>/sample/`. The whole plan is
saved next to it, so when the look and the voice are right, the command it prints
(`--from-plan .../plan.json`) makes the full video and reuses what the sample
already paid for. `--max-cost` applies to the sample's own cost.

### In the browser

```bash
python3 make_video.py --ui
```

To have the page's videos use your sound, start it with `--music` and `--sfx`
(and `--mood` if you like): `make_video.py --ui --music tracks/ --sfx effects/`.

Opens a page where you paste a script and draw its pictures, try another picture
for a scene or say what it should show, make a sample of the first scene, and
then make the whole video, with its price on the button. It runs the same
commands as below, one at a time, with the keys and settings from `.env`
(`STUDIO_MAX_COST` included), so you can switch between the page and the
terminal. Stop lets the scenes in progress finish, keeps them, and starts no
more. The page is only reachable from this computer. `--port` changes its port.

Each video has its own choice of captions, voice and movement. The free voice and the
free 3D look can be picked there even when `.env` names a paid service; "not installed
yet" means the one-time install below is still to do. A finished video is checked by
itself (see "Is it ready to post?"), and buttons under it make the small phone copy and
write the titles and captions.

### Seeing the pictures first

```bash
python3 make_video.py my_script.txt --storyboard
```

Makes one picture per scene, no voice and no motion, and writes
`storyboard.html`: each picture next to its narration. Motion is most of what a
video costs, so this is the time to fix a picture. Add `--redo 3` for another
take of scene 3, or edit its `visual_prompt` in `plan.json`. The render then
reuses every picture you kept. `--max-cost` applies to the pictures only.

### Using your own picture

```bash
python3 make_video.py --from-plan data/videos/<slug>/plan.json --picture 3=~/Desktop/photo.jpg
python3 make_video.py --from-plan data/videos/<slug>/plan.json --remove-picture 3
```

Scene 3 shows your picture instead of an AI one, at $0 in every price and limit.
Repeat `--picture` for more scenes. Both options carry on to the render; add
`--storyboard` to stop at the pictures, or `--plan-only` to only change the plan.
On the `--ui` page it is the "Use my own picture" button on each scene, and "Show
the scenes first" lists the scenes of a new script before any picture is drawn.

* JPEG, PNG, WebP, GIF, BMP, TIFF and AVIF work, up to 40 MB on the page. Export
  an iPhone HEIC photo as JPEG first (Preview can).
* Photos are turned upright. A shape close to the video's fills the frame; any
  other is shown whole over a blurred copy of itself. See-through parts become white.
* The video keeps its own copy in `assets/`, so your file can move or go, and so
  can the video's folder. Copies are never deleted, not even by `--remove-picture`.
* `--fresh` or an edited script keeps it for every scene whose words didn't change.
* `--redo 3` refuses, because there is nothing to draw again. With
  `--redo-part motion`, `voice` or `all` it works and leaves your picture alone.
* With AI motion the scene still needs a clip, at the usual price, and a new one
  when you change the picture. The picture is then sent to Kling or fal, and the
  first scene's to Gemini for the thumbnail if `GEMINI_API_KEY` is set.

### Free voice on your computer

```bash
pip install -r requirements-kokoro.txt                        # once
python3 make_video.py my_script.txt --tts kokoro
python3 make_video.py my_script.txt --tts kokoro --voice hm_omega   # Hindi
```

Kokoro is the narrator of the painted story reels. It costs $0, needs no key and
sends nothing anywhere. The first video downloads the model (350 MB, kept in
`~/.cache/content-studio`; `STUDIO_MODELS_DIR` moves it); after that it works
offline. `--check --tts kokoro` says whether it is ready.

| Voices | |
|---|---|
| British | `bm_george` (default), `bm_fable`, `bm_lewis`, `bm_daniel`, `bf_emma`, `bf_isabella` |
| American | `am_michael`, `am_fenrir`, `am_puck`, `af_heart`, `af_bella` |
| Hindi (script in Devanagari) | `hm_omega`, `hm_psi`, `hf_alpha`, `hf_beta` |

Spanish, French, Italian and Portuguese voices work too. `STUDIO_VOICE_RATE=-8%`
slows it down.

It guesses at foreign names. To fix one, put it in a file and set
`STUDIO_PRONOUNCE=my_names.json`:

```json
{"Goycochea": "Goy-co-chay-ah", "Di María": "/di məɹˈiːə/"}
```

Between slashes is phonetic spelling (IPA); anything else is read as written. Only
the voice changes: captions keep the script's spelling, and only scenes that say a
changed name are voiced again. Kokoro gives no word times, so captions are timed by
word length; `pip install faster-whisper` measures them instead.

### Moving layers

```bash
pip install -r requirements-layers.txt                        # once
python3 make_video.py my_script.txt --animate layers
```

Whoever is in front of the picture is cut out, the hole behind is filled in, and
the two move at different speeds, so a still looks like a camera gliding through
the scene. It costs $0 and nothing is sent anywhere. The first video downloads the
cut-out model (180 MB, kept in `~/.cache/content-studio`). It works on AI pictures
and on your own (`--picture`), at about 10 seconds a scene.

* It needs something clearly in front: a person, a ball, a hand. A wide landscape
  or a crowd gets the slow zoom instead, and the end of the run says which scenes did.
* People stay still, as in a cut-out. For moving arms and legs use Kling or 3D characters.
* The same picture always gives the same clip. For another one, `--redo` the picture.
* To see the cut-outs, open `assets/layer_*_front.png` and `layer_*_back.png`.

### 3D characters

```bash
pip install -r requirements-characters.txt                    # once; also needs Google Chrome
python3 make_video.py my_script.txt --characters all          # every scene
python3 make_video.py --from-plan data/videos/<slug>/plan.json --characters 2,5
python3 make_video.py --from-plan data/videos/<slug>/plan.json --characters off
```

3D people act out the scene instead of an AI picture. They are drawn on this
computer, so those scenes cost $0 for picture and motion and nothing is sent
anywhere. The people are the free half of Quaternius' Universal Base Characters
(CC0: free to use and sell, no credit needed). Walking, running, sitting, dancing and
the like are recorded moves from Quaternius' Universal Animation Library, also CC0. It has
no football, so kicks, saves and celebrations are written by hand.

`--characters` reads the move, team and place from the narration and writes a `stage`
into each scene of `plan.json`. It is a guess; edit it there and render with `--from-plan`:

```json
"stage": {
  "set": "pitch",
  "shot": "auto",
  "cast": [
    {"move": "celebrate", "kit": "argentina", "number": 10, "beard": true},
    {"move": "wave", "body": "woman", "kit": "casual", "hair": "long"}
  ]
}
```

| Setting | Choices |
|---|---|
| `move` | `stand`, `talk`, `think`, `walk`, `run`, `dribble`, `kick`, `save`, `celebrate`, `skypoint`, `despair`, `wave`, `clap`, `point`, `dance`, `sit`, `sit_talk`, `kneel`, `fall`, `push`, `punch`, `sneak` |
| `kit` | `argentina`, `argentina_away`, `egypt`, `france`, `brazil`, `england`, `spain`, `germany`, `netherlands`, `portugal`, `croatia`, `keeper`, `referee`, `red`, `blue`, `white`, `casual`, `hoodie`, `office`, `dark` |
| `body` | `man`, `woman` |
| `skin` | `light`, `medium`, `tan`, `brown`, `dark` |
| `hair` | man: `parted`, `buzzed`, `bald`; woman: `long`, `buns`, `buzzed`, `bald` |
| `hair_colour` | `black`, `brown`, `light_brown`, `blonde`, `red`, `grey` |
| `set` | `pitch`, `pitch_day`, `studio`, `picture` |
| `shot` | `auto`, `full`, `medium`, `close`, `low`, `side`, `behind`, `goal`, `orbit`, `wide` |

Also `number` (0 to 99), `beard`, `face` (degrees: 0 looks at the camera, 90 right,
180 away), `x` and `z` (metres right and towards the camera) for each person, and
`colour` for the studio. A scene takes up to six people.

* `"set": "picture"`, or a scene with your own picture, puts the people in front of
  that picture. An AI picture costs its usual price.
* Kits are team colours only, with no crests or sponsors. Add one in
  `studio/stage/wardrobe.json`.
* The models have no face bones, so mouths and eyes don't move. The moves are
  general ones: a dive, not a copy of one famous save.
* The same stage always gives the same clip, so `--redo` refuses these scenes. Change
  the stage instead.
* Chrome is used if installed, else `playwright install chromium`. `STUDIO_BROWSER`
  names another browser. With no graphics card, one full-size scene takes about a minute.
* `scripts/build_characters.py <zip>` and `scripts/build_moves.py <zip>` make the models
  and the recorded moves again from Quaternius' zips. The animation zip has more moves;
  add one to `CLIPS` there, to `MOVES` in `studio/stage/moves.js` and to `wardrobe.json`.

### Making one scene again

```bash
python3 make_video.py --from-plan data/videos/<slug>/plan.json --redo 3
python3 make_video.py --from-plan data/videos/<slug>/plan.json --redo 2,5 --redo-part voice
```

Gives scene 3 a new picture and clip and reuses everything else, so you pay for
that scene only. `--redo-part` is `picture` (the default), `motion`, `voice` or
`all`. To change what the scene shows, edit its `visual_prompt` in `plan.json`
and render with `--from-plan`; no `--redo` is needed for that.

The old take moves to `assets/old/<n>/`. If the new one is worse, copy those
files back into `assets/` and render with `--from-plan` again. If the provider
fails, the old take is put back by itself.

### Running it

```bash
pip install -r requirements.lock
python3 make_video.py examples/sample_script.md               # 9:16 Short
python3 make_video.py my_script.txt --aspect 16:9             # YouTube landscape
python3 make_video.py my_script.txt --animate fal             # AI motion (FAL_KEY)
python3 make_video.py my_script.txt --plan-only               # review plan.json first
python3 make_video.py --from-plan data/videos/<slug>/plan.json
```

Output in `data/videos/<slug>/`:

* `final.mp4`: captions burned in
* `clean.mp4`: no captions; import into the editor to lay SFX
* `voiceover.wav`, `captions.srt`, `captions.ass`
* `timeline.json`: each scene's start/end, plus `sfx_cues` from the script's SFX lines
* `timeline.fcpxml`, `timeline.edl`, `sfx_markers.edl`: the same timeline for an editor (see below)
* `plan.json`: the editable plan; re-running regenerates only changed scenes

### Caption looks

```bash
python3 make_video.py my_script.txt --caption-look boxed
python3 make_video.py --recaption data/videos/<slug> --caption-look punch
```

| Look | What it looks like | Words at a time (vertical / other) |
|---|---|---|
| `classic` (default) | capitals in vertical videos, black outline, spoken word yellow | 3 / 6 |
| `boxed` | normal letters in one dark box, spoken word yellow | 4 / 7 |
| `punch` | one big white word in the middle of the frame | 1 / 1 |
| `bright` | capitals, a little higher up, spoken word larger and green | 2 / 4 |
| `calm` | small plain white subtitles near the bottom | 6 / 10 |

`--recaption` changes a finished video (and its sample) by burning captions onto
`clean.mp4` again. It makes no voice, picture or motion, so it is free. If it
fails, the video stays as it was. The look is saved in `plan.json`, so later
renders keep it; a new plan starts from the default again. On the `--ui` page it
is the "Captions" list on each video. `captions.srt` has no look and stays the same.

| Variable | Purpose |
|---|---|
| `STUDIO_CAPTION_LOOK` | look for videos that don't have their own |
| `STUDIO_CAPTION_FONT`, `STUDIO_CAPTION_WORDS` | font and words at a time, in place of any look's own |

Every look but `classic` uses a font that comes with macOS. `classic` asks for
Montserrat ExtraBold, which has to be installed. Where a font is missing, FFmpeg
uses another one, so the letters differ but the captions are still there.

### Is it ready to post?

```bash
python3 make_video.py --ready data/videos/<slug>          # a finished video
python3 make_video.py --ready ~/Movies/*.mp4              # any videos, several at once
```

Watches each video once (about 10 seconds for a one-minute reel) and lists what a
viewer or the app would trip on. `FIX` means don't post it yet: it opens on black or
goes black, has no sound or is too quiet, isn't upright, runs over 3 minutes, the sound
and picture end at different times, or iPhones can't play the file. `note` is worth
knowing, such as a stretch where nothing moves, or a length over a minute, where
YouTube blocks a Short that has a famous song on it. Nothing is changed, and the exit
code is 1 when anything needs fixing. It can't judge the story, the facts or whether
a picture looks right.

### A small copy for your phone

```bash
python3 make_video.py --phone-copy data/videos/<slug>          # a finished video
python3 make_video.py --phone-copy ~/Movies/reel.mp4 --phone-mb 15
```

Writes `final_phone.mp4` (or `reel_phone.mp4`) beside the original, which stays as
it is. The copy is under 6.5 MB unless `--phone-mb` says otherwise, small enough for
WhatsApp and quick uploads. It stays at 1080p when that still looks clean, and
drops to 720p or 540p for a long video. If an app won't play it, add
`--phone-codec h264`. Upload `final.mp4` to YouTube and Instagram, not the copy.

### Opening it in an editor

Every render writes three editor files next to `clean.mp4`, so the SFX pass
starts with the scenes cut and every SFX note from the script marked at its
moment:

* **DaVinci Resolve:** File > Import > Timeline, pick `timeline.fcpxml`. The
  clip is cut at each scene, with a marker per scene and per SFX note.
  (Or import `timeline.edl`, then Timeline > Import > Timeline Markers from
  EDL with `sfx_markers.edl`.)
* **Final Cut Pro:** File > Import > XML, pick `timeline.fcpxml`.
* **Premiere Pro:** File > Import, pick `timeline.edl`. Each scene is an event;
  the narration and SFX notes are in its comments.

The files point at `clean.mp4` by its full path. After moving or copying the
folder to another computer, write them again there:

```bash
python3 make_video.py --export-timeline data/videos/<slug>
```

### Three covers to pick from

```bash
python3 make_video.py --covers data/videos/<slug>                 # draws three
python3 make_video.py --covers data/videos/<slug> --use-cover 2   # keeps the second
```

Draws three covers from the video's own pictures, each a different picture and layout:
the opening picture with bold words, a big number (from a `Big:` line) with the words
under it, and a darker one with the words at the foot. Free, no model is asked. The
words are the title's headline; `--thumb-text "..."` gives your own. Instagram cuts a
tall cover to 3:4 on your profile, so the words stay inside that part. The one you use
becomes `thumbnail.jpg`, and making the video again keeps it. In the `--ui` page it is
"Make a cover" under each video, as soon as its pictures are drawn.

### Words to post it with

```bash
python3 make_video.py --posting-kit data/videos/<slug>
python3 make_video.py --posting-kit data/videos/<slug> --languages en,hinglish
```

Writes `posting.md` beside the video: three titles, a caption and up to five
hashtags for each language, ready to paste. English and Hindi unless `--languages`
or `STUDIO_POST_LANGUAGES` says otherwise (`en`, `hi`, `hinglish`, `es`, `bn`, `mr`,
`ta`, `te`). It is one small LLM call with `OPENROUTER_API_KEY`; with `--no-llm` or
no key you get the script's own title and lines, in the script's language.

The top of the page lists what to look at first: whether to turn on the AI label, a
song on a Short over 60 seconds, scenes a fallback made, and any number in the text
that the script does not have. The model is told to add no facts, but read the words
before you post. This command posts nothing.

### Music by mood

`--music` also takes a folder with `tense/`, `triumphant/`, `emotional/` and
`calm/` inside. The mood is read from words in the narration (`--mood` overrides
it), and the same title always gets the same track. A mood with no tracks falls
back to `calm/`, then to files at the top of the folder. `timeline.json` records
the choice under `music`. Only add tracks licensed for every place you post.

```bash
python3 make_video.py my_script.txt --music ~/music
```

### A song with its drop on the big moment

`add_song.py` puts a song on any finished video, including one made outside this
repo. It finds where the song drops and lines that up with the second you give:

```bash
python3 add_song.py reel.mp4 song.mp3 --hit 44.2     # the drop lands on the goal
python3 add_song.py reel.mp4 song.mp3 --start 1:05   # or choose the part yourself
python3 make_video.py my_script.txt --song song.mp3 --song-hit 44.2   # in one go
```

The song stays about 20 dB under the voice (`--under`) and rises in the pauses. It
writes `reel_song.mp4` to hear the result, and `reel_song.txt` with the posting
steps. `reel.mp4` is not changed, and it is the one to post: a copyright song is
licensed by adding it inside Instagram or YouTube, not by being in the uploaded
file. YouTube also blocks a Short over 60 seconds that has a copyright claim, and
the note warns when a video is too long.

### Chord reels: glowing lines that play music

`chord_reel.py` turns a chord progression into a vertical reel. Each note of the harmony
is a glowing line that glides to the next chord, and the synth sound plays exactly what is
drawn. Free, on your own computer.

```bash
pip install -r requirements-chords.txt
python3 chord_reel.py "Am Fmaj7 C G/B Am Fmaj7 Dm7 E7 Am*2" --bpm 68 --title "Midnight train home" -o reel.mp4
python3 chord_reel.py "D Em Bm G" --colours ember --still 8 -o look.jpg   # one frame first
```

`D*2` lasts twice as long, `G/B` puts B in the bass, and `Em=E2,E4,G4,B4,E5` sets the five
notes yourself. Otherwise the notes are chosen so that every line moves as little as it
can. `--colours` is `midnight`, `violet`, `ember` or `forest`; `--handle` puts your @name
under the chord. The opening fall takes one chord, so ten chords at the usual 65 beats a
minute make about 40 seconds.

The sound is made from the chords alone, with no recording in it. Playing a famous song's
melody is still using that song, so add the song inside the app if you want it heard.

### Sound effects

`--sfx <folder>` places the script's SFX cues for you. Name each file for its
sound (`door-slam.wav`, `crowd cheer.mp3`). A cue takes the file sharing the
most words with it and plays at the start of its scene; cues with no match are
left for the editor pass. `timeline.json` lists what was placed under
`sfx_placed`. The effects are in `clean.mp4` too, so don't add them twice.

```bash
python3 make_video.py my_script.txt --sfx ~/sounds
```

### Sound level

Every render brings the soundtrack to -14 LUFS with peaks under -1.5 dB, the
level YouTube plays videos at, so a quiet voice no longer sounds weak next to
other Shorts and a loud one isn't turned down and flattened. It is a two-pass
`loudnorm`, so the level is changed evenly rather than squeezed. With
`--music`, the music dips about 12 dB while the voice speaks and comes back up
in the pauses. `timeline.json` records the target and what was measured under
`loudness`.

| Variable | Default | Purpose |
|---|---|---|
| `STUDIO_LOUDNESS` | `-14` | target in LUFS; `off` leaves the level as it is |
| `STUDIO_MUSIC_DUCK` | `1` | `0` keeps the music at one level under the voice |

### Next steps (not built yet)

* AI background music (e.g. ElevenLabs Music or an open model) instead of your own tracks.
* Driving an editor (e.g. Artcraft) remotely for the SFX pass.
* Character consistency via reference images (Gemini image editing or FLUX Kontext) for scripts with a recurring person.
