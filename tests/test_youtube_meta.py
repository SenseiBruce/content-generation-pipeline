from pipeline import youtube_meta as ym


def test_title_rules():
    assert ym.clean_title("  Why <RBI> cut   rates ") == "Why ‹RBI› cut rates"
    assert ym.clean_title("", "Fallback") == "Fallback"
    long = "word " * 40
    out = ym.clean_title(long)
    assert len(out) <= 100 and out.endswith("…") and not out.endswith(" …")
    assert ym.clean_title("x" * 150).startswith("x" * 98)  # no space: hard cut
    assert len(ym.clean_title("x" * 150)) == 100


def test_description_bytes_and_angles():
    assert ym.clean_description("a < b > c") == "a ‹ b › c"
    text = ("Line about markets 📈\n" * 400).strip()
    out = ym.clean_description(text)
    assert len(out.encode("utf-8")) <= 5000
    assert out.endswith("…") and "\n…" not in out
    assert ym.clean_description(None) == ""


def test_tags_fit_youtube_budget():
    tags = [f"tag number {i}" for i in range(80)] + ["short"]
    out = ym.clean_tags(tags)
    assert ym.tags_length(out) <= 500
    assert out[0] == "tag number 0"
    assert "short" in out  # a short tag later still fits after long ones stop fitting


def test_tags_dedupe_and_strip():
    out = ym.clean_tags(["Finance", "finance", " money ", "a,b", "<x>", "", None, "y" * 101])
    assert out == ["Finance", "money", "a b", "x"]


def test_tag_cost_counts_quotes_and_commas():
    assert ym.tag_cost("rbi") == 3
    assert ym.tag_cost("stock market") == 14
    assert ym.tags_length(["rbi", "stock market"]) == 18


def test_clean_snippet_notes():
    title, desc, tags, notes = ym.clean_snippet(
        "Gold <rally>", "ok", ["gold", "gold", "silver"], "Fallback"
    )
    assert title == "Gold ‹rally›" and desc == "ok" and tags == ["gold", "silver"]
    assert any("title adjusted" in n for n in notes)
    assert any("1 tag(s) dropped" in n for n in notes)
    assert ym.clean_snippet("Fine", "Fine", ["a"])[3] == []


def test_too_many_hashtags_warns():
    desc = " ".join(f"#tag{i}" for i in range(16))
    notes = ym.clean_snippet("t", desc, [])[3]
    assert any("YouTube ignores all of them" in n for n in notes)
