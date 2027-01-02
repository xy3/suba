import argparse
import os
import random
import shutil
import subprocess
import sys
import wave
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


def test_text_after_a_blank_line_stays_in_its_cue(tmp_path):
    p = tmp_path / "a.srt"
    p.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\n<i>One</i>\n\nstill one\n\n"
        "2\n\n00:00:03,000 --> 00:00:04,000\n\nTwo\n",
        encoding="utf-8",
    )
    e = main.parse_subtitle(str(p))
    assert [x["text"] for x in e] == ["One\nstill one", "Two"]
    out = tmp_path / "out.srt"
    main.write_subtitle(str(out), e)
    assert "<i>One</i>\nstill one\n\n2\n" in out.read_text(encoding="utf-8")


def test_vtt_notes_are_not_cue_text(tmp_path):
    p = tmp_path / "a.vtt"
    p.write_text(VTT.replace("\n01:03", "\nNOTE a comment\n\n01:03"), encoding="utf-8")
    e = main.parse_subtitle(str(p))
    assert [x["text"] for x in e] == ["Hello there.", "Short form."]


@pytest.mark.parametrize("encoding", ["cp1252", "cp1251", "utf-8"])
@pytest.mark.parametrize("ext", ["srt", "ass"])
def test_text_keeps_its_bytes_whatever_the_encoding(tmp_path, encoding, ext):
    text = {"cp1251": "Привет"}.get(encoding, "Grüße")
    entries = [{"start": 1.0, "end": 2.0, "text": text}]
    src, out = tmp_path / f"a.{ext}", tmp_path / f"out.{ext}"
    main.write_subtitle(str(src), entries)
    src.write_bytes(src.read_text(encoding="utf-8").encode(encoding))
    main.write_subtitle(str(out), main.parse_subtitle(str(src)))
    assert out.read_bytes() == src.read_bytes()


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
        ("Film (2016).pt-BR.srt", "pt"),  # BR is Brazil, not Breton
        ("Film.zh_TW.srt", "zh"),
        ("Film.en.forced.srt", "en"),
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


def test_consensus_accepts_matches_with_equal_offsets():
    # Two matching lines with the same subtitle and video time produce the
    # same offset. Sorting the (diff, match) pairs must not compare the match
    # payloads, which contain dicts that cannot be ordered.
    first = (
        100.0,
        98.0,
        1.0,
        {"start": 100.0, "text": "one"},
        {"start": 0, "text": ""},
    )
    second = (
        100.0,
        98.0,
        1.0,
        {"start": 100.5, "text": "two"},
        {"start": 0, "text": ""},
    )
    others = [_match(t, t - 2.0) for t in (130, 170, 220)]
    found = main.consensus_offset([first, second] + others, try_scales=False)
    assert found is not None
    assert found[0] == pytest.approx(2.0)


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


def test_timing_skips_whisper_only_when_it_stands_well_clear():
    import argparse

    args = argparse.Namespace(threshold=None, min_peak_ratio=1.4)

    def found(score, ratio, parts=((0, -7.3),), conflict=None):
        return (-7.3, score, ratio, 1.0, "native", list(parts), conflict, None)

    assert main.timing_is_sure(args, found(0.50, 2.0))
    # Passes the usual bar, but close enough to it that the words decide.
    assert not main.timing_is_sure(args, found(0.27, 2.0))
    assert not main.timing_is_sure(args, found(0.50, 1.5))
    # Refusals are never sure, a split film whose parts each held up is.
    assert not main.timing_is_sure(args, None)
    assert not main.timing_is_sure(args, found(0.50, 2.0, conflict=12.0))
    assert main.timing_is_sure(args, found(0.20, 1.1, parts=((0, -7.3), (400, 52.7))))


def test_language_names_resolve_without_importing_whisper():
    import subprocess
    import sys

    code = (
        "import sys, main; "
        "assert main.normalize_lang('Italian') in ('it', None); "
        "assert main.normalize_lang('en') == 'en'; "
        "assert 'torch' not in sys.modules and 'whisper' not in sys.modules"
    )
    root = str(Path(main.__file__).resolve().parent)
    subprocess.run([sys.executable, "-c", code], check=True, cwd=root)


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


def test_find_cuts_finds_two_cuts_at_once():
    # Three parts: no single cut leaves both sides on one offset, so splitting
    # in two finds nothing and all the cuts have to be placed together.
    rng = random.Random(7)
    video, t = [], 10.0
    while t < 2400:
        d = rng.uniform(1.0, 4.0)
        video.append((t, t + d))
        t += d + rng.expovariate(1 / 3.0)
    mask = np.zeros(int(2420 / main.MASK_RESOLUTION))
    for a, b in video:
        mask[int(a / main.MASK_RESOLUTION) : int(b / main.MASK_RESOLUTION)] = 1
    k1, k2 = len(video) // 3, 2 * len(video) // 3
    subs = [
        {"start": a + s, "end": b + s, "text": f"line {i}"}
        for i, (a, b) in enumerate(video)
        for s in [5.0 + (20.0 if i >= k1 else 0.0) + (25.0 if i >= k2 else 0.0)]
    ]
    parts, conflict = main.find_cuts(mask, 0.0, subs, 5.0, 300.0, 1.4)
    assert conflict is None
    assert [i for i, _ in parts] == [0, k1, k2]
    assert [d for _, d in parts] == pytest.approx([5.0, 25.0, 50.0], abs=0.1)


