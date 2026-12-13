"""Script banks: ready-written scripts (from triple-perigee) rendered through the studio."""

import json
import shutil
from pathlib import Path

import pytest

import make_from_bank
from channels import base, script_bank
from channels.psych import CHANNEL as PSYCH
from channels.script_bank import BankEntry

BANK = [
    {"name": "01_Tiny_Lighthouse", "script": "The light never sleeps. Ships trust it."},
    {"name": "02_The_backpack", "script": "Drop the stones you carry. Walk lighter."},
    {"name": "03_Third_One", "script": "Breathe in. Breathe out. Begin again."},
]


@pytest.fixture
def tmp_root(tmp_path, monkeypatch):
    monkeypatch.setattr(base, "ROOT", tmp_path)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    return tmp_path


@pytest.fixture
def bank_file(tmp_path) -> Path:
    path = tmp_path / "bank.json"
    path.write_text(json.dumps(BANK), encoding="utf-8")
    return path


def test_shipped_bank_is_valid():
    entries = script_bank.load_bank(script_bank.DEFAULT_BANK)
    assert len(entries) == 98
    assert entries[0].name == "01_Lemon_Visualization"
    assert len({e.title.lower() for e in entries}) == len(entries)
    for entry in entries:
        plan = script_bank.to_plan(entry, PSYCH)
        assert " ".join(s.narration for s in plan.scenes).split() == entry.script.split()


def test_titles_from_names():
    assert BankEntry("03_The_Broken_Bowl", "x").title == "The Broken Bowl"
    assert BankEntry("24_The_backpack", "x").title == "The Backpack"
    assert BankEntry("32_1_Percent_Rule", "x").title == "1 Percent Rule"
    assert BankEntry("Plain name", "x").title == "Plain Name"


def test_reads_triple_perigee_shape():
    raw = [{"project_name": "01_Old", "script_text": "Old format still works."}]
    (entry,) = script_bank.parse_bank(raw)
    assert entry == BankEntry("01_Old", "Old format still works.")


@pytest.mark.parametrize(
    "raw, message",
    [
        ({}, "JSON list"),
        ([], "no scripts"),
        (["text"], "not an object"),
        ([{"script": "hi"}], "no name"),
        ([{"name": "a", "script": "  "}], "no script text"),
        ([{"name": "a", "script": "x"}, {"name": "A", "script": "y"}], "used twice"),
        ([{"name": "a_b", "script": "x"}, {"name": "a-b", "script": "y"}], "share a video folder"),
    ],
)
def test_bad_banks_are_rejected(raw, message):
    with pytest.raises(ValueError, match=message):
        script_bank.parse_bank(raw)


def test_load_bank_errors(tmp_path):
    with pytest.raises(ValueError, match="not found"):
        script_bank.load_bank(tmp_path / "missing.json")
    broken = tmp_path / "broken.json"
    broken.write_text("[{", encoding="utf-8")
    with pytest.raises(ValueError, match="not valid JSON"):
        script_bank.load_bank(broken)


def test_find_by_name_title_or_prefix():
    entries = script_bank.parse_bank(BANK)
    assert script_bank.find(entries, "02_the_backpack").name == "02_The_backpack"
    assert script_bank.find(entries, "The Backpack").name == "02_The_backpack"
    assert script_bank.find(entries, "03").name == "03_Third_One"
    with pytest.raises(KeyError, match="no script"):
        script_bank.find(entries, "nope")
    with pytest.raises(KeyError, match="matches 3"):
        script_bank.find(entries, "0")


def test_plan_metadata_and_script_record():
    entry = script_bank.parse_bank(BANK)[0]
    plan = script_bank.to_plan(entry, PSYCH)
    assert plan.title == "Tiny Lighthouse"
    assert plan.style == PSYCH.style and plan.aspect_ratio == "9:16"
    meta = script_bank.metadata(entry, PSYCH)
    assert meta["channel"] == "psych" and meta["title"] == "Tiny Lighthouse"
    assert meta["description"].startswith("The light never sleeps")
    assert meta["script_bank_entry"] == "01_Tiny_Lighthouse"
    record = script_bank.to_script(entry)
    assert record["hook"] == "The light never sleeps." and record["words"] == 7


def test_state_tracks_used_per_bank(tmp_root, bank_file):
    entries = script_bank.load_bank(bank_file)
    assert script_bank.unused(entries, PSYCH, bank_file) == entries
    script_bank.record_used(PSYCH, entries[0], bank_file, video="v.mp4")
    assert [e.name for e in script_bank.unused(entries, PSYCH, bank_file)] == [
        "02_The_backpack",
        "03_Third_One",
    ]
    # Another bank with the same names starts fresh, even with the same file name.
    assert len(script_bank.unused(entries, PSYCH, bank_file.with_name("other.json"))) == 3
    elsewhere = tmp_root / "elsewhere" / bank_file.name
    elsewhere.parent.mkdir()
    elsewhere.write_text(bank_file.read_text(), encoding="utf-8")
    assert len(script_bank.unused(entries, PSYCH, elsewhere)) == 3
    # The concept rotation in state.json is untouched.
    assert not (tmp_root / "data/channels/psych/state.json").exists()


