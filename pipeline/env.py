"""Load ``.env``, treating values left as they came in ``.env.template`` as not set."""

from __future__ import annotations

import os
import re
from pathlib import Path

from dotenv import load_dotenv

_TEMPLATE_VALUE = re.compile(r"your_\w+_here")


def load_env(path: Path) -> None:
    """Like ``load_dotenv``, but ``your_..._here`` values become empty.

    Emptied rather than removed, so a later ``load_dotenv`` doesn't bring them back.
    """
    load_dotenv(path)
    for name, value in os.environ.items():
        if _TEMPLATE_VALUE.fullmatch(value.strip()):
            os.environ[name] = ""
