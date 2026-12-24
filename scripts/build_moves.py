#!/usr/bin/env python3
"""Turn Quaternius' Universal Animation Library zip into the recorded moves the studio plays.

    python3 scripts/build_moves.py "Universal Animation Library[Standard].zip"

Reads the free Standard zip (https://quaternius.itch.io/universal-animation-library, CC0)
and writes ``studio/stage/models/moves.json``: for each move in ``CLIPS``, how far every
bone is turned from the standing T-pose, 30 times a second. Turns are stored in the
character's own space, so they fit any body with the same bone names. The result is
committed, so this only has to run again to add a move or when the pack changes.
"""

from __future__ import annotations

import base64
import json
import math
import struct
import sys
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

OUT = Path(__file__).resolve().parent.parent / "studio" / "stage" / "models" / "moves.json"
FPS = 30
# The name used by the studio -> the pack's animation.
CLIPS = {
    "walk": "Walk_Loop",
    "jog": "Jog_Fwd_Loop",
    "sprint": "Sprint_Loop",
    "dance": "Dance_Loop",
    "sit": "Sitting_Idle_Loop",
    "sit_talk": "Sitting_Talking_Loop",
    "fall": "Death01",
    "kneel": "Fixing_Kneeling",
    "push": "Push_Loop",
    "sneak": "Crouch_Fwd_Loop",
    "punch": "Punch_Cross",
}
Quat = Tuple[float, ...]
Vec = Tuple[float, ...]


def mul(a: Quat, b: Quat) -> Quat:
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    )


def inverse(q: Quat) -> Quat:
    return (-q[0], -q[1], -q[2], q[3])


def rotate(q: Quat, v: Vec) -> Vec:
    return mul(mul(q, (*v, 0.0)), inverse(q))[:3]


def between(a: Sequence[float], b: Sequence[float], u: float) -> Tuple[float, ...]:
    """Part of the way from one key to the next; quaternions take the short way round."""
    if len(a) == 4:
        if sum(x * y for x, y in zip(a, b)) < 0:
            b = [-x for x in b]
        mixed = [x + (y - x) * u for x, y in zip(a, b)]
        size = math.sqrt(sum(x * x for x in mixed))
        return tuple(x / size for x in mixed)
    return tuple(x + (y - x) * u for x, y in zip(a, b))


class Pack:
    def __init__(self, glb: bytes) -> None:
        size = struct.unpack("<I", glb[12:16])[0]
        self.gltf: Dict[str, Any] = json.loads(glb[20 : 20 + size])
        self.data = glb[28 + size :]
        self.nodes = self.gltf["nodes"]
        self.parent = {c: i for i, n in enumerate(self.nodes) for c in n.get("children", [])}

    def values(self, index: int) -> List[Tuple[float, ...]]:
        accessor = self.gltf["accessors"][index]
        view = self.gltf["bufferViews"][accessor["bufferView"]]
        wide = {"SCALAR": 1, "VEC3": 3, "VEC4": 4}[accessor["type"]]
        if accessor["componentType"] != 5126 or "byteStride" in view:
            raise SystemExit("this pack stores its keys differently; update Pack.values()")
        start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
        flat = struct.unpack_from(f"<{accessor['count'] * wide}f", self.data, start)
        return [flat[i : i + wide] for i in range(0, len(flat), wide)]

    def world(self, local: Dict[Tuple[int, str], Tuple[float, ...]]) -> Dict[int, Tuple[Quat, Vec]]:
        """Every bone's turn and place, with ``local`` in place of the pose in the file."""
        done: Dict[int, Tuple[Quat, Vec]] = {}

        def place(i: int) -> Tuple[Quat, Vec]:
            if i not in done:
                node = self.nodes[i]
                q = local.get((i, "rotation"), tuple(node.get("rotation", (0, 0, 0, 1))))
                p = local.get((i, "translation"), tuple(node.get("translation", (0, 0, 0))))
                if i in self.parent:
                    up_q, up_p = place(self.parent[i])
                    p = tuple(a + b for a, b in zip(up_p, rotate(up_q, p)))
                    q = mul(up_q, q)
                done[i] = (q, p)
            return done[i]

        for i in range(len(self.nodes)):
            place(i)
        return done

    def frames(self, name: str) -> List[Dict[int, Tuple[Quat, Vec]]]:
        clip = next(a for a in self.gltf["animations"] if a["name"] == name)
        tracks = {}
        for channel in clip["channels"]:
            sampler = clip["samplers"][channel["sampler"]]
            times = [t[0] for t in self.values(sampler["input"])]
            key = (channel["target"]["node"], channel["target"]["path"])
            tracks[key] = (times, self.values(sampler["output"]))
        length = max(times[-1] for times, _ in tracks.values())
        out = []
        for n in range(round(length * FPS) + 1):
            now = {}
            for key, (times, values) in tracks.items():
                t = min(max(n / FPS, times[0]), times[-1])
                j = next((k for k in range(1, len(times)) if times[k] >= t - 1e-6), 0)
                if j == 0:
                    now[key] = values[0]
                else:
                    u = min(1.0, (t - times[j - 1]) / (times[j] - times[j - 1]))
                    now[key] = between(values[j - 1], values[j], u)
            out.append(self.world(now))
        return out


