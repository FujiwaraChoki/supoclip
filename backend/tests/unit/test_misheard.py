"""Names and terms the recogniser misheard: which corrections count, and what they do to the transcript."""

import json

import pytest

from src.media import misheard
from src.media.transcription import load_cached_transcript_data


def _words(text: str) -> list[dict]:
    return [{"text": word, "start": i * 0.5, "end": i * 0.5 + 0.4} for i, word in enumerate(text.split())]


def _fix(first: int, last: int, written: str, said: str, sure: int = 99) -> dict:
    return {"fixes": [{"from": first, "to": last, "written": written, "said": said, "why": "", "sure": sure}]}


@pytest.mark.parametrize("written,said", [("Korak Rambler", "Corach Rambler"), ("ready out", "Radha Yadav"), ("width", "wick"),
                                          ("accept", "except"), ("Yuri Prohaska", "Jiří Procházka"), ("雪芹", "雪琴"), ("won", "one")])
def test_what_was_misheard_sounds_like_it(written, said):
    assert misheard.alike(written, said) >= misheard.SOUNDS_LIKE


@pytest.mark.parametrize("written,said", [("order", "reel"), ("horse", "paraffin"), ("the race", "Cheltenham")])
def test_a_guess_does_not(written, said):
    assert misheard.alike(written, said) < misheard.SOUNDS_LIKE


def test_every_word_keeps_its_time_and_its_punctuation():
    words = _words("and Korak Rambler, wins it")
    fixes = misheard.fixes_of(_fix(1, 2, "Korak Rambler", "Corach Rambler"), words)
    assert fixes == {(500, 900, "Korak"): {"text": "Corach"}}
    assert misheard.fixes_of(_fix(1, 2, "Korak Rambler", "Corach Ramble"), words)[(1000, 1400, "Rambler,")] == {"text": "Ramble,"}


def test_more_words_and_fewer_words():
    words = _words("light the para fin now")
    assert misheard.fixes_of(_fix(2, 3, "para fin", "paraffin"), words) == {
        (1000, 1400, "para"): {"text": "paraffin", "end": 1.9}, (1500, 1900, "fin"): {"text": ""}}
    assert misheard.fixes_of(_fix(2, 2, "para", "bar row"), words) == {(1000, 1400, "para"): {"text": "bar row"}}


def test_one_player_is_not_made_another():
    assert misheard.fixes_of(_fix(1, 2, "Tammy Beaumont", "Danni Wyatt"), _words("for Tammy Beaumont is out")) == {}
    assert misheard.fixes_of(_fix(1, 2, "Smriti Mandana", "Smriti Mandhana"), _words("for Smriti Mandana is out"))
    once = {"from": 1, "to": 1, "written": "Centauri", "said": "Santorin", "why": "", "sure": 99}
    assert misheard.fixes_of({"fixes": [once]}, _words("for Centauri is out")), "one word, and no doubt"
    assert misheard.fixes_of({"fixes": [{**once, "sure": 97}]}, _words("for Centauri is out")) == {}


def test_the_spaces_of_the_recogniser_stay():
    words = [{"text": text, "start": i * 0.5, "end": i * 0.5 + 0.4} for i, text in enumerate([" without", " testing", " the", " word."])]
    assert list(misheard.fixes_of(_fix(1, 3, "testing the word.", "touching the wick"), words).values()) == [{"text": " touching"}, {"text": " wick."}]


@pytest.mark.parametrize("answer", [
    _fix(1, 1, "Korak", "Corach", sure=80),          # not sure
    _fix(0, 0, "Korak", "Corach"),                   # another word than it says
    _fix(1, 1, "Korak", "korak"),                    # already right
    _fix(1, 1, "Korak", "Zebedee"),                  # nothing like it
    _fix(1, 9, "Korak", "Corach"),                   # no such words
    _fix(3, 3, "1997", "1998"),                      # figures
    {"fixes": [{"from": "x"}]}, {},
])
def test_what_is_left_alone(answer):
    assert misheard.fixes_of(answer, _words("and Korak in 1997")) == {}


