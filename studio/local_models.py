"""Free models that run on your own computer: fetched once, checked, then kept.

They live in ``~/.cache/content-studio`` (``STUDIO_MODELS_DIR`` overrides), outside
any video folder, so every video shares them. A file is only used once its size
and SHA-256 match what is written here, so a download cut short is never mistaken
for a finished one.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
from dataclasses import dataclass
from pathlib import Path

from pipeline import http_client

log = logging.getLogger(__name__)

_KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
_CHUNK = 1 << 20
_lock = threading.Lock()


class ModelError(RuntimeError):
    """A model file could not be fetched or is not the one expected."""


@dataclass(frozen=True)
class ModelFile:
    name: str
    url: str
    size: int
    sha256: str


KOKORO_MODEL = ModelFile(
    "kokoro-v1.0.onnx",
    f"{_KOKORO}/kokoro-v1.0.onnx",
    325_532_387,
    "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5",
)
KOKORO_VOICES = ModelFile(
    "voices-v1.0.bin",
    f"{_KOKORO}/voices-v1.0.bin",
    28_214_398,
    "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
)

CUTOUT_MODEL = ModelFile(
    "isnet-general-use.onnx",
    "https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx",
    178_648_008,
    "60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a",
)


def folder() -> Path:
    chosen = os.getenv("STUDIO_MODELS_DIR", "").strip()
    return Path(chosen).expanduser() if chosen else Path.home() / ".cache" / "content-studio"


def have(model: ModelFile) -> bool:
    path = folder() / model.name
    return path.is_file() and path.stat().st_size == model.size


def fetch(model: ModelFile) -> Path:
    """The model's path, downloading it the first time."""
    path = folder() / model.name
    with _lock:  # scenes run side by side; only one of them should download
        if not have(model):
            _download(model, path)
    return path


def _download(model: ModelFile, path: Path) -> None:
    log.info("Downloading %s (%d MB, only once)", model.name, model.size // 1_000_000)
    part = path.with_name(path.name + ".part")
    digest = hashlib.sha256()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with http_client.get(model.url, stream=True, timeout=60) as resp:
            resp.raise_for_status()
            with open(part, "wb") as fh:
                for chunk in resp.iter_content(_CHUNK):
                    fh.write(chunk)
                    digest.update(chunk)
        if digest.hexdigest() != model.sha256:
            raise ModelError(f"{model.name} arrived damaged or changed; try again")
        part.replace(path)
    except (OSError, http_client.RequestException) as exc:
        raise ModelError(f"could not download {model.name}: {exc}") from exc
    finally:
        part.unlink(missing_ok=True)