def main(zip_path: str) -> None:
    with zipfile.ZipFile(zip_path) as z:

        def read(end: str) -> Pack:
            return Pack(z.read(next(n for n in z.namelist() if n.endswith(end))))

        still, moving = read("/UAL1_Standard.glb"), read("/UAL1_Standard_RM.glb")
    joints = still.gltf["skins"][0]["joints"]
    # Parents first, and without the root and the "leaf" ends, which never turn by themselves.
    bones = [
        i
        for i in sorted(joints, key=lambda i: _depth(still, i))
        if still.nodes[i]["name"] != "root" and "leaf" not in still.nodes[i]["name"]
    ]
    names = {n["name"]: i for i, n in enumerate(still.nodes)}
    rest = still.world({})
    pelvis, root = (
        names["pelvis"],
        next(i for i, n in enumerate(moving.nodes) if n["name"] == "root"),
    )
    tall = rest[pelvis][1][1]
    clips = {}
    for name, source in CLIPS.items():
        frames = still.frames(source)
        travelled = moving.frames(source)
        go = [b - a for a, b in zip(travelled[0][root][1], travelled[-1][root][1])]
        turns: List[int] = []
        hips: List[float] = []
        for frame in frames:
            # In hip heights, so a taller body takes longer steps.
            hips += [round((a - b) / tall, 4) for a, b in zip(frame[pelvis][1], rest[pelvis][1])]
            for i in bones:
                q = mul(frame[i][0], inverse(rest[i][0]))
                turns += [max(-32767, min(32767, round(x * 32767))) for x in q]
        clips[name] = {
            "frames": len(frames),
            "speed": round(go[2] / tall / ((len(frames) - 1) / FPS), 4),
            "hips": hips,
            "turns": base64.b64encode(struct.pack(f"<{len(turns)}h", *turns)).decode(),
        }
        print(f"{name}: {len(frames)} frames, travels {[round(x, 2) for x in go]}")
    about = (
        "Quaternius Universal Animation Library (quaternius.com), CC0 1.0. scripts/build_moves.py"
    )
    text = {
        "_about": about,
        "fps": FPS,
        "bones": [still.nodes[i]["name"] for i in bones],
        "clips": clips,
    }
    OUT.write_text(json.dumps(text, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{OUT}: {OUT.stat().st_size // 1024} KB")


def _depth(pack: Pack, i: int) -> int:
    return 0 if i not in pack.parent else 1 + _depth(pack, pack.parent[i])


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(sys.argv[1])