def test_the_transcript_reads_right_from_then_on(tmp_path, monkeypatch):
    video = tmp_path / "race.mp4"
    said = "they light the para fin and it burns until the width is gone again".split()
    video.with_suffix(".transcript_cache.json").write_text(json.dumps({
        "words": [{"text": word, "start": i * 500, "end": i * 500 + 400} for i, word in enumerate(said)], "text": " ".join(said)}))
    answers = {"fixes": [*_fix(3, 4, "para fin", "paraffin")["fixes"], *_fix(10, 10, "width", "wick")["fixes"]], "cost": 0.001}
    asked = []
    monkeypatch.setattr(misheard, "ask", lambda system, parts, *a, **k: asked.append(parts[0]) or answers)
    words = [{**word, "start": word["start"] / 1000, "end": word["end"] / 1000} for word in load_cached_transcript_data(video)["words"]]
    assert misheard.correct(video, words, "Candles", "k", "m") == (True, 0.001)
    assert "Candles" in asked[0] and "10:width" in asked[0]
    now = load_cached_transcript_data(video)["words"]
    assert " ".join(word["text"] for word in now) == "they light the paraffin and it burns until the wick is gone again"
    assert (now[3]["start"], now[3]["end"]) == (1500, 2400)
    # The next short of the same video asks again and finds nothing new to write down.
    assert misheard.correct(video, words, "Candles", "k", "m")[0] is False


def test_too_little_to_go_by(tmp_path, monkeypatch):
    monkeypatch.setattr(misheard, "ask", lambda *a, **k: pytest.fail("asked"))
    assert misheard.correct(tmp_path / "a.mp4", _words("so they go"), "", "k", "m") == (False, 0.0)


def _talk(*texts):
    return [{"text": text, "start": float(i), "end": i + 0.8} for i, text in enumerate(texts)]


def test_a_name_has_one_spelling_in_the_whole_video(monkeypatch):
    words = _talk("What", "a", "save", "by", "Halibar.", "And", "here", "is", "Hellibach's", "pad", "for", "Bennett", "Canada", "and", "Hellebuyck", "again")
    names = misheard.names_in(words)
    assert set(names) == {"Halibar", "Hellibach", "Bennett", "Canada", "Hellebuyck"}
    asked, fixed = [], {}
    answer = {"names": [{"name": "Connor Hellebuyck", "variants": ["Halibar", "Hellibach", "Canada"], "sure": 98}, {"name": "Binnington", "variants": ["Bennett"], "sure": 60}]}
    monkeypatch.setattr(misheard, "ask", lambda *args, **_: asked.append(args) or answer)
    monkeypatch.setattr(misheard, "register_word_fixes", lambda path, fixes: fixed.update(fixes) or True)
    path = misheard.Path("/videos/one-spelling.mp4")
    misheard.once(path, lambda: words, "The final", "k", "m")
    misheard.once(path, lambda: words, "The final", "k", "m")
    assert len(asked) == 1
    assert {old[2]: new["text"] for old, new in fixed.items()} == {"Halibar.": "Hellebuyck.", "Hellibach's": "Hellebuyck's"}


def test_a_name_heard_as_two_words_becomes_one():
    words = _talk("Here", "is", "Koto", "Zakura's", "grip.", "Then", "Zakura", "wins", "and", "Koto", "Zakura,", "bows")
    answer = {"names": [{"name": "Kotozakura", "variants": ["Zakura", "Koto"], "sure": 97}]}
    fixes = misheard.same_names(answer, words, misheard.names_in(words) | {"Koto": [2, 9], "Zakura": [3, 6, 10]})
    said = [fixes.get(misheard._key(word), {}).get("text", word["text"]) for word in words]
    assert said == ["Here", "is", "Kotozakura's", "", "grip.", "Then", "Kotozakura", "wins", "and", "Kotozakura,", "", "bows"]
    assert fixes[misheard._key(words[2])]["end"] == words[3]["end"]


def test_the_title_tells_the_first_letter_of_a_name():
    words = [{"text": text, "start": i * 0.4, "end": i * 0.4 + 0.35} for i, text in enumerate(" All eyes on I Sullivan. Ronnie Sullivan's shot, says Anna".split(" ")[1:])]
    found = misheard.from_title(words, "Ronnie O'Sullivan's Historical 147 Moment!")
    assert [change["text"] for change in found.values()] == ["O'Sullivan.", "", "O'Sullivan's"]
    assert misheard.from_title(words, "Sullivan's 147") == {} == misheard.from_title(words, "It's All Over")
    assert "O'Sullivan" in misheard.names_in([{"text": t, "start": 0, "end": 1} for t in ("on", "O'Sullivan", "now")])


