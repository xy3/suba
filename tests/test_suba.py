import random
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import main  # noqa: E402

SRT = """1
00:00:01,000 --> 00:00:02,500
<i>Hello</i> there.

2
00:01:03,250 --> 00:01:05,000
Two
lines.
"""

VTT = """WEBVTT

00:00:01.000 --> 00:00:02.500
Hello there.

01:03.250 --> 01:05.000
<v Bob>Short form.</v>
"""


def test_parse_srt(tmp_path):
    p = tmp_path / "a.srt"
    p.write_text(SRT, encoding="utf-8")
    e = main.parse_subtitle(str(p))
    assert [x["start"] for x in e] == [1.0, 63.25]
    assert e[0]["text"] == "Hello there."
    assert e[1]["text"] == "Two\nlines."


def test_parse_vtt_with_short_timestamps(tmp_path):
    p = tmp_path / "a.vtt"
    p.write_text(VTT, encoding="utf-8")
    e = main.parse_subtitle(str(p))
    assert [(x["start"], x["end"]) for x in e] == [(1.0, 2.5), (63.25, 65.0)]
    assert e[1]["text"] == "Short form."


@pytest.mark.parametrize("s", [0.0, 0.29, 3.3, 59.9995, 3599.999, 7384.123])
def test_timestamps_round_trip(s):
    assert main.ts_to_seconds(main.seconds_to_srt_ts(s)) == pytest.approx(s, abs=6e-4)
    assert main.ts_to_seconds(main.seconds_to_vtt_ts(s)) == pytest.approx(s, abs=6e-4)


def test_timestamp_rounding_carries():
    assert main.seconds_to_srt_ts(3.3) == "00:00:03,300"
    assert main.seconds_to_srt_ts(59.9999) == "00:01:00,000"
    assert main.seconds_to_vtt_ts(-2) == "00:00:00.000"


def test_write_round_trip(tmp_path):
    entries = [
        {"start": 1.0, "end": 2.0, "text": "a"},
        {"start": 3.3, "end": 4, "text": "b"},
    ]
    for ext in ("srt", "vtt"):
        p = tmp_path / f"out.{ext}"
        main.write_subtitle(str(p), entries)
        assert main.parse_subtitle(str(p)) == [
            {"start": 1.0, "end": 2.0, "text": "a"},
            {"start": 3.3, "end": 4.0, "text": "b"},
        ]


@pytest.mark.parametrize(
    "audio,sub,expected",
    [
        ("en", "en", "text"),
        ("it", "en", "translate"),
        ("en", "it", "timing"),
        (None, "it", "text"),
    ],
)
def test_choose_strategy(audio, sub, expected):
    assert main.choose_strategy(audio, sub) == expected


@pytest.mark.parametrize(
    "name,code",
    [
        ("movie.ita.srt", "it"),
        ("movie.en.hi.srt", "en"),
        ("Movie.2016.ger.forced.srt", "de"),
        ("movie.srt", None),
    ],
)
def test_lang_from_filename(name, code):
    assert main.lang_from_filename(name) == code


def test_detect_subtitle_language():
    it = [{"text": "Non lo so, perché questo è il mio posto e non ti voglio qui."}] * 10
    en = [{"text": "I know that you are not here, but what is this all about?"}] * 10
    assert main.detect_subtitle_language(it) == "it"
    assert main.detect_subtitle_language(en) == "en"
    assert main.detect_subtitle_language([{"text": "Hi"}]) is None


def _dialogue(seed=1, length=600.0):
    rng = random.Random(seed)
    t, out = 5.0, []
    while t < length:
        d = rng.uniform(0.8, 4.0)
        out.append({"start": t, "end": t + d, "text": "x"})
        t += d + rng.expovariate(1 / 2.5)
    return out


@pytest.mark.parametrize("true_shift", [-12.35, 0.0, 3.2, 41.0])
def test_timing_finds_known_shift(true_shift):
    subs = _dialogue()
    a0, dur = 60.0, 400.0
    # Speech in the audio happens true_shift seconds after the subtitles say.
    audio = main._build_mask(
        [(e["start"] + true_shift, e["end"] + true_shift) for e in subs], a0, a0 + dur
    )
    correction, score, ratio = main.find_offset_by_timing(audio, subs, a0, dur, 60.0)
    assert correction == pytest.approx(true_shift, abs=0.1)
    assert score > 0.9
    assert ratio > 2


def test_timing_refuses_unrelated_subtitles():
    audio = main._build_mask(
        [(e["start"], e["end"]) for e in _dialogue(seed=1)], 60.0, 460.0
    )
    found = main.find_offset_by_timing(audio, _dialogue(seed=2), 60.0, 400.0, 60.0)
    assert found is None or found[2] < 1.4  # below the default --min-peak-ratio


