#!/usr/bin/env python3
"""
make_from_bank.py — render ready-written scripts from a script bank, one or many.

    python3 make_from_bank.py --list                      # what's in the bank, what's left
    python3 make_from_bank.py                             # the next unused script
    python3 make_from_bank.py --count 5                   # the next five, one after another
    python3 make_from_bank.py --name 03_The_Broken_Bowl   # one script by name
    python3 make_from_bank.py --all --plan-only           # plans for everything left
    python3 make_from_bank.py --bank ../triple-perigee/input_scripts.json

The default bank, data/script_banks/resilience.json, holds the 98 mindset
scripts from triple-perigee. Videos render through the studio in the channel's
look (Psychology Shorts unless --channel says otherwise) and land in
data/channels/<channel>/videos/<slug>/ with script.json and metadata.json.
A script counts as used once its video is rendered; --plan-only uses nothing.
If one script fails, the rest still run and the exit code is 1.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import List

sys.path.insert(0, str(Path(__file__).parent))

from pipeline.env import load_env

load_env(Path(__file__).parent / ".env")

from channels import CHANNELS, get_channel, script_bank
from channels.base import Channel
from channels.script_bank import BankEntry
from studio import director, voice
from studio.run import Options, render, save_plan

log = logging.getLogger("make_from_bank")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--bank", type=Path, default=None, help="bank file (default: resilience.json)")
    p.add_argument(
        "--channel", default="psych", help=f"channel look and voice ({', '.join(sorted(CHANNELS))})"
    )
    p.add_argument("--list", action="store_true", help="list the bank's scripts and stop")
    pick = p.add_mutually_exclusive_group()
    pick.add_argument("--name", help="render this script (name, title or unique prefix)")
    pick.add_argument("--count", type=int, default=1, help="how many unused scripts to render")
    pick.add_argument("--all", action="store_true", help="every unused script")
    p.add_argument("--plan-only", action="store_true", help="write plan.json files and stop")
    p.add_argument("--tts", default="auto", help="voice provider (default: auto)")
    p.add_argument("--images", default="auto", help="image provider (default: auto)")
    p.add_argument("--animate", default="kenburns", help="kenburns | layers | kling | fal | auto")
    p.add_argument("--no-llm", action="store_true", help="rule-based image prompts, no LLM")
    p.add_argument("--out", type=Path, help="output root (default: data/channels/<key>/videos)")
    return p.parse_args(argv)


def list_bank(entries: List[BankEntry], channel: Channel, bank: Path) -> str:
    done = script_bank.used_names(channel, bank)
    rows = [
        f"{'✓' if e.name.lower() in done else ' '} {e.name}: {len(e.script.split())} words"
        for e in entries
    ]
    left = sum(1 for e in entries if e.name.lower() not in done)
    rows.append(f"{left} of {len(entries)} scripts not yet rendered for {channel.key}")
    return "\n".join(rows)


def choose(args: argparse.Namespace, entries: List[BankEntry], channel: Channel, bank: Path):
    if args.name:
        return [script_bank.find(entries, args.name)]
    fresh = script_bank.unused(entries, channel, bank)
    if args.all:
        return fresh
    return fresh[: max(args.count, 0)]


def make_one(entry: BankEntry, channel: Channel, args: argparse.Namespace, bank: Path) -> Path:
    use_llm = not args.no_llm
    plan = director.direct(script_bank.to_plan(entry, channel), use_llm=use_llm)
    folder = (args.out or channel.data_dir / "videos") / entry.slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "script.json").write_text(
        json.dumps(script_bank.to_script(entry), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (folder / "metadata.json").write_text(
        json.dumps(script_bank.metadata(entry, channel), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    if args.plan_only:
        return save_plan(plan, folder)

    provider = voice.pick_provider(args.tts)
    opts = Options(
        tts=provider,
        voice=channel.voice_for(provider),
        images=args.images,
        animate=args.animate,
        use_llm=use_llm,
    )
    result = render(plan, folder, opts)
    script_bank.record_used(channel, entry, bank, video=str(result.final))
    return Path(result.final)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        channel = get_channel(args.channel)
    except KeyError as exc:
        print(f"error: {exc.args[0]}", file=sys.stderr)
        return 2
    bank = args.bank or script_bank.DEFAULT_BANK
    try:
        entries = script_bank.load_bank(bank)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.list:
        print(list_bank(entries, channel, bank))
        return 0

    try:
        todo = choose(args, entries, channel, bank)
    except KeyError as exc:
        print(f"error: {exc.args[0]}", file=sys.stderr)
        return 2
    if not todo:
        print(f"Every script in {Path(bank).name} has been rendered for {channel.key}.")
        return 0

    failed: List[str] = []
    for i, entry in enumerate(todo, 1):
        print(f"[{i}/{len(todo)}] {entry.title}")
        try:
            path = make_one(entry, channel, args, bank)
        except Exception as exc:  # noqa: BLE001 - one bad script must not stop the batch
            log.exception("Failed to make '%s'", entry.name)
            print(f"  failed: {exc}", file=sys.stderr)
            failed.append(entry.name)
            continue
        print(f"  {'plan' if args.plan_only else 'video'}: {path}")

    made = len(todo) - len(failed)
    print(f"\n{made} of {len(todo)} done" + (f"; failed: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    sys.exit(main())
