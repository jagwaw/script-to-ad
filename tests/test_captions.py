from adpipe.captions import build_ass, chunk_words, estimate_word_timings
from adpipe.tts import chars_to_words


def test_estimate_covers_whole_span_in_order():
    w = estimate_word_timings("Stop scrolling. This is it.", 2.0, 3.0)
    assert [x.word for x in w] == ["Stop", "scrolling.", "This", "is", "it."]
    assert w[0].start == 2.0
    assert all(a.start < b.start for a, b in zip(w, w[1:]))
    assert all(x.end <= 5.0 + 1e-6 for x in w)


def test_chunks_break_on_punctuation_and_size():
    w = estimate_word_timings("One two three four five. Six", 0, 3)
    groups = [[x.word for x in c.words] for c in chunk_words(w, max_words=3)]
    assert groups == [["One", "two", "three"], ["four", "five."], ["Six"]]


def test_ass_has_one_event_per_word(tmp_path):
    w = estimate_word_timings("Hello brave new world", 0, 2)
    out = build_ass(w, tmp_path / "c.ass")
    events = [l for l in out.read_text().splitlines() if l.startswith("Dialogue:")]
    assert len(events) == 4
    assert "PlayResY: 1920" in out.read_text()


def test_ass_escapes_braces(tmp_path):
    w = estimate_word_timings("a {b} c", 0, 1)
    text = build_ass(w, tmp_path / "c.ass").read_text()
    assert "{b}" not in text


def test_elevenlabs_alignment_to_words():
    align = {
        "characters": list("Hi you"),
        "character_start_times_seconds": [0.0, 0.1, 0.2, 0.3, 0.4, 0.5],
        "character_end_times_seconds": [0.1, 0.2, 0.3, 0.4, 0.5, 0.6],
    }
    words = chars_to_words(align)
    assert [(x.word, x.start, x.end) for x in words] == [("Hi", 0.0, 0.2), ("you", 0.3, 0.6)]