def test_fft_path_matches_direct():
    rng = np.random.default_rng(0)
    sub = (rng.random(5000) > 0.6).astype(np.float64)
    audio = sub[700:3700].copy()
    direct = main._lag_scores(audio, sub)
    assert int(np.argmax(direct)) == 700
    # Large enough that _lag_scores switches to the FFT path.
    big_sub = (rng.random(200_000) > 0.6).astype(np.float64)
    big = main._lag_scores(big_sub[12_345:42_345].copy(), big_sub)
    assert int(np.argmax(big)) == 12_345
    assert float(big[12_345]) == pytest.approx(1.0, abs=1e-6)


def test_dialogue_region_picks_dense_part():
    sparse = [
        {"start": float(t), "end": t + 1.0, "text": ""} for t in range(0, 600, 30)
    ]
    dense = [
        {"start": 300 + i * 2.0, "end": 301 + i * 2.0, "text": ""} for i in range(30)
    ]
    entries = sorted(sparse + dense, key=lambda e: e["start"])
    start = main.find_dialogue_region(entries, 60.0)
    assert 240 <= start <= 300


def test_find_pairs(tmp_path):
    show = tmp_path / "Show"
    show.mkdir()
    for name in [
        "Film (2016).mkv",
        "Film (2016).en.srt",
        "Film (2016).ita.forced.srt",
        "Film (2016).en.srt.unsynced",
        "Film (2016) Extended.mkv",
        "Film (2016) Extended.srt",
        "orphan.srt",
    ]:
        (tmp_path / name).write_text("")
    (show / "S01E01.mp4").write_text("")
    (show / "S01E01.vtt").write_text("")
    pairs = {(s.name, v.name) for s, v in main.find_pairs(tmp_path)}
    assert pairs == {
        ("Film (2016).en.srt", "Film (2016).mkv"),
        ("Film (2016).ita.forced.srt", "Film (2016).mkv"),
        ("Film (2016) Extended.srt", "Film (2016) Extended.mkv"),
        ("S01E01.vtt", "S01E01.mp4"),
    }


def _match(sub_t, video_t):
    return (sub_t, video_t, 1.0, {"start": sub_t, "text": ""}, {"start": 0, "text": ""})


def test_consensus_needs_agreement():
    agree = [_match(t, t - 2.0) for t in (100, 130, 170, 220)]
    stray = [_match(150, 40), _match(260, 300)]
    diff, scale, _, n, total, _ = main.consensus_offset(agree + stray)
    assert diff == pytest.approx(2.0) and scale == 1.0 and (n, total) == (4, 6)
    assert (
        main.consensus_offset([_match(100, 10), _match(150, 90), _match(200, 30)])
        is None
    )


def test_consensus_detects_pal_drift():
    pal = 23.976 / 25.0
    # A PAL track: subtitle times run 4% fast against the video.
    matches = [_match(t * pal + 1.0, t) for t in range(400, 700, 30)]
    diff, scale, label, n, total, _ = main.consensus_offset(matches)
    assert scale == pytest.approx(25.0 / 23.976) and "PAL" in label
    assert n == total
    assert main.consensus_offset(matches, try_scales=False) is None


def test_snap_to_voice_sharpens_a_rough_offset():
    import numpy as np

    rng = np.random.default_rng(3)
    entries, t = [], 5.0
    while t < 600:
        d = rng.uniform(0.8, 4.0)
        entries.append({"start": t, "end": t + d, "text": "x"})
        t += d + rng.uniform(0.3, 5.0)
    # Voice track: the subtitles' speech, 7.30 s later than the file says.
    voice = np.zeros(int(620 / main.VOICE_RES))
    for e in entries:
        a, b = (int((t + 7.3) / main.VOICE_RES) for t in (e["start"], e["end"]))
        voice[a:b] = 1
    snapped = main.snap_to_voice(voice, 0.0, entries, -7.0)  # 0.3 s off
    assert snapped is not None and abs(snapped[0] - -7.3) < 0.015
    # With nothing to hear, the rough answer stands.
    assert main.snap_to_voice(np.zeros_like(voice), 0.0, entries, -7.0) is None


def test_without_whisper_auto_falls_back_to_timing():
    assert main.early_strategy("auto", "en", "en", have_whisper=False) == "timing"
    assert main.early_strategy("auto", None, None, have_whisper=False) == "timing"
    assert main.early_strategy("auto", "en", "en", have_whisper=True) == "text"
    assert main.early_strategy("auto", None, "en", have_whisper=True) is None
    assert main.early_strategy("auto", "en", "it", have_whisper=True) == "timing"
    # Asked for text explicitly: still needs Whisper, so no silent switch.
    assert main.early_strategy("text", "en", "en", have_whisper=False) is None


