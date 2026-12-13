"""The psychology / NLP explainer channel, folded in from the video-studio repo.

video-studio made 50-second vertical explainers in four beats (hook, context,
transformation, call to action) for a US audience, with topics from US Google
Trends. Its 110 Remotion compositions each covered one concept; those concepts
are the fallback topic list here, so the channel always has something to make.
"""

from __future__ import annotations

from channels.base import Channel

# One per video-studio composition (src/*.tsx), deduplicated across versions.
CONCEPTS = (
    "Adverbial presuppositions",
    "The agreement frame",
    "The 'as if' frame",
    "The auditory swish",
    "Backtracking",
    "The 'because' loop",
    "4-7-8 breath reset",
    "Calibration: reading micro-signals",
    "Cartesian coordinates for decisions",
    "Chunking up",
    "The circle of excellence",
    "Collapsing anchors",
    "The comparison trap",
    "Complex equivalence",
    "Compulsion blowout",
    "Context reframing",
    "Criteria utilization",
    "The Disney strategy",
    "The Dunning-Kruger effect",
    "Embedded commands",
    "The energy audit",
    "Eye accessing cues",
    "Future pacing",
    "The gratitude flip",
    "Growth mindset",
    "Hakalau: peripheral vision calm",
    "The 'I wonder' frame",
    "Intention reframe",
    "Logical levels of change",
    "Magic words that lower resistance",
    "The mentor model",
    "The meta model",
    "Meta-program filters",
    "Meta states",
    "Metaphorical parts",
    "The Milton model",
    "Mirror neurons",
    "Modal operators",
    "Morning priming",
    "The museum of old beliefs",
    "Nested loops",
    "The new behaviour generator",
    "The outcome frame",
    "Pacing and leading",
    "Parts integration",
    "The pattern interrupt",
    "Perceptual positions",
    "The possibility frame",
    "The power pose debate",
    "Presuppositions",
    "Reality strategy",
    "The SCORE model",
    "Secondary gain",
    "Silencing the inner critic",
    "5-4-3-2-1 sensory grounding",
    "The six-step reframe",
    "Sleight of mouth",
    "Sliding anchors",
    "Spinning feelings",
    "State stacking",
    "The submodality dimmer",
    "The swish pattern",
    "The yes set",
    "Threshold pattern",
    "Time distortion",
    "Timeline: moving the past",
    "Touch anchoring",
    "The two-minute rule",
    "The undo button",
    "VAK: visual, auditory, kinesthetic",
    "Values elicitation",
    "The visual squash",
    "The visual stop sign",
)

CHANNEL = Channel(
    key="psych",
    name="Psychology Shorts",
    audience="United States, ages 18-34, curious about self-improvement",
    niche="psychology and NLP explainers: one mental technique per video",
    trends_geo="US",
    style=(
        "cinematic, moody low-key lighting, dark professional tones with glowing "
        "neural pathways and glassmorphism accents, shallow depth of field, highly "
        "detailed, emotive"
    ),
    script_brief=(
        "A 50-second vertical explainer in four beats. HOOK (0-10s): a pattern "
        "interrupt that names the problem. CONTEXT (10-25s): the psychology behind "
        "it in plain words. TRANSFORMATION (25-40s): one concrete technique the "
        "viewer can try today, step by step. CTA (40-50s): the payoff and an "
        "invitation to follow for one mind technique a day."
    ),
    voices={"edge": "en-US-AriaNeural", "openai": "nova"},
    tags=("Shorts", "psychology", "NLP", "mindset", "selfimprovement", "mentalskills"),
    topics=CONCEPTS,
    timezone="America/New_York",
    publish_slots=("12:00", "15:00", "19:00"),
)