def _tv_recording(breaks, length=4800.0, seed=11):
    """A film's speech with ad breaks inserted, and its ad-free subtitles.

    `breaks` is [(film_time, seconds), ...].  The adverts are talk too, so a
    line put on the wrong side of a break still lands on speech.
    """
    rng = random.Random(seed)
    film, t = [], 10.0
    while t < length:
        d = rng.uniform(1.0, 4.0)
        film.append((t, t + d))
        t += d + rng.expovariate(1 / 3.0)
        if any(t - d - 8 < at <= t for at, _ in breaks):
            t += 8.0  # the dialogue pauses where a break goes
    total = length + sum(x for _, x in breaks) + 30
    mask = np.zeros(int(total / main.MASK_RESOLUTION))

    def on_tv(a):
        return a + sum(x for at, x in breaks if a >= at)

    for a, b in film:
        mask[
            int(on_tv(a) / main.MASK_RESOLUTION) : int(on_tv(b) / main.MASK_RESOLUTION)
        ] = 1
    for at, x in breaks:  # the adverts: talk of their own
        u = at + sum(y for bt, y in breaks if bt < at)
        while u < at + sum(y for bt, y in breaks if bt <= at) - 2:
            d = rng.uniform(1.0, 3.0)
            mask[
                int(u / main.MASK_RESOLUTION) : int((u + d) / main.MASK_RESOLUTION)
            ] = 1
            u += d + rng.uniform(0.3, 1.5)
    subs = [
        {"start": a + 5.0, "end": b + 5.0, "text": f"line {i}"}
        for i, (a, b) in enumerate(film)
    ]
    firsts = [next(i for i, (a, _) in enumerate(film) if a >= at) for at, _ in breaks]
    return mask, subs, firsts


def test_find_cuts_by_slices_finds_every_ad_break():
    breaks = [(900.0, 150.0), (2100.0, 180.0), (3300.0, 150.0)]
    mask, subs, firsts = _tv_recording(breaks)
    parts = main.find_cuts_by_slices(mask, 0.0, subs, 300.0, 1.4)
    assert parts is not None
    assert [i for i, _ in parts] == [0] + firsts
    # Each break pushes the rest of the film later: the offset adds up past
    # --max-shift (300 s), though no single jump does.
    assert [d for _, d in parts] == pytest.approx(
        [5.0, -145.0, -325.0, -475.0], abs=0.2
    )


def test_find_cuts_by_slices_leaves_an_ordinary_track_alone():
    mask, subs, _ = _tv_recording([])
    assert main.find_cuts_by_slices(mask, 0.0, subs, 300.0, 1.4) is None


def test_find_cuts_by_slices_refuses_another_films_subtitles():
    mask, _, _ = _tv_recording([(900.0, 150.0), (2100.0, 180.0)], seed=11)
    _, other, _ = _tv_recording([], seed=99)
    assert main.find_cuts_by_slices(mask, 0.0, other, 300.0, 1.4) is None


def test_pause_credit_grows_with_the_pause_and_stops():
    subs = [
        {"start": 0.0, "end": 1.0},
        {"start": 2.0, "end": 3.0},  # 1 s pause
        {"start": 13.0, "end": 14.0},  # 10 s
        {"start": 114.0, "end": 115.0},  # 100 s: capped
    ]
    credit = main._pause_credit(subs, np.ones(4))
    assert credit[0] == 0.0
    assert credit[1] < credit[2] < credit[3]
    assert credit[3] == pytest.approx(main.PAUSE_CAP / 3.0)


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


def _film(seconds=120, seed=0):
    rng = np.random.default_rng(seed)
    env = rng.normal(40, 10, int(seconds / main.MASK_RESOLUTION))
    voice = (rng.random(int(seconds / main.VOICE_RES)) < 0.4).astype(np.uint8)
    return main.FilmAudio(env, voice)


def test_film_audio_slices_both_tracks_from_the_same_clock():
    film = _film()
    lo, cands = film.masks(10.0, 70.0)
    assert lo == pytest.approx(10.0)
    assert cands and all(len(m) == 1200 for _, m in cands)
    voice = film.voice_between(10.0, 70.0)
    assert len(voice) == 6000
    assert np.array_equal(voice, film.voice[1000:7000])