def _recut_track(jump, seed=5):
    """Lines on a video timeline, a speech mask of them, and the subtitle file
    for a release with `jump` s more footage halfway: +5 s, then +5+jump s."""
    rng = random.Random(seed)
    video, t = [], 10.0
    while t < 1500:
        d = rng.uniform(1.0, 4.0)
        video.append((t, t + d))
        t += d + rng.expovariate(1 / 3.0)
    mask = np.zeros(int(1520 / main.MASK_RESOLUTION))
    for a, b in video:
        mask[int(a / main.MASK_RESOLUTION) : int(b / main.MASK_RESOLUTION)] = 1
    k = len(video) // 2
    subs = [
        {"start": a + s, "end": b + s, "text": f"line {i}"}
        for i, (a, b) in enumerate(video)
        for s in [5.0 + (jump if i >= k else 0.0)]
    ]
    return video, mask, subs, k


def test_find_cuts_splits_a_recut_track_at_the_cut():
    _, mask, subs, k = _recut_track(30.0)
    parts, conflict = main.find_cuts(mask, 0.0, subs, 5.0, 300.0, 1.4)
    assert conflict is None
    assert [i for i, _ in parts] == [0, k]
    assert parts[0][1] == pytest.approx(5.0, abs=0.1)
    assert parts[1][1] == pytest.approx(35.0, abs=0.1)


def test_find_cuts_leaves_an_ordinary_track_whole():
    _, mask, subs, _ = _recut_track(0.0)
    parts, conflict = main.find_cuts(mask, 0.0, subs, 5.0, 300.0, 1.4)
    assert len(parts) == 1 and conflict is None


def test_apply_parts_maps_each_part_and_drops_lost_footage():
    entries = [
        {"start": 10.0, "end": 12.0, "text": "a"},
        {"start": 20.0, "end": 22.0, "text": "cut scene"},  # not in this video
        {"start": 50.0, "end": 52.0, "text": "b"},
    ]
    # The video lost 30 s after line a: line b sits at 50 - 35 = 15 s, and
    # the cut scene's line would land at 20 - 5 = 15 s, on top of it.
    out = main.apply_parts(entries, [(0, 5.0), (2, 35.0)])
    assert [(e["text"], e["start"]) for e in out] == [("a", 5.0), ("b", 15.0)]


def _fake_ffmpeg(seconds_of_audio, then):
    """A stand-in for ffmpeg: one second of 16 kHz silence per unit, then
    `then` (Python code: hang, exit cleanly, or fail)."""
    code = (
        "import sys, time\n"
        f"sys.stdout.buffer.write(bytes({int(32000 * seconds_of_audio)}))\n"
        "sys.stdout.flush()\n"
        f"{then}\n"
    )
    return [sys.executable, "-c", code]


def _wav_seconds(path):
    import wave

    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()


def test_audio_stream_stops_a_stalled_ffmpeg_and_keeps_what_it_read(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(main, "FFMPEG_STALL", 1.0)
    wav = tmp_path / "a.wav"
    stream = main.AudioStream(_fake_ffmpeg(2, "time.sleep(60)"), str(wav), 16000)
    assert stream.wait()
    assert stream.stalled
    assert _wav_seconds(wav) == pytest.approx(2.0)
    assert "no audio for 1 s" in capsys.readouterr().err


def test_audio_stream_reads_a_normal_run_to_the_end(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "FFMPEG_STALL", 5.0)
    wav = tmp_path / "a.wav"
    stream = main.AudioStream(
        _fake_ffmpeg(3, "sys.exit(0)"), str(wav), 16000, consume=lambda c: len(list(c))
    )
    assert stream.wait()
    assert not stream.stalled
    assert stream.value >= 1
    assert _wav_seconds(wav) == pytest.approx(3.0)


def test_audio_stream_reports_ffmpeg_failing_without_audio(tmp_path):
    stream = main.AudioStream(
        _fake_ffmpeg(0, "sys.exit(1)"), str(tmp_path / "a.wav"), 16000
    )
    assert not stream.wait()


@pytest.mark.parametrize("late", [-25, 0, 7])
def test_seek_error_finds_where_a_chunk_really_starts(late):
    rate = 8000
    audio = (np.random.default_rng(3).standard_normal(60 * rate) * 3000).astype(
        np.int16
    )
    cut = 30 * rate  # the chunk should take over here...
    tail = audio[:cut]
    first = cut - int(main.OVERLAP * rate) + late  # ...but its seek landed off
    assert main._seek_error(tail, audio[first:], rate) == late


def test_seek_error_trusts_the_seek_over_silence():
    rate = 8000
    silence = np.zeros(10 * rate, dtype=np.int16)
    assert main._seek_error(silence, silence, rate) == 0


def test_copy_wav_span_cuts_the_asked_stretch(tmp_path):
    import wave

    rate = main.VAD_SAMPLE_RATE
    src, dst = tmp_path / "film.wav", tmp_path / "span.wav"
    samples = np.arange(10 * rate, dtype=np.int16)
    with wave.open(str(src), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())
    assert main._copy_wav_span(str(src), str(dst), 2.0, 3.0)
    got = main._read_pcm(str(dst))
    assert len(got) == 3 * rate and got[0] == 2 * rate
    assert not main._copy_wav_span(str(src), str(dst), 20.0, 3.0)  # past the end
