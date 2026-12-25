# Painted story videos

A true story told over painted pictures: the person in front moves apart from the
background, a year or a score stands in huge type behind them, and one voice tells it.
It works for any story. `examples/story_argentina_1971.txt` is one.

## Order of work

Stop for a yes after each step.

1. **Story, words only.** Check every name, date and number against two sources and
   write them down. Leave out what the sources disagree on.
2. **Pictures.** Look at all of them together. Real people from behind, in shadow or
   far off; no badges, logos or match footage.
3. **Voice.** A short sample first, then the whole story.
4. **Video.** Make it, watch it through with sound, then share a small copy.

## Writing it

Open on the danger in the first 3 seconds, with no background first. Write about
140 to 155 words a minute, and only lines a camera could show. Join scenes with
"but" or "so". Hold the best picture for the biggest moment and close on one
personal line. Say it like telling a friend a thing you can hardly believe.

## The script

The usual labelled script, with eight extra lines. `Big:` is huge type for that scene.
`Score:` is a small score bar that stays until the next `Score:` or `Score: off`.
`Clock: 79` (or `Clock: 90+3`) puts the match minute (`79'`, `90+3'`) in a small box to the
right of the score bar, or centred on its own when no score is showing. Like `Score:`, it
stays until the next `Clock:` or `Clock: off`.
`Pause: 1.5` holds the picture that many seconds with no voice and no captions before
the scene's line, so the big moment lands in silence. The scene's sound effect plays
at its start and music carries on. Once or twice in a story is plenty.
`Confetti: on` lets confetti fall through the scene, or name the colours:
`Confetti: skyblue white gold`. Give it to scenes in a row and it keeps falling
across the cut.
`Haze: on` lets warm gold haze drift over the lower part of the picture, or name the
colours: `Haze: skyblue`. The words stay in front of it. It suits floodlights, smoke and
cold mornings; leave most scenes without it.
`Sweep: on` glides one soft diagonal band of warm white light once left to right across
that scene's picture and haze, behind the words, score, clock, confetti and captions. Name
a colour with `Sweep: gold` or `Sweep: skyblue`; `Sweep: off` turns it off. It starts 0.3
seconds into the scene and takes about 1.2 seconds (or finishes just before a shorter
scene ends).
`Underline: on` draws a rough hand-drawn chalk line from left to right under that scene's
`Big:` words just after they land (0.3 seconds in, taking about 0.4 seconds), then holds
it until the scene ends. Name a colour with `Underline: gold` or `Underline: skyblue`;
`Underline: off` turns it off. A scene with no `Big:` words ignores it. With moving layers
it sits behind the person, just like the `Big:` words. In the studio page
(`make_video.py --ui`), the closed Effects section under the script box adds any of
these lines to the scene the cursor is in and lets you tick Painted look for
`--finish painted`.

```text
Scene 3
Visual: Two lines of players walking out of a tunnel, seen from behind, oil painting
Big: 1971
Voiceover: Mexico, 1971. A World Cup that FIFA refused to recognise.
```

Write the score at every goal. `make_video.py story.txt --review` (free) warns when a
score goes down, jumps by two goals, or disagrees with the big type, and lists each score
with the other facts to check. It can't tell you who scored first; look that up.

## Make it

```bash
pip install -r requirements-layers.txt
python3 make_video.py examples/story_argentina_1971.txt \
    --animate layers --finish painted --caption-look story --tts gemini --sfx made
```

Use pictures you already have by scene number: `--picture 1=01.png --picture 2=02.png`
with `--from-plan data/videos/<slug>/plan.json`. Draw the first ones only and look
before making the whole video: `--sample 2`.

## Voice

`--tts gemini` speaks with Google's `Charon` voice (`--voice` picks another) using
`GEMINI_API_KEY`. `STUDIO_VOICE_INSTRUCTIONS` says how to tell it. Each scene is one
request and the free tier allows only a few a day. A line already spoken is kept, so
running again carries on from where it stopped. `--tts edge` or `--tts kokoro` are
free without that limit. Word times are measured with faster-whisper when it is
installed, and estimated otherwise.

## Look and sound

`--finish painted` adds a vignette and film grain, and a short shake and flash when
big type lands. `--sfx made` makes its own heartbeat, boot kick, goal net, boom and
whoosh, matched to the script's `SFX:` lines.

## What the hand-built Argentina v Egypt reel had that this does not

Crowd noise and music tracks (add your own with `--sfx` and `--music`).