def test_the_beginning_of_a_word_that_is_said_again_is_not_written():
    words = _words("I sw swam to th- the shore and Mr Mrozek had a b & b by the sea")
    assert [old[2] for old in misheard.broken_off(words)] == ["sw", "th-"]


def test_a_transcript_without_capitals_is_not_asked_about(monkeypatch):
    monkeypatch.setattr(misheard, "ask", lambda *_, **__: pytest.fail("asked"))
    assert misheard.one_spelling(misheard.Path("x.mp4"), _talk("the", "wick.", "Then", "it", "burns"), "", "k", "m") == 0.0


def test_the_finished_words_are_corrected_only_where_it_sounds_nearly_the_same():
    words = _words("Kansas may have an uncomfortable lead and pull out")
    assert misheard.fixes_of(_fix(3, 4, "an uncomfortable", "a comfortable"), words, misheard.PROOF_LIKE)
    assert misheard.fixes_of(_fix(7, 7, "pull", "poor"), words)
    assert misheard.fixes_of(_fix(7, 7, "pull", "poor"), words, misheard.PROOF_LIKE) == {}


def test_a_name_plate_spells_the_name_that_was_heard():
    words = _words("Jorgez with the world record at 16 all")
    fix = _fix(0, 0, "Jorgez", "Flores")
    assert misheard.fixes_of(fix, words, misheard.PROOF_LIKE) == {}
    fix["fixes"][0]["shown"] = "R. FLORES"
    assert [new["text"] for new in misheard.fixes_of(fix, words, misheard.PROOF_LIKE).values()] == ["Flores"]
    score = _fix(6, 6, "16", "15")
    score["fixes"][0]["shown"] = "15:15"
    assert misheard.fixes_of(score, words, misheard.PROOF_LIKE)
    other = _fix(0, 0, "Jorgez", "Vitakick")
    other["fixes"][0]["shown"] = "VITA KICK"
    assert misheard.fixes_of(other, words, misheard.PROOF_LIKE) == {}


def test_the_headline_says_the_name_the_captions_say():
    assert misheard.requoted("Can Jorgez’s back hold?", {"Jorgez": "Flores"}) == "Can Flores’s back hold?"
    assert misheard.requoted("Jorgezinho lifts", {"Jorgez": "Flores"}) == "Jorgezinho lifts"


def test_the_headline_names_whoever_is_named_in_the_picture(monkeypatch):
    asked = []

    def said(**answer):
        monkeypatch.setattr(misheard, "ask", lambda *a, **k: asked.append(1) or {"cost": 0.1, **answer})

    old, new = "Will strongman Jorge break the record?", "Will strongman Flores break the record?"
    said(named="Jorge", plate="R. FLORES", same=False, headline=new)
    assert misheard.by_the_plate(old, "World Deadlift Championships", [b"jpeg"], "k", "m") == (new, 0.1)
    # Nothing but the name, and only the one that is written there.
    said(named="Jorge", plate="R. FLORES", same=False, headline="Can Flores win it all today?")
    assert misheard.by_the_plate(old, "", [b"jpeg"], "k", "m")[0] == old
    said(named="Jorge", plate="R. FLORES", same=False, headline="Will strongman Bishop break the record?")
    assert misheard.by_the_plate(old, "", [b"jpeg"], "k", "m")[0] == old
    said(named="Adam Bishop", plate="M. MITCHELL", same=False, headline="Strongman Mitchell lifts")
    assert misheard.by_the_plate("Strongman Adam Bishop lifts", "", [b"jpeg"], "k", "m")[0] == "Strongman Adam Bishop lifts"
    said(named="Jorge", plate="JORGE FLORES", same=True, headline=new)
    assert misheard.by_the_plate(old, "", [b"jpeg"], "k", "m")[0] == old
    asked.clear()
    assert misheard.by_the_plate(old, "Will Jorge lift?", [b"jpeg"], "k", "m") == (old, 0.0), "the title has the name"
    assert misheard.by_the_plate(old, "", [], "k", "m") == (old, 0.0) and not asked
