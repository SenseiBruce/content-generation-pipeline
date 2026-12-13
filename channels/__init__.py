"""Channels: one pipeline, several YouTube channels.

Capital Architects (finance news for India) runs through ``run_pipeline.py``.
Other channels are described by a :class:`channels.base.Channel` and run with
``run_channel.py``, rendering through the script-to-video studio.
"""

from __future__ import annotations

from typing import Dict

from channels.base import Channel
from channels.psych import CHANNEL as PSYCH

CHANNELS: Dict[str, Channel] = {PSYCH.key: PSYCH}


def get_channel(key: str) -> Channel:
    try:
        return CHANNELS[key]
    except KeyError:
        known = ", ".join(sorted(CHANNELS))
        raise KeyError(f"unknown channel '{key}' (known: {known})") from None
