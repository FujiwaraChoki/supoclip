"""Offline ballot construction, with synthetic payloads only."""
import json
import re

import pytest

from scripts.compare_highlights import make_ballot


def test_matched_ballot_caps_at_fifty_balances_sides_and_hides_filenames(tmp_path):
    left, right = tmp_path / "earlier", tmp_path / "current"
    for folder in (left, right):
        folder.mkdir()
        for n in range(55):
            (folder / f"source-{n}.mp4").write_text(f"{folder.name}:{n}")
    (left / "unmatched.mp4").write_text("missing mate")
    out = tmp_path / "ballot"
    assert make_ballot(left, right, out, ("Old", "New")) == 50
    page = (out / "index.html").read_text()
    assert "source-" not in page and "unmatched" not in page
    ballot = json.loads(re.search(r"const ballot=(.*)", page)[1])
    assert sum(ballot["sides"]) == 25
    seen = set()
    for n, side in enumerate(ballot["sides"]):
        a, b = [(out / f"{n}-{letter}.mp4").read_text().split(":") for letter in "AB"]
        assert a[1] == b[1]
        assert [a[0], b[0]][side] == "earlier"
        seen.add(a[1])
    assert len(seen) == 50
    with pytest.raises(FileExistsError):
        make_ballot(left, right, out, ("Old", "New"))


def test_ballot_requires_a_match_and_escapes_label_markup(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    args = tmp_path / "a", tmp_path / "b", tmp_path / "out", ("</script><script>", "New")
    with pytest.raises(ValueError):
        make_ballot(*args)
    for source in args[:2]:
        (source / "sample.mp4").touch()
    assert make_ballot(*args) == 1
    assert "</script><script>" not in (args[2] / "index.html").read_text()