def test_cli_list_and_errors(tmp_root, bank_file, capsys):
    assert make_from_bank.main(["--bank", str(bank_file), "--list"]) == 0
    out = capsys.readouterr().out
    assert "01_Tiny_Lighthouse" in out and "3 of 3 scripts not yet rendered" in out
    assert make_from_bank.main(["--bank", str(bank_file), "--channel", "nope"]) == 2
    assert make_from_bank.main(["--bank", str(bank_file.with_name("x.json"))]) == 2
    assert make_from_bank.main(["--bank", str(bank_file), "--name", "zzz"]) == 2


def test_cli_plan_only_batch_uses_nothing(tmp_root, bank_file):
    args = ["--bank", str(bank_file), "--all", "--plan-only", "--no-llm"]
    assert make_from_bank.main(args) == 0
    videos = tmp_root / "data/channels/psych/videos"
    assert sorted(p.name for p in videos.iterdir()) == [
        "01-tiny-lighthouse",
        "02-the-backpack",
        "03-third-one",
    ]
    folder = videos / "01-tiny-lighthouse"
    plan = json.loads((folder / "plan.json").read_text())
    assert all(s["visual_prompt"] for s in plan["scenes"])
    assert json.loads((folder / "metadata.json").read_text())["channel"] == "psych"
    assert json.loads((folder / "script.json").read_text())["source"] == "script_bank"
    assert script_bank.load_state(PSYCH)["used"] == []


def test_cli_batch_keeps_going_after_a_failure(tmp_root, bank_file, monkeypatch, capsys):
    rendered = []

    class Result:
        def __init__(self, folder):
            self.final = folder / "final.mp4"

    def fake_render(plan, folder, opts):
        if plan.title == "The Backpack":
            raise RuntimeError("voice service down")
        rendered.append((plan.title, opts.voice))
        return Result(folder)

    monkeypatch.setattr(make_from_bank, "render", fake_render)
    args = ["--bank", str(bank_file), "--count", "3", "--no-llm", "--tts", "edge"]
    assert make_from_bank.main(args) == 1
    assert rendered == [
        ("Tiny Lighthouse", PSYCH.voices["edge"]),
        ("Third One", PSYCH.voices["edge"]),
    ]
    assert "failed: 02_The_backpack" in capsys.readouterr().out
    left = script_bank.unused(script_bank.load_bank(bank_file), PSYCH, bank_file)
    assert [e.name for e in left] == ["02_The_backpack"]
    # The next run picks up only what is left.
    rendered.clear()
    monkeypatch.setattr(make_from_bank, "render", lambda plan, folder, opts: Result(folder))
    assert make_from_bank.main(["--bank", str(bank_file), "--all", "--no-llm"]) == 0
    assert script_bank.unused(script_bank.load_bank(bank_file), PSYCH, bank_file) == []
    assert make_from_bank.main(["--bank", str(bank_file), "--no-llm"]) == 0
    assert "Every script" in capsys.readouterr().out


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_renders_a_real_video_offline(tmp_root, bank_file, monkeypatch):
    monkeypatch.setenv("STUDIO_KENBURNS_UPSCALE", "1")
    args = ["--bank", str(bank_file), "--name", "01", "--no-llm"]
    args += ["--tts", "silent", "--images", "placeholder"]
    assert make_from_bank.main(args) == 0
    folder = tmp_root / "data/channels/psych/videos/01-tiny-lighthouse"
    assert (folder / "final.mp4").stat().st_size > 0
    (row,) = script_bank.load_state(PSYCH)["used"]
    assert row["name"] == "01_Tiny_Lighthouse"
    assert row["bank"] == script_bank.bank_id(bank_file)


def test_bank_id_is_relative_inside_the_repo():
    assert script_bank.bank_id(script_bank.DEFAULT_BANK) == "data/script_banks/resilience.json"


def test_same_titles_get_separate_folders(tmp_root, tmp_path):
    bank = tmp_path / "twins.json"
    twins = [
        {"name": "01_Breathing", "script": "Breathe in slowly."},
        {"name": "02_Breathing", "script": "Breathe out slowly."},
    ]
    bank.write_text(json.dumps(twins), encoding="utf-8")
    assert make_from_bank.main(["--bank", str(bank), "--all", "--plan-only", "--no-llm"]) == 0
    videos = tmp_root / "data/channels/psych/videos"
    assert sorted(p.name for p in videos.iterdir()) == ["01-breathing", "02-breathing"]
