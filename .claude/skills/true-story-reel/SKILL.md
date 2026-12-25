---
name: "true-story-reel"
description: "Use when making a painted, narrated 60 to 90 second vertical reel that tells a true story like a film: football, other sport, history, survival, invention or a person's life."
---

# True story reel

A real story, told by one amazed voice over dark painted pictures, in 1080x1920 at 30 fps.

## Order of work

Stop for Kinshuk's yes after each numbered step.

1. **Story, words only.** Write `FACTS.md`, then the scene list and narration.
2. **Pictures.** Two or three per long scene, all shown on one sheet.
3. **Voice, screen words and timing.** A short voice sample first, then the full voice.
4. **Build.** Assemble, check, render, share a small copy.

## FACTS.md

List every name, date, number, place, weather, clothing and spoken quote the reel will use, each with a source link. Use two separate sources for the facts the story depends on. Where sources disagree, leave the detail out or say so in the narration. Mark imagined words as imagined, for example "I imagine him saying".

## Pick the story shape

| Shape | Use for | Beats |
| --- | --- | --- |
| Comeback | Matches, careers, rescues | Danger, fall, low point, one small human moment, faster and faster rise, payoff |
| Survival | Sea, mountains, war, crashes | Disaster, what is left, clever fix, false hope, worst day, rescue, the number of days |
| Underdog | Inventors, outsiders | Cost of the problem, experts fail, outsider tries, failures, real test, proof number |
| Turning point | One decision in a life | The choice, what it could cost, how they got here, the moment, what it changed |

Every shape opens with the danger in the first 3 seconds, with no background first. Hold the best picture for the end. Close with one personal line.

About 140 to 155 words a minute including pauses. Every line must be something a camera could show. Join scenes with "but" or "so". Explain any special word before using it.

## Look

- One painted world for the whole reel. Choose colours and light that fit the time and place, and write them in the project README.
- People in front of a separate background, with slow push-ins and small drift on every picture.
- Close-ups carry the emotion. Key numbers appear as huge type behind the person.
- Maps, letters, score boards and logbooks belong inside the scene, as real objects.
- Kinshuk rejected a version that was bright, static and had plain captions. Compare each draft with the Argentina v5 storyteller cut before sharing.

## Voice and sound

The voice is someone telling a friend about a thing they can hardly believe: hushed, then amazed, a little heavy. Use short lines, pauses and "wait... WAIT". A newsreader tone is wrong.

Use real-world sounds on the exact frame, near silence at the low point, and no talking over the biggest moment. Final mix -14 LUFS, true peak -1.5 dB or lower.

## Real people, rights and labels

- Show real people from behind, in shadow, at a distance or with hands over the face. Athletes can be known by shirt number.
- Pictures contain no logos, badges, sponsors, news photos or broadcast footage. Photos are for checking facts only.
- For stories with deaths or living victims, keep to reported facts and leave out graphic detail.
- Turn on the AI label when posting, and say in the caption that it is an illustrated retelling.
- Check the licence of every music and sound file, and list credits in `CAPTION.md`.

## Make it with this repository

Full guide: `docs/story-videos.md`. Worked example: `examples/story_argentina_1971.txt`.

```bash
pip install -r requirements-layers.txt
python3 make_video.py story.txt --review                 # length and pacing, free
python3 make_video.py story.txt --plan-only              # writes plan.json
python3 make_video.py --from-plan data/videos/<slug>/plan.json --storyboard   # step 2: the pictures
python3 make_video.py --from-plan data/videos/<slug>/plan.json --sample 2     # step 3: a voice sample
python3 make_video.py --from-plan data/videos/<slug>/plan.json \
    --animate layers --finish painted --caption-look story --sfx made          # step 4
python3 make_video.py --ready data/videos/<slug>         # before sharing
python3 make_video.py --phone-copy data/videos/<slug>    # the small copy
```

- Your own pictures: add `--picture 1=01.png --picture 2=02.png`.
- `Big:` in the script is huge type behind the person, `Score:` a score bar, `SFX:` a sound,
  `Pause: 1.5` a silent beat before the line, `Confetti: skyblue white` confetti,
  `Haze: gold` drifting haze.
- Voice: `--tts gemini` (Charon), `--tts elevenlabs`, or the free `--tts edge` / `kokoro`.

## Cost

Get a yes with the price before any paid call (`--estimate` prints it). ElevenLabs uses
credits, so give the character count. Gemini's free voice allows only a few requests a
day. Never print a key.

## Before sharing

- A sheet of frames from the final file: right clothes, normal hands, no stray letters, nothing from the wrong time period
- A transcript of the final file matches the script
- Every number and date on screen matches `FACTS.md`
- The opening, scene order and ending differ from the last video. YouTube does not pay for videos that look like one template
