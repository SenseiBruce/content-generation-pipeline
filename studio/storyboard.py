"""Every scene's picture on one page, before paying for motion (``--storyboard``).

Pictures cost a few cents each; image-to-video costs many times that. This makes
only the pictures, through the same cache as a full render, and writes
``storyboard.html`` with each one next to its narration. Pictures you keep are
reused by the render, and ``--storyboard --redo 3`` tries a scene again.
"""

from __future__ import annotations

import html
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

from studio import characters, costs, own_picture, run, visuals
from studio.models import VideoPlan

RECORD = "storyboard.json"


@dataclass
class Storyboard:
    page: Path
    cost: Dict[str, Any]
    stand_ins: List[Dict[str, Any]] = field(default_factory=list)


def make(plan: VideoPlan, folder: Path, opts: run.Options, assets: Path) -> Storyboard:
    """Make (or reuse) one picture per scene and write the page."""
    own_picture.check(plan, assets)
    characters.check(plan)
    assets.mkdir(parents=True, exist_ok=True)
    folder.mkdir(parents=True, exist_ok=True)
    run.save_plan(plan, folder)
    provider = visuals.pick_image_provider(opts.images)
    rates = costs.load_rates()
    limit = opts.max_cost if opts.max_cost is not None else costs.max_cost_from_env()
    planned = [
        costs.image_item(costs.picture_provider(s, provider), s.id, plan.aspect_ratio, rates)
        for s in plan.scenes
    ]
    costs.check_budget(costs.summarize(planned, limit), limit)

    before = {p.name: run._stamp(p) for p in assets.iterdir() if p.is_file()}
    with run.worker_pool(opts.workers) as pool:
        jobs = [
            pool.submit(run._make_image, plan, i, assets, provider) for i in range(len(plan.scenes))
        ]
        made = [job.result() for job in jobs]

    items = [
        costs.image_item(
            used, s.id, plan.aspect_ratio, rates, cached=before.get(path.name) == run._stamp(path)
        )
        for s, (path, used, _) in zip(plan.scenes, made)
    ]
    stand_ins = [
        {"scene": s.id, "stage": "image", "wanted": provider, "used": used, "reason": why}
        for s, (_, used, why) in zip(plan.scenes, made)
        if why is not None
    ]
    images = [path for path, _, _ in made]
    record = {
        "scenes": [{"id": s.id, "assets": {"image": p.name}} for s, p in zip(plan.scenes, images)]
    }
    (folder / RECORD).write_text(json.dumps(record, indent=2), encoding="utf-8")
    page = folder / "storyboard.html"
    page.write_text(render_page(plan, images, folder, stand_ins), encoding="utf-8")
    return Storyboard(page, costs.summarize(items, limit), stand_ins)


_CSS = """
:root { color-scheme: light dark; --line: color-mix(in srgb, currentColor 18%, transparent); }
body { font: 16px/1.5 system-ui, sans-serif; max-width: 1200px; margin: 0 auto; padding: 24px; }
h1 { font-size: 24px; margin: 0 0 4px; }
.style { margin: 0 0 24px; opacity: .75; }
ol { list-style: none; margin: 0; padding: 0; display: grid; gap: 24px;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, WIDTHpx), 1fr)); }
li { border: 1px solid var(--line); border-radius: 8px; overflow: hidden; }
img { display: block; width: 100%; aspect-ratio: RATIO; object-fit: cover; }
.text { padding: 12px 16px 16px; }
h2 { font-size: 14px; margin: 0 0 4px; }
p { margin: 0 0 8px; }
.note { font-size: 14px; opacity: .75; margin: 0 0 4px; }
.fallback { font-size: 14px; font-weight: 600; }
"""


def render_page(
    plan: VideoPlan, images: List[Path], folder: Path, stand_ins: List[Dict[str, Any]]
) -> str:
    fallback = {s["scene"]: s for s in stand_ins}
    cards = []
    for scene, image in zip(plan.scenes, images):
        # The file's time makes a browser show a new take instead of its cached one.
        src = Path(os.path.relpath(image, folder)).as_posix() + f"?{image.stat().st_mtime_ns}"
        notes = [("Motion", scene.motion_prompt), ("On screen", scene.on_screen_text)]
        notes.append(("SFX", ", ".join(scene.sfx)))
        lines = [f"<h2>Scene {scene.id}</h2>", f"<p>{html.escape(scene.narration)}</p>"]
        lines += [f'<p class="note">{k}: {html.escape(v)}</p>' for k, v in notes if v]
        if scene.own_picture:
            lines.append('<p class="note">Your own picture</p>')
        if scene.stage:
            moves = ", ".join(person.move for person in scene.stage.cast)
            lines.append(f'<p class="note">3D characters: {moves}</p>')
        if scene.id in fallback:
            s = fallback[scene.id]
            lines.append(
                f'<p class="fallback">Stand-in from {html.escape(s["used"])}: '
                f"{html.escape(s['wanted'])} failed</p>"
            )
        alt = html.escape(scene.visual_prompt, quote=True)
        cards.append(
            f'<li><img src="{html.escape(src, quote=True)}" alt="{alt}">'
            f'<div class="text">{"".join(lines)}</div></li>'
        )
    ratio = plan.aspect_ratio.replace(":", " / ")
    css = _CSS.replace("RATIO", ratio).replace(
        "WIDTH", "420" if plan.aspect_ratio == "16:9" else "240"
    )
    title = html.escape(plan.title)
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{title}: storyboard</title><style>{css}</style></head><body>"
        f'<h1>{title}</h1><p class="style">{html.escape(plan.style)}</p>'
        f"<ol>{''.join(cards)}</ol></body></html>\n"
    )