def test_cache_round_trip_gives_the_same_film(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    film = _film()
    film.save("abc")
    back = main.FilmAudio.load("abc")
    assert back.cached and not film.cached
    assert np.array_equal(back.envelope, film.envelope)  # float16 both ways
    assert np.array_equal(back.voice, film.voice)
    assert main.FilmAudio.load("missing") is None


def test_late_audio_does_not_reuse_the_old_clock(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    video = tmp_path / "movie.mkv"
    video.write_bytes(b"same file before and after upgrading")
    with monkeypatch.context() as old:
        old.setattr(main, "CACHE_VERSION", 1)
        _film().save(main.film_key(video))
    assert main.FilmAudio.load(main.film_key(video)) is None


def test_audio_cache_separates_decoders_and_rejects_v2(tmp_path, monkeypatch):
    video = tmp_path / "movie.mkv"
    video.write_bytes(b"same file")
    monkeypatch.setattr(main, "HAVE_AV", True)
    monkeypatch.setattr(main, "USE_PYAV", True)
    monkeypatch.setattr(main, "DECODE_JOBS", 4)
    av_key = main.film_key(video)
    with monkeypatch.context() as old:
        old.setattr(main, "CACHE_VERSION", 2)
        assert main.film_key(video) != av_key
    monkeypatch.setattr(main, "USE_PYAV", False)
    ff_key = main.film_key(video)
    assert ff_key != av_key
    monkeypatch.setattr(main, "USE_PYAV", True)
    monkeypatch.setattr(main, "DECODE_JOBS", 1)
    assert main.film_key(video) == ff_key


def test_a_broken_cache_entry_is_a_miss(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    (tmp_path / "suba").mkdir()
    (tmp_path / "suba" / "bad.npz").write_bytes(b"not a zip")
    assert main.FilmAudio.load("bad") is None


def test_cache_keeps_under_its_cap(tmp_path, monkeypatch):
    import os

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    for i in range(3):
        _film(seed=i).save(f"f{i}")
        os.utime(tmp_path / "suba" / f"f{i}.npz", (i, i))  # f0 oldest
    size = (tmp_path / "suba" / "f0.npz").stat().st_size
    monkeypatch.setattr(main, "CACHE_MAX_BYTES", 2 * size + size // 2)
    main._prune_cache(tmp_path / "suba")
    assert sorted(f.name for f in (tmp_path / "suba").glob("*.npz")) == [
        "f1.npz",
        "f2.npz",
    ]


def test_notes_are_kept_per_film(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    video = tmp_path / "film.mkv"
    video.write_bytes(b"x" * 5000)
    notes = main.FilmNotes(str(video))
    notes.put("language:base", "fr")
    again = main.FilmNotes(str(video))
    assert again.get("language:base") == "fr"
    monkeypatch.setattr(main, "USE_CACHE", False)
    assert main.FilmNotes(str(video)).get("language:base") is None


def test_film_key_follows_the_content_not_the_name(tmp_path):
    a, b, c = tmp_path / "a.mkv", tmp_path / "b.mkv", tmp_path / "c.mkv"
    a.write_bytes(b"x" * 5000)
    b.write_bytes(b"x" * 5000)
    c.write_bytes(b"x" * 4999 + b"y")
    assert main.film_key(str(a)) == main.film_key(str(b)) != main.film_key(str(c))
    assert main.film_key(str(tmp_path / "missing.mkv")) is None


def test_join_discs_lines_cd2_up_after_cd1():
    cd1 = [{"start": 10.0 * i, "end": 10.0 * i + 2, "text": f"a{i}"} for i in range(40)]
    cd2 = [
        {"start": 5.0 + 10.0 * i, "end": 7.0 + 10.0 * i, "text": f"b{i}"}
        for i in range(40)
    ]
    out, joins = main.join_discs(cd1 + cd2)
    assert joins == [40]
    starts = [e["start"] for e in out]
    assert starts == sorted(starts)
    assert out[40]["start"] == pytest.approx(out[39]["end"] + 2.0)
    assert [e["text"] for e in out] == [e["text"] for e in cd1 + cd2]


def test_join_discs_leaves_a_stray_line_alone():
    lines = [
        {"start": 10.0 * i, "end": 10.0 * i + 2, "text": str(i)} for i in range(80)
    ]
    lines[50] = {**lines[50], "start": 3.0, "end": 4.0}  # one mistimed line
    out, joins = main.join_discs(lines)
    assert joins == [] and out == lines


def test_is_sound_cue_spots_bracketed_sounds_only():
    assert main.is_sound_cue("[door slams]")
    assert main.is_sound_cue("(laughs)\n[music]")
    assert main.is_sound_cue("<i>[thunder]</i>")
    assert main.is_sound_cue("[door slams")  # closing bracket lost
    assert not main.is_sound_cue("[door slams]\n- Who's there?")
    assert not main.is_sound_cue("(whispering) Over here.")
    assert not main.is_sound_cue("Hello.")


def test_sound_cues_move_with_the_speech(tmp_path):
    entries = []
    for k in range(30):
        entries.append({"start": 10.0 * k, "end": 10.0 * k + 2, "text": f"line {k}"})
        if k % 3 == 0:
            entries.append(
                {"start": 10.0 * k + 5, "end": 10.0 * k + 6, "text": "[bang]"}
            )
    spoken = main.spoken_lines(entries)
    assert len(spoken) == 30
    args = argparse.Namespace(
        output=str(tmp_path / "out.srt"), all_entries=entries, spoken=spoken
    )
    # 20 s of footage added before spoken line 15: from there on, 20 s later
    main.write_output(args, [entries[i] for i in spoken], [(0, 1.0), (15, -19.0)])
    out = main.parse_subtitle(args.output)
    assert len(out) == len(entries)
    bangs = [o["start"] for o in out if o["text"] == "[bang]"]
    assert bangs[0] == pytest.approx(5.0 - 1.0)
    # the bang after line 15 (at 155 s) moves with the second part
    assert 155.0 + 19.0 in [pytest.approx(b) for b in bangs]
    assert 125.0 - 1.0 in [pytest.approx(b) for b in bangs]


def test_spoken_lines_keeps_everything_if_most_are_sounds():
    entries = [
        {"start": float(k), "end": k + 0.5, "text": "[music]"} for k in range(40)
    ]
    entries += [{"start": 50.0 + k, "end": 50.5 + k, "text": "hi"} for k in range(5)]
    assert main.spoken_lines(entries) == list(range(45))


def _drifting_voice(entries, diff, slope, length):
    """A voice track where line t is heard at t - (diff + slope * t)."""
    import numpy as np

    voice = np.zeros(int(length / main.VOICE_RES))
    for e in entries:
        d = diff + slope * e["start"]
        a = int((e["start"] - d) / main.VOICE_RES)
        b = int((e["end"] - d) / main.VOICE_RES)
        voice[max(0, a) : max(0, b)] = 1.0
    return voice


def _film_lines(n=1200, seed=3):
    import random

    rng, t, out = random.Random(seed), 30.0, []
    for _ in range(n):
        d = rng.uniform(1.0, 3.5)
        out.append({"start": t, "end": t + d, "text": "x"})
        t += d + rng.expovariate(1 / 2.5)
    return out


def test_fit_drift_finds_a_slow_drift_and_folds_it_into_the_scale():
    entries = _film_lines()
    span = entries[-1]["start"]
    slope = 0.9 / span  # 0.9 s over the film
    voice = _drifting_voice(entries, 12.0, slope, span + 60)
    drift = main.fit_drift(voice, 0.0, entries, 12.0 + slope * span / 2)
    assert drift is not None
    diff, scale = main.apply_drift(drift, 12.0, 1.0)
    for e in (entries[0], entries[len(entries) // 2], entries[-1]):
        want = e["start"] - (12.0 + slope * e["start"])
        assert abs(e["start"] * scale - diff - want) < 0.05


def test_fit_drift_leaves_a_steady_offset_alone():
    entries = _film_lines()
    voice = _drifting_voice(entries, 12.0, 0.0, entries[-1]["start"] + 60)
    assert main.fit_drift(voice, 0.0, entries, 12.0) is None


def test_fit_drift_needs_enough_of_the_film():
    entries = _film_lines(n=300)
    span = entries[-1]["start"]
    voice = _drifting_voice(entries, 0.0, 0.9 / span, span + 60)
    assert main.fit_drift(voice, 0.0, entries, 0.45) is None


def test_follow_wander_keeps_real_wander_and_drops_a_spike():
    xs = [100.0 * k for k in range(8)]
    wander = [0.2, -0.35, 0.1, -0.5, 0.15, -0.6, 0.1, -0.4]
    got = main.follow_wander(xs, wander, 0.0)
    assert got is not None and got[1] == wander
    spike = [0.0, 0.05, 1.2, 0.0, -0.05, 0.4, 0.35, 0.05]
    got = main.follow_wander(xs, spike, 0.0)
    assert got is not None and abs(got[1][2] - 0.025) < 1e-9 and got[1][5] == 0.4


def test_follow_wander_ignores_one_odd_stretch_or_the_credits():
    xs = [100.0 * k for k in range(8)]
    assert (
        main.follow_wander(xs, [0.0, 0.05, 0.0, 0.45, 0.0, 0.05, 0.0, 0.0], 0.0) is None
    )
    assert (
        main.follow_wander(xs, [0.0, 0.05, 0.0, 0.05, 0.0, 0.05, 0.0, 0.42], 0.0)
        is None
    )


def test_follow_wander_leaves_a_steady_file_alone():
    xs = [100.0 * k for k in range(8)]
    assert (
        main.follow_wander(xs, [0.1, -0.1, 0.05, 0.2, -0.15, 0.0, 0.1, -0.2], 0.0)
        is None
    )


def test_apply_warp_moves_each_line_by_its_own_offset():
    entries = [{"start": t, "end": t + 1.0, "text": str(t)} for t in (0.0, 50.0, 100.0)]
    out = main.apply_warp(entries, ([0.0, 100.0], [1.0, 3.0]), 1.0)
    assert [o["start"] for o in out] == [-1.0, 48.0, 97.0]
    assert all(o["end"] - o["start"] == 1.0 for o in out)


@pytest.mark.skipif(
    not main.HAVE_AV or shutil.which("ffmpeg") is None, reason="needs PyAV and ffmpeg"
)
@pytest.mark.parametrize("kind", ["vorbis in mkv, video later", "aac in mka"])
def test_pyav_decoding_lines_up_with_ffmpeg(tmp_path, kind):
    """The PyAV path puts every sample where ffmpeg does, from the start of the
    film and after a seek, even when the seek lands seconds early (AAC in an
    audio-only Matroska file) or the audio starts a little after zero."""
    import subprocess
    import wave

    tone = (
        "aevalsrc='sin(2*PI*(300+40*sin(2*PI*0.3*t))*t)*sin(2*PI*1.7*t)':d=40:s=16000"
    )
    video = tmp_path / ("v.mkv" if kind.startswith("vorbis") else "a.mka")
    if video.suffix == ".mkv":
        extra = [
            "-itsoffset",
            "0.021",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=64x64:d=40",
        ]
        out = ["-map", "0:a", "-map", "1:v", "-c:a", "libvorbis"]
    else:
        extra, out = [], ["-c:a", "aac"]
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", tone, *extra, *out, str(video)],
        check=True,
    )

    def pcm(start, length):
        cmd = main.ffmpeg_pcm(str(video), 16000, start, length)
        return np.frombuffer(
            subprocess.run(cmd, capture_output=True, check=True).stdout, np.int16
        ).astype(float)

    lags = []
    for start in (0.0, 17.3):
        out_wav = tmp_path / f"p{start}.wav"
        main._pyav_piece(str(video), 16000, start, 10.0, str(out_wav))
        with wave.open(str(out_wav)) as w:
            got = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(float)
        want = pcm(start, 10.0)
        mid = want[16000 * 3 : 16000 * 7]
        corr = np.correlate(got[: 16000 * 8], mid, "valid")
        lag = int(np.argmax(corr)) - 16000 * 3
        lags.append(lag)
        assert abs(len(got) - len(want)) <= 16000 * 0.05
    # ffmpeg counts AAC's priming frame as audio and PyAV drops it, so they may
    # differ by one frame; but by the same amount wherever the read starts.
    assert max(abs(x) for x in lags) <= 1100, lags
    assert max(lags) - min(lags) <= 8, lags


ASS_FILE = """[Script Info]
Title: test

[V4+ Styles]
Format: Name, Fontname, Fontsize
Style: Default,Arial,20

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:01.00,0:00:03.50,Default,,0,0,0,,{\\i1}Hello, there{\\i0}\\Nsecond line
Comment: 0,0:00:01.00,0:00:03.50,Default,,0,0,0,,a comment
Dialogue: 0,0:00:05.00,0:00:07.00,Sign,,0,0,0,,{\\p1}m 0 0 l 10 10{\\p0}
Dialogue: 0,0:01:05.00,0:01:07.25,Default,,0,0,0,,Text, with, commas
"""


def test_ass_comes_back_with_only_its_times_changed(tmp_path):
    src = tmp_path / "a.ass"
    src.write_text(ASS_FILE, encoding="utf-8")
    entries = main.parse_subtitle(str(src))
    assert [e["text"] for e in entries] == [
        "Hello, there\nsecond line",
        "",
        "Text, with, commas",
    ]
    assert [bool(e.get("mute")) for e in entries] == [False, True, False]
    many = [{"start": i, "end": i + 0.5, "text": "words"} for i in range(12)]
    assert main.spoken_lines([*many, entries[1]]) == list(range(12))  # not the sign

    moved = [{**e, "start": e["start"] + 10, "end": e["end"] + 10} for e in entries]
    out = tmp_path / "b.ass"
    main.write_subtitle(str(out), moved)
    lines = out.read_text(encoding="utf-8").splitlines()
    want = ASS_FILE.splitlines()
    assert len(lines) == len(want)
    assert lines[0:8] == want[0:8]  # header, styles, format: untouched
    assert lines[12].startswith("Comment: 0,0:00:01.00")  # kept, not moved
    assert (
        lines[9]
        == "Dialogue: 0,0:00:11.00,0:00:13.50,Default,,0,0,0,,{\\i1}Hello, there{\\i0}\\Nsecond line"
    )
    assert "0:00:15.00,0:00:17.00,Sign" in lines[10]
    assert (
        lines[11].endswith(",,Text, with, commas")
        and "0:01:15.00,0:01:17.25" in lines[11]
    )

    # And as plain SRT: only the speech
    srt = tmp_path / "c.srt"
    main.write_subtitle(str(srt), moved)
    assert len(main.parse_subtitle(str(srt))) == 2


def test_srt_can_be_written_as_ass(tmp_path):
    out = tmp_path / "x.ass"
    main.write_subtitle(str(out), [{"start": 1.0, "end": 2.5, "text": "a\nb"}])
    back = main.parse_subtitle(str(out))
    assert [(e["start"], e["end"], e["text"]) for e in back] == [(1.0, 2.5, "a\nb")]


@pytest.mark.parametrize("shift", [-23.4, 7.3, 118.0])
def test_a_reference_subtitle_stands_in_for_the_audio(shift):
    ref = _film_lines(n=900, seed=4)
    wrong = [{**e, "start": e["start"] + shift, "end": e["end"] + shift} for e in ref]
    found = main.timing_alignment(
        "reference.srt",
        wrong,
        300.0,
        verbose=False,
        film=main.SubtitleFilm(ref),
    )
    diff, score, ratio, scale, _, parts, conflict, warp = found
    assert len(parts) == 1 and conflict is None
    assert parts[0][1] == pytest.approx(shift, abs=0.05)
    assert scale == 1.0 and score > 0.8 and ratio > 2


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_embedded_tracks_are_listed_picked_and_extracted(tmp_path):
    import subprocess

    en, fr = tmp_path / "en.srt", tmp_path / "fr.srt"
    main.write_subtitle(str(en), [{"start": 1.0, "end": 2.0, "text": "Hello"}])
    main.write_subtitle(str(fr), [{"start": 1.5, "end": 2.5, "text": "Bonjour"}])
    video = tmp_path / "v.mkv"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=5",
            "-i", str(en), "-i", str(fr), "-map", "0", "-map", "1", "-map", "2",
            "-c:a", "aac", "-c:s", "srt",
            "-metadata:s:s:0", "language=eng", "-metadata:s:s:1", "language=fre",
            str(video),
        ],
        check=True,
    )  # fmt: skip
    tracks = main.subtitle_tracks(str(video))
    assert [(t["n"], t["lang"]) for t in tracks] == [(1, "en"), (2, "fr")]
    assert main.pick_track(tracks, "fre")["n"] == 2
    assert main.pick_track(tracks, "1")["n"] == 1
    assert main.pick_track(tracks, None, "fr")["n"] == 2
    assert main.pick_track(tracks, None, "de")["n"] == 1  # none in German: the first
    assert main.pick_track(tracks, "de") is None
    path = main.extract_track(str(video), tracks[1], str(tmp_path))
    assert [e["text"] for e in main.parse_subtitle(path)] == ["Bonjour"]


def test_batch_language_filters(tmp_path, capsys):
    for name in [
        "Film.mkv",
        "Film.en.srt",
        "Film.fr.srt",
        "Film.ita.srt",
        "Film.ass",
        "Film.pt-BR.srt",
    ]:
        (tmp_path / name).write_text("")

    def listed(*opts):
        assert main.batch([str(tmp_path), "--dry-run", *opts]) == 0
        out = capsys.readouterr().out
        return sorted(
            line.split("  ←→")[0].removeprefix("=== ")
            for line in out.splitlines()
            if line.startswith("=== ")
        )

    assert listed() == [
        "Film.ass",
        "Film.en.srt",
        "Film.fr.srt",
        "Film.ita.srt",
        "Film.pt-BR.srt",
    ]
    assert listed("--lang", "fr,it") == [
        "Film.fr.srt",
        "Film.ita.srt",
    ]  # 'ita' is Italian
    assert listed("--lang", "pt") == ["Film.pt-BR.srt"]
    assert listed("--exclude-lang", "en,fr") == [
        "Film.ass",
        "Film.ita.srt",
        "Film.pt-BR.srt",
    ]
    with pytest.raises(SystemExit):
        listed("--lang", "klingonese")


def test_batch_every_keeps_looking(tmp_path, monkeypatch):
    passes = []
    monkeypatch.setattr(main, "_batch_pass", lambda *a: passes.append(a) or 0)

    class Stop(Exception):
        pass

    waits = []

    def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            raise Stop

    monkeypatch.setattr(main.time, "sleep", sleep)
    with pytest.raises(Stop):
        main.batch([str(tmp_path), "--every", "0.5"])
    assert len(passes) == 2 and waits == [1800, 1800]
    assert main.batch([str(tmp_path), "--every", "0"]) == 1
    passes.clear()
    assert main.batch([str(tmp_path), "--dry-run", "--every", "1"]) == 0
    assert len(passes) == 1  # a dry run looks once and stops


def test_batch_redoes_a_replaced_subtitle(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "Film.mkv").write_text("")
    srt = lib / "Film.en.srt"
    backup = lib / "Film.en.srt.unsynced"
    srt.write_text("first download")
    synced = []

    def run(cmd):  # stands in for the suba subprocess
        source, out = Path(cmd[2]), Path(cmd[cmd.index("-o") + 1])
        synced.append(source.read_text())
        out.write_text("synced " + source.read_text())
        return 0

    monkeypatch.setattr(main.subprocess, "call", run)
    main.batch([str(lib)])
    main.batch([str(lib)])
    assert synced == ["first download"]

    srt.write_text("better download")  # Bazarr upgrades it
    main.batch([str(lib), "--dry-run"])
    assert len(synced) == 1
    main.batch([str(lib), "--redo"])  # --redo must not bring the old one back
    assert srt.read_text() == "synced better download"
    assert backup.read_text() == "better download"

    srt.write_text(backup.read_text())  # the original put back by hand: leave it
    main.batch([str(lib)])
    assert len(synced) == 2

    # Synced before there was a record: left alone, then followed from there.
    (tmp_path / "cache" / "suba" / "batch.written").unlink()
    main.batch([str(lib)])
    srt.write_text("third download")
    main.batch([str(lib)])
    assert synced[2:] == ["third download"]


def test_batch_does_not_retry_a_file_it_could_not_fix(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    lib = tmp_path / "lib"
    lib.mkdir()
    video = lib / "Film.mkv"
    video.write_text("")
    srt = lib / "Film.en.srt"
    srt.write_text("wrong subtitles")
    tries = []
    works = [False]

    def run(cmd):  # stands in for the suba subprocess
        tries.append(cmd)
        if not works[0]:
            return 1
        Path(cmd[cmd.index("-o") + 1]).write_text("synced")
        return 0

    monkeypatch.setattr(main.subprocess, "call", run)
    main.batch([str(lib)])
    main.batch([str(lib)])
    assert len(tries) == 1  # not again while nothing has changed
    assert "not tried again" in capsys.readouterr().out
    assert srt.read_text() == "wrong subtitles"

    main.batch([str(lib), "--retry"])
    assert len(tries) == 2

    srt.write_text("a better download")  # a new subtitle gets its turn
    main.batch([str(lib)])
    assert len(tries) == 3

    main.batch([str(lib), "-m", "small"])  # so do new settings
    assert len(tries) == 4

    monkeypatch.setattr(main, "_suba_version", lambda: "next")  # and a new suba
    works[0] = True
    main.batch([str(lib)])
    assert len(tries) == 5 and srt.read_text() == "synced"
    assert not main._load_failed()  # fixed: no longer on the list


def test_hearing_a_film_in_parts_changes_nothing(tmp_path, monkeypatch):
    import numpy as np

    rng = np.random.default_rng(1)
    rate, secs = main.VOICE_RATE, 230
    n = rate * secs
    loud = (
        np.sin(np.arange(n) * 0.3)
        * 6000
        * (rng.random(n // 4000 + 1).repeat(4000)[:n] > 0.5)
    ).astype(np.int16)
    noise = rng.integers(-300, 300, n).astype(np.int16)
    wav = tmp_path / "film.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((loud + noise).tobytes())
    whole = main.FilmAudio.hear(str(wav))
    monkeypatch.setattr(main, "_POOL_SIZE", 3)
    pool = main._SPAWN.Pool(2)
    try:
        parts = main.FilmAudio.hear(str(wav), pool)
    finally:
        pool.terminate()
    assert np.array_equal(whole.envelope, parts.envelope)
    assert np.array_equal(whole.voice, parts.voice)


def test_an_ass_backup_is_read_as_ass(tmp_path):
    backup = tmp_path / "a.ass.unsynced"
    backup.write_text(ASS_FILE, encoding="utf-8")
    assert len(main.parse_subtitle(str(backup))) == 3


def test_ass_styles_survive_every_way_of_moving_lines(tmp_path):
    src = tmp_path / "a.ass"
    src.write_text(ASS_FILE, encoding="utf-8")
    entries = main.parse_subtitle(str(src))
    for name, moved in [
        ("shift", main.apply_parts(entries, [(0, -10.0)])),
        ("cut", main.apply_parts(entries, [(0, -10.0), (2, -12.0)])),
        ("warp", main.apply_warp(entries, ([0.0, 100.0], [-10.0, -12.0]), 1.0)),
    ]:
        out = tmp_path / f"{name}.ass"
        main.write_subtitle(str(out), moved)
        text = out.read_text(encoding="utf-8")
        assert "Style: Default,Arial,20" in text, name
        assert ",Sign,,0,0,0,," in text, name
        assert "Title: test" in text, name


def test_srt_and_vtt_formatting_survives(tmp_path):
    line = '<font color="#ffff00"><i>Hello</i></font> <b>you</b>'
    srt = tmp_path / "a.srt"
    srt.write_text(
        f"1\n00:00:01,000 --> 00:00:02,000\n{line}\n\n"
        "2\n00:01:01,000 --> 00:01:02,000\nplain\n\n"
    )
    entries = main.parse_subtitle(str(srt))
    assert entries[0]["text"] == "Hello you"  # matching still sees plain text
    for name, moved in [
        ("shift", main.apply_parts(entries, [(0, -10.0)])),
        ("cut", main.apply_parts(entries, [(0, -10.0), (1, -12.0)])),
        ("warp", main.apply_warp(entries, ([0.0, 100.0], [-10.0, -12.0]), 1.0)),
    ]:
        out = tmp_path / f"{name}.srt"
        main.write_subtitle(str(out), moved)
        assert line in out.read_text(), name

    # Tags the other format doesn't know are left out, the shared ones stay.
    out = tmp_path / "b.vtt"
    main.write_subtitle(str(out), entries)
    assert "\n<i>Hello</i> <b>you</b>\n" in out.read_text()
    vtt = tmp_path / "c.vtt"
    vtt.write_text(
        "WEBVTT\n\n00:01.000 --> 00:02.000\n<v Ann><i>Hi</i></v> <c.red>all</c>\n"
    )
    entries = main.parse_subtitle(str(vtt))
    main.write_subtitle(str(out), entries)
    assert "<v Ann><i>Hi</i></v> <c.red>all</c>" in out.read_text()
    main.write_subtitle(str(srt), entries)
    assert "\n<i>Hi</i> all\n" in srt.read_text()


def test_openblas_keeps_to_one_thread_unless_told_otherwise():
    code = "import main, os; print(os.environ['OPENBLAS_NUM_THREADS'])"
    for given, want in [(None, "1"), ("4", "4")]:
        env = {k: v for k, v in os.environ.items() if k != "OPENBLAS_NUM_THREADS"}
        if given:
            env["OPENBLAS_NUM_THREADS"] = given
        got = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            env=env,
            cwd=Path(main.__file__).parent,
        )
        assert got.stdout.strip() == want, got.stderr


@pytest.mark.parametrize("scale", [24 / 23.976, 23.976 / 24])
def test_timing_recognises_near_equal_frame_rates(scale):
    ref = _film_lines(n=1200, seed=4)
    wrong = [
        {**e, "start": e["start"] / scale + 5, "end": e["end"] / scale + 5} for e in ref
    ]
    found = main.timing_alignment(
        "reference.srt", wrong, 300.0, verbose=False, film=main.SubtitleFilm(ref)
    )
    assert found is not None
    _, _, _, actual, _, parts, conflict, _ = found
    assert len(parts) == 1 and conflict is None
    assert actual == pytest.approx(scale, abs=1e-6)
    fixed = main.apply_parts(wrong, parts, actual)
    assert len(fixed) == len(ref)
    assert max(abs(a["start"] - b["start"]) for a, b in zip(fixed, ref)) < 0.1


def test_timing_finds_a_small_cut_even_when_whole_track_fits():
    ref = [{**e, "text": str(i)} for i, e in enumerate(_film_lines(n=1200, seed=4))]
    first, second = int(len(ref) * 0.45), int(len(ref) * 0.6)
    wrong = [
        {**e, "start": e["start"] + shift, "end": e["end"] + shift}
        for i, e in enumerate(ref)
        for shift in [(5.0, -4.0, 5.0)[(i >= first) + (i >= second)]]
    ]
    found = main.timing_alignment(
        "reference.srt", wrong, 300.0, verbose=False, film=main.SubtitleFilm(ref)
    )
    assert found is not None
    _, _, _, scale, _, parts, conflict, _ = found
    assert conflict is None
    assert scale == pytest.approx(1.0)
    assert [d for _, d in parts] == pytest.approx([5.0, -4.0, 5.0], abs=0.1)
    fixed = main.apply_parts(wrong, parts, scale)
    right = sum(abs(e["start"] - ref[int(e["text"])]["start"]) <= 0.5 for e in fixed)
    assert right >= len(ref) * 0.95


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
@pytest.mark.parametrize("decoder", ["ffmpeg", "pyav"])
def test_decoding_preserves_late_start_of_first_audio_piece(tmp_path, decoder):
    if decoder == "pyav" and not main.HAVE_AV:
        pytest.skip("needs PyAV")
    rate = 8000
    video = tmp_path / "late.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=32x32:r=5:d=45",
            "-itsoffset",
            "14.1",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate={rate}:duration=30",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "mpeg4",
            "-c:a",
            "flac",
            str(video),
        ],
        check=True,
    )

    def decode(start, duration):
        if decoder == "ffmpeg":
            result = subprocess.run(
                main.ffmpeg_pcm(str(video), rate, start, duration),
                check=True,
                capture_output=True,
            )
            return np.frombuffer(result.stdout, dtype=np.int16)
        wav = tmp_path / "late.wav"
        main._pyav_piece(str(video), rate, start, duration, str(wav))
        return main._read_pcm(str(wav))

    # The requested window includes its leading silence, even on a seek.
    for start, duration in [(0, 25), (5, 5), (5, 25), (20, 10)]:
        pcm = decode(start, duration)
        assert len(pcm) == rate * duration
        onset = max(0, 14.1 - start)
        assert not np.any(pcm[: max(0, round((onset - 0.01) * rate))])
        if onset < duration:
            assert np.any(pcm[round(onset * rate) : round((onset + 0.1) * rate)])


@pytest.mark.parametrize("drift", [-2.1, 2.1])
def test_continuous_drift_can_beat_a_cut_at_another_scale(drift):
    ref = _film_lines(n=720, seed=4)
    factor = 1 + drift / ref[-1]["end"]
    wrong = [
        {**e, "start": e["start"] * factor + 5, "end": e["end"] * factor + 5}
        for e in ref
    ]
    found = main.timing_alignment(
        "reference.srt", wrong, 300.0, verbose=False, film=main.SubtitleFilm(ref)
    )
    _, _, _, scale, _, parts, conflict, warp = found
    assert len(parts) == 1 and conflict is None and warp is None
    fixed = main.apply_parts(wrong, parts, scale)
    assert max(abs(a["start"] - b["start"]) for a, b in zip(fixed, ref)) < 0.1


@pytest.mark.parametrize(
    "n, seed, amplitude", [(1200, 9217, 0.9), (1200, 9217, 1.8), (840, 4, 0.8)]
)
def test_timing_keeps_a_smooth_wander_instead_of_inventing_cuts(n, seed, amplitude):
    import math

    ref = [{**e, "text": str(i)} for i, e in enumerate(_film_lines(n=n, seed=seed))]
    span = ref[-1]["end"]

    def shifted(t):
        return t + 5.0 + amplitude * math.sin(2 * math.pi * t / span)

    wrong = [{**e, "start": shifted(e["start"]), "end": shifted(e["end"])} for e in ref]
    found = main.timing_alignment(
        "reference.srt", wrong, 300.0, verbose=False, film=main.SubtitleFilm(ref)
    )
    assert found is not None
    _, _, _, scale, _, parts, conflict, warp = found
    assert len(parts) == 1 and conflict is None and warp is not None
    fixed = main.apply_warp(wrong, warp, scale)
    assert len(fixed) == len(ref)
    assert max(abs(a["start"] - b["start"]) for a, b in zip(fixed, ref)) <= 0.5

    # The reference-subtitle CLI disables refinement. A smooth movement
    # still isn't evidence for a cut, and it must not be applied as a warp.
    found = main.timing_alignment(
        "reference.srt",
        wrong,
        300.0,
        refine=False,
        verbose=False,
        film=main.SubtitleFilm(ref),
    )
    assert len(found[5]) == 1 and found[6] is None and found[7] is None


def test_a_weaker_detector_cannot_split_a_perfect_match(monkeypatch):
    ref = _film_lines(n=400, seed=4)
    film = main.SubtitleFilm(ref)
    misleading = [
        {**e, "start": e["start"] + delay, "end": e["end"] + delay}
        for i, e in enumerate(ref)
        for delay in [0 if i < 200 else 5]
    ]
    other = main.SubtitleFilm(misleading)
    masks = [("loudness", film.mask), ("modulation", other.mask)]
    monkeypatch.setattr(film, "masks", lambda lo, hi: (0.0, masks))
    found = main.timing_alignment("reference.srt", ref, 300.0, verbose=False, film=film)
    assert found[5] == [(0, 0.0)]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
@pytest.mark.parametrize("decoder", ["ffmpeg", "pyav"])
def test_decode_gap_and_overlap_on_the_video_clock(tmp_path, decoder):
    if decoder == "pyav" and not main.HAVE_AV:
        pytest.skip("needs PyAV")
    rate = 8000
    src = np.random.default_rng(763).integers(1, 27000, 12 * rate, dtype=np.int16)
    video = str(tmp_path / "jumps.mkv")
    # Start a second late, skip two seconds at 5 s, then repeat a quarter
    # second at 11 s. Half-second packets keep their PTS increasing.
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=32x32:r=2:d=20",
            "-itsoffset",
            "1",
            "-f",
            "s16le",
            "-ar",
            str(rate),
            "-ac",
            "1",
            "-i",
            "pipe:0",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "ffv1",
            "-c:a",
            "pcm_s16le",
            "-af",
            r"asetnsamples=n=4000:p=0,asetpts=PTS+if(gte(T\,5)\,2/TB\,0)-if(gte(T\,9)\,0.25/TB\,0)",
            "-output_ts_offset",
            "3.25",
            video,
        ],
        input=src.tobytes(),
        check=True,
    )
    silence = np.zeros(rate, np.int16)
    expected = np.concatenate(
        (
            silence,
            src[: 4 * rate],
            silence,
            silence,
            src[4 * rate : 8 * rate],
            src[8 * rate + rate // 4 :],
        )
    )
    for start, length in [(0, None), (0, 6), (5.5, 4), (7.5, 6), (12, 2)]:
        end = None if length is None else round((start + length) * rate)
        want = expected[round(start * rate) : end]
        if decoder == "pyav":
            wav = str(tmp_path / "jumps.wav")
            main._pyav_piece(video, rate, start, length, wav)
            got = main._read_pcm(wav)
        else:
            cmd = main.ffmpeg_pcm(video, rate, start, length)
            got = np.frombuffer(subprocess.check_output(cmd), np.int16)
        assert np.array_equal(got, want), (start, length)


@pytest.mark.parametrize("scale", [1.0, 25 / 23.976])
def test_consistent_windows_skip_slice_search(monkeypatch, scale):
    def unexpected(*args):
        pytest.fail("every window agreed with the single shift")

    monkeypatch.setattr(main, "find_cuts_by_slices", unexpected)
    ref = _film_lines(n=400, seed=4)
    wrong = [
        {**e, "start": e["start"] / scale + 5, "end": e["end"] / scale + 5} for e in ref
    ]
    found = main.timing_alignment(
        "reference.srt", wrong, 300.0, verbose=False, film=main.SubtitleFilm(ref)
    )
    assert found[3] == pytest.approx(scale)
    assert len(found[5]) == 1 and found[6] is None


def test_lag_scores_match_a_direct_correlation():
    rng = np.random.default_rng(3)
    for n, total in [(9000, 21000), (12001, 24577), (5000, 32768)]:  # all by FFT
        assert main._fft_size(total) >= total
        audio = (rng.random(n) > 0.6).astype(float)
        subs = (rng.random(total) > 0.6).astype(float)
        got = main._lag_scores(audio, subs)
        assert len(got) == total - n + 1
        for lag in (0, 1, len(got) // 2, len(got) - 1):
            want = np.corrcoef(audio, subs[lag : lag + n])[0, 1]
            assert got[lag] == pytest.approx(want, abs=1e-9)


def test_a_decode_that_was_stopped_does_not_start_over(monkeypatch):
    """Killing the workers must not look like PyAV failing to read the film."""

    class Killed:
        exitcode = -15

        def is_alive(self):
            return False

        def join(self, timeout=None):
            pass

    def decode_again(*args, **kwargs):
        raise AssertionError("decoded the film again after being stopped")

    monkeypatch.setattr(main, "AudioStream", decode_again)
    d = object.__new__(main.Decode)
    d._streams, d._paths, d._procs, d._stopped = [], [], [Killed()], False
    d.stop()
    assert d.wait() is False
