#!/usr/bin/env python3
"""Turn Quaternius' Universal Base Characters zip into the small models the studio uses.

    python3 scripts/build_characters.py "Universal Base Characters[Standard].zip"

Reads the glTF files inside the free Standard zip (https://quaternius.com, CC0) and
writes ``studio/stage/models/*.glb`` and ``*.jpg``: the same meshes and skeleton,
without the vertex data the studio never reads and with 1024 px JPEG textures. The
result is committed, so this only has to run again when the pack changes.
"""

from __future__ import annotations

import io
import json
import struct
import sys
import zipfile
from pathlib import Path
from typing import Any, Dict, List

from PIL import Image

OUT = Path(__file__).resolve().parent.parent / "studio" / "stage" / "models"
KEEP = ("POSITION", "NORMAL", "TEXCOORD_0", "JOINTS_0", "WEIGHTS_0")
BODIES = {"man": "Superhero_Male_FullBody", "woman": "Superhero_Female_FullBody"}
HAIR = {
    "parted": "Hair_SimpleParted",
    "buzzed": "Hair_Buzzed",
    "buzzed_woman": "Hair_BuzzedFemale",
    "long": "Hair_Long",
    "buns": "Hair_Buns",
    "beard": "Hair_Beard",
}
TEXTURES = {
    # "Dark" and "Light" in the pack are the underwear; the skin is the same in both.
    "man": ("Base Characters/Textures/T_Superhero_Male_Dark.png", 1024),
    "man_normal": ("Base Characters/Godot - UE/T_Superhero_Male_Normal.png", 1024),
    "woman": ("Base Characters/Textures/T_Superhero_Female_Dark_BaseColor.png", 1024),
    "woman_normal": ("Base Characters/Godot - UE/T_Superhero_Female_Normal.png", 1024),
    "eye": ("Base Characters/Textures/T_Eye_Brown.png", 256),
    "hair_1": ("Hairstyles/Textures/T_Hair_1_BaseColor.png", 512),
    "hair_1_normal": ("Hairstyles/Textures/Normals Unity - Godot/T_Hair_1_Normal.png", 512),
    "hair_2": ("Hairstyles/Textures/T_Hair_2_BaseColor.png", 512),
    "hair_2_normal": ("Hairstyles/Textures/Normals Unity - Godot/T_Hair_2_Normal.png", 512),
}


def slim(gltf: Dict[str, Any], data: bytes) -> bytes:
    """One GLB with only what the studio draws: no textures, no spare vertex data."""
    chunks: List[bytes] = []
    views: List[Dict[str, Any]] = []
    accessors: List[Dict[str, Any]] = []
    moved: Dict[int, int] = {}

    def keep(index: int) -> int:
        if index in moved:
            return moved[index]
        accessor = dict(gltf["accessors"][index])
        view = gltf["bufferViews"][accessor["bufferView"]]
        if "byteStride" in view or accessor.get("byteOffset"):
            raise SystemExit("this pack stores its vertices interleaved; update slim()")
        start = view.get("byteOffset", 0)
        raw = data[start : start + view["byteLength"]]
        new = {k: v for k, v in view.items() if k == "target"}
        new.update(buffer=0, byteOffset=sum(map(len, chunks)), byteLength=len(raw))
        chunks.append(raw + b"\0" * (-len(raw) % 4))
        views.append(new)
        accessor["bufferView"] = len(views) - 1
        accessors.append(accessor)
        moved[index] = len(accessors) - 1
        return moved[index]

    meshes = []
    for mesh in gltf["meshes"]:
        parts = []
        for part in mesh["primitives"]:
            kept = {k: keep(v) for k, v in part["attributes"].items() if k in KEEP}
            row = {"attributes": kept, "indices": keep(part["indices"])}
            parts.append({**row, "material": part["material"]})
        meshes.append({"name": mesh["name"], "primitives": parts})
    skins = [
        {**skin, "inverseBindMatrices": keep(skin["inverseBindMatrices"])} for skin in gltf["skins"]
    ]
    body = b"".join(chunks)
    small = {
        "asset": {"version": "2.0", "copyright": "Quaternius (quaternius.com), CC0 1.0"},
        "scene": gltf.get("scene", 0),
        "scenes": gltf["scenes"],
        "nodes": gltf["nodes"],
        "meshes": meshes,
        "materials": [{"name": m["name"]} for m in gltf["materials"]],
        "skins": skins,
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(body)}],
    }
    text = json.dumps(small, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    size = 12 + 8 + len(text) + 8 + len(body)
    header = struct.pack("<4sII", b"glTF", 2, size)
    return (
        header
        + struct.pack("<I4s", len(text), b"JSON")
        + text
        + struct.pack("<I4s", len(body), b"BIN\0")
        + body
    )


def main(pack: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(pack) as z:

        def read(end: str) -> bytes:
            found = [n for n in z.namelist() if n.endswith("/" + end)]
            if len(found) != 1:
                raise SystemExit(f"{end}: found {len(found)} in this zip, expected 1")
            return z.read(found[0])

        rigged = "Hairstyles/Rigged to Head Bone/glTF (Godot -Unreal)/"
        files = {name: f"Base Characters/Godot - UE/{file}" for name, file in BODIES.items()}
        files.update({f"hair_{name}": rigged + file for name, file in HAIR.items()})
        for name, file in files.items():
            model = slim(json.loads(read(file + ".gltf")), read(file + ".bin"))
            (OUT / f"{name}.glb").write_bytes(model)
        for name, (file, size) in TEXTURES.items():
            image = Image.open(io.BytesIO(read(file))).convert("RGB")
            image = image.resize((size, size), Image.Resampling.LANCZOS)
            image.save(OUT / f"{name}.jpg", quality=88)
        (OUT / "LICENSE.txt").write_bytes(read("License_Standard.txt"))
    total = sum(f.stat().st_size for f in OUT.iterdir())
    print(f"{len(list(OUT.iterdir()))} files, {total / 1e6:.1f} MB in {OUT}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(sys.argv[1])
