"""Title cards between blocks, the opening card, and chapters that match them."""

import shutil
import subprocess
from pathlib import Path

import pytest

from longcut import metadata, render, subtitles
from longcut.plan import Cut
from longcut.timeline import Segment, segments_for, to_output, total_duration, with_cards
from longcut.units import Unit, Word


def units_every(count, seconds=30.0):
    return [Unit(id=i + 1, start=i * seconds, end=i * seconds + seconds - 1.0, text=f"S{i + 1}.",
                 first_word=i, last_word=i) for i in range(count)]


def a_cut(chapters, ranges=((1, 10),), intro=""):
    return Cut(title="T", description="D.", ranges=list(ranges), chapters=list(chapters), thumbnail_unit=2,
               reason="r", intro=intro)


def test_cards_split_ranges_before_each_chapter_and_shift_time():
    units = units_every(10)
    plain = segments_for([(1, 10)], units, 300.0)
    cut = a_cut([(1, "O que é ética"), (4, "Vergonha na cara"), (8, "Fim")])
    placed = metadata.placed_chapters(cut, units, plain, total_duration(plain))
    segs = with_cards(plain, units, [(uid, t) for _, t, uid in placed], seconds=2.5, intro="Cortella explica ética")
    kinds = [s.card or "content" for s in segs]
    assert kinds == ["Cortella explica ética", "1. O que é ética", "content", "2. Vergonha na cara", "content",
                     "3. Fim", "content"]
    # Offsets run on without gaps; cards add their length to the cut.
    for before, after in zip(segs, segs[1:]):
        assert after.offset == pytest.approx(before.offset + before.duration, abs=0.01)
    assert total_duration(segs) == pytest.approx(total_duration(plain) + 3 * 2.5 + segs[0].duration, abs=0.01)
    # A block starts just before its first sentence, never inside the previous one.
    assert segs[4].start == pytest.approx(max(units[2].end, units[3].start - 0.25))
    # Speech maps past the cards, never onto them.
    assert to_output(segs, units[4].start) == pytest.approx(segs[4].offset + units[4].start - segs[4].start)


def test_chapters_follow_the_cards_and_start_at_zero():
    units = units_every(10)
    plain = segments_for([(1, 10)], units, 300.0)
    cut = a_cut([(1, "O que é ética"), (4, "Vergonha na cara"), (8, "Fim")], intro="Abertura")
    segs = with_cards(plain, units, [(1, "O que é ética"), (4, "Vergonha na cara"), (8, "Fim")], intro="Abertura")
    chapters = metadata.chapter_times(cut, units, segs, total_duration(segs))
    cards = [s for s in segs if s.chapter_unit]
    assert [t for _, t in chapters] == ["1. O que é ética", "2. Vergonha na cara", "3. Fim"]
    assert chapters[0][0] == 0.0  # covers the opening card
    assert [at for at, _ in chapters[1:]] == [c.offset for c in cards[1:]]
    info = metadata.summary(1, cut, units, segs, total_duration(segs), {})
    assert "00:00 1. O que é ética" in info["description"]
    assert info["source_ranges"] == [{"start": plain[0].start, "end": plain[0].end,
                                      "start_clock": info["source_ranges"][0]["start_clock"],
                                      "end_clock": info["source_ranges"][0]["end_clock"]}]
    assert info["intro"] == "Abertura" and len(info["cards"]) == 4


def test_card_titles_are_in_the_srt_but_not_burned_in():
    units = units_every(4)
    segs = with_cards(segments_for([(1, 4)], units, 120.0), units, [(1, "Começo")], seconds=2.5)
    words = [Word(text=f"w{i}", start=u.start + 1, end=u.start + 2) for i, u in enumerate(units)]
    cues = subtitles.build_cues(words, segs)
    assert cues[0].lines == ("1. Começo",) and cues[0].card
    assert "1. Começo" in subtitles.to_srt(cues)
    assert "Começo" not in subtitles.to_ass(cues, 1920, 1080)
    assert cues[1].start >= 2.5  # speech comes after the card


def test_wrap_card_text():
    assert render.wrap_card_text("1. Curto") == "1. Curto"
    top, bottom = render.wrap_card_text("2. Vergonha na cara e a coragem de admitir o erro").split("\n")
    assert abs(len(top) - len(bottom)) < 12


def test_card_inputs_and_silence_in_the_command(tmp_path):
    segs = [Segment(10, 12.5, 0, "1. A", 1), Segment(10, 40, 2.5)]
    files = render.write_card_files(segs, tmp_path, "cut_01")
    command = render.build_command(Path("in.mp4"), segs, tmp_path / "o.mp4", source_size=(1920, 1080),
                                   size=(1920, 1080), fit="blur", has_audio=True, card_files=files)
    graph = command[command.index("-filter_complex") + 1]
    assert "anullsrc=r=48000:cl=stereo" in command and "drawtext=textfile=" in graph
    assert "[1:a:0]" in graph and "[2:v:0]" in graph and "[2:a:0]" in graph
    assert [p.read_text() for p in files[0]] == ["1. A"]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_real_render_with_cards(tmp_path):
    source = tmp_path / "src.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=20",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=20", "-shortest", "-c:v", "libx264",
                    "-c:a", "aac", str(source)], check=True)
    units = units_every(4, seconds=5.0)
    segs = with_cards(segments_for([(1, 4)], units, 20.0), units, [(1, "Começo"), (3, "Vergonha na cara")],
                      seconds=1.0, intro="Uma abertura curta sobre o tema")
    files = render.write_card_files(segs, tmp_path, "cut")
    out = tmp_path / "cut.mp4"
    render.render_cut(source, segs, out, source_size=(640, 360), size=(640, 360), fit="blur", has_audio=True,
                      card_files=files, preset="ultrafast")
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(out)],
                           capture_output=True, text=True, check=True)
    assert float(probe.stdout) == pytest.approx(total_duration(segs), abs=0.3)
