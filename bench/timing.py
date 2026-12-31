#!/usr/bin/env python3
"""Timing problems the other benchmarks don't cover (issue #7).

- 24 fps subtitles on a 23.976 fps film and back: only 0.1%, but 6-7 s by the
  end of a feature.
- Two cuts, with small jumps in the offset as well as large ones.
- Sound that starts well after the picture.

Next to them are cases a fix must not make worse: a shift, PAL speed, timing that
drifts or wanders without a cut, and another film's subtitles.

    bench/fetch.sh && bench/fetch_features.sh
    python bench/timing.py                       # writes bench/timing.md
    python bench/timing.py --suba other/main.py --out /tmp/other   # another version

Right means at least 95% of the lines are within half a second.
"""

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run as B  # noqa: E402

suba = B.suba
MEDIA = B.MEDIA
WORK = MEDIA / "work-timing"
RIGHT = 0.95
LATE = 14.1  # s of picture before the first sound

TOS = MEDIA / "tos.mov"
CHARADE = MEDIA / "charade" / "charade.webm"
SITA = MEDIA / "sita" / "sita.mp4"
# Charade's Spanish track is left out: its own timing is uneven (see README).
TRACKS = [
    ("Tears of Steel, en", TOS, MEDIA / "subs" / "TOS-en.srt", "en"),
    ("Tears of Steel, de", TOS, MEDIA / "subs" / "TOS-de.srt", "de"),
    ("Charade, en", CHARADE, MEDIA / "charade" / "charade.en.srt", "en"),
    ("Charade, fr", CHARADE, MEDIA / "charade" / "charade.fr.srt", "fr"),
    ("Sita, pt", SITA, MEDIA / "sita" / "sita.pt.srt", "pt"),
]
WRONG_FILM = [
    ("Night of the Living Dead's on Charade", CHARADE, "subs/notld.en.srt", "en"),
    ("Night of the Living Dead's on Sita", SITA, "subs/notld.en.srt", "en"),
    ("Charade's on Sita", SITA, "charade/charade.en.srt", "en"),
    ("Sita's on Charade", CHARADE, "sita/sita.pt.srt", "pt"),
]
# The offset before, between and after two cuts, in seconds.
SMALL = [(5, 12, 20), (5, -4, 5), (3, 12, 24), (20, 14, 6)]
LARGE = [(5, 30, 60), (60, 35, 5), (5, 45, 10)]
PLACES = [(0.35, 0.65), (0.45, 0.60)]  # where the cuts are, as a share of the lines


def moved(ref, move):
    return [{**e, "start": move(e["start"]), "end": move(e["end"])} for e in ref]


def two_cuts(ref, offsets, places):
    """(the lines a viewer needs, the broken track).

    Where the offset drops, the subtitles' release lacks a scene the video
    has, so its lines are missing from the file and aren't scored."""
    at = [ref[int(len(ref) * p)]["start"] for p in places]
    kept, broken = [], []
    for e in ref:
        n = sum(e["start"] >= t for t in at)
        if n and e["start"] < at[n - 1] + offsets[n - 1] - offsets[n]:
            continue
        kept.append(e)
        broken += moved([e], lambda t, d=offsets[n]: t + d)
    return kept, broken


def late_film(video):
    """The film's sound, starting LATE seconds after a (black) picture."""
    out = WORK / f"{video.stem}_late.mkv"
    if not out.exists():
        length = suba.media_duration(str(video)) + LATE
        tmp = out.with_suffix(".tmp.mkv")
        cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi"]
        cmd += ["-i", f"color=black:size=64x36:rate=5:duration={length:.0f}"]
        cmd += ["-itsoffset", str(LATE), "-i", str(video), "-map", "0:v", "-map"]
        cmd += ["1:a:0", "-c:v", "mpeg4", "-c:a", "copy", str(tmp)]
        subprocess.run(cmd, check=True)
        tmp.replace(out)
    return out


def cases():
    """(group, label, video, wanted lines or None, broken track, language, options)"""
    for name, video, path, tag in TRACKS:
        ref = suba.parse_subtitle(str(path))
        length = ref[-1]["end"]

        def case(group, label, move, video=video, want=ref, options=(), ref=ref):
            text = f"{name}: {label}"
            return group, text, video, want, moved(ref, move), tag, options

        yield case("Shift", "+7.3 s", lambda t: t + 7.3)
        yield case("PAL speed", "PAL, +1 s", lambda t: t * B.PAL + 1)
        yield case(
            "Drifts or wanders, no cut",
            "+5 s, drifts 0.9 s by the end",
            lambda t: t + 5 + 0.9 * t / length,
        )
        yield case(
            "Drifts or wanders, no cut",
            "+5 s, wanders 0.8 s either way",
            lambda t: t + 5 + 0.8 * math.sin(2 * math.pi * t / length),
        )
        yield case(
            "24 against 23.976 fps",
            "24 fps subtitles, 23.976 fps film",
            lambda t: t * 23.976 / 24 + 5,
        )
        yield case(
            "24 against 23.976 fps",
            "23.976 fps subtitles, 24 fps film",
            lambda t: t * 24 / 23.976 + 5,
        )
        for group, sets in (
            ("Two cuts, jumps under 15 s", SMALL),
            ("Two cuts, jumps of 25 s or more", LARGE),
        ):
            for offsets in sets:
                for places in PLACES if len(ref) > 200 else PLACES[:1]:
                    want, broken = two_cuts(ref, offsets, places)
                    label = "{}: {:+d} s, then {:+d} s at {:.0%}, {:+d} s at {:.0%}"
                    label = label.format(
                        name, offsets[0], offsets[1], places[0], offsets[2], places[1]
                    )
                    yield group, label, video, want, broken, tag, ()
        if tag == "en":
            for jobs in ("1", "2", "4"):
                yield case(
                    "Sound starts late",
                    f"sound starts {LATE} s in, in sync, --jobs {jobs}",
                    lambda t: t + LATE,
                    video=late_film(video),
                    want=moved(ref, lambda t: t + LATE),
                    options=("--jobs", jobs, "--no-cache"),
                )
    for label, video, path, tag in WRONG_FILM:
        track = suba.parse_subtitle(str(MEDIA / path))
        yield "Another film's subtitles", label, video, None, track, tag, ()


def attempt(program, work, env, number, case):
    group, label, video, want, broken, tag, options = case
    src, dst = work / f"{number:03d}.{tag}.srt", work / f"{number:03d}.out.srt"
    suba.write_subtitle(str(src), broken)
    dst.unlink(missing_ok=True)
    cmd = [sys.executable, str(program), str(src), str(video), "-o", str(dst), *options]
    done = subprocess.run(cmd, capture_output=True, text=True, env=env)
    log = done.stdout + done.stderr
    (work / f"{number:03d}.log").write_text(f"{label}\n\n{log}")
    row = {"group": group, "case": label, "cuts": done.stdout.count("cut found at")}
    if "Traceback" in log:  # a broken setup must not pass for a refusal
        raise RuntimeError(f"{label}: suba crashed\n{log[-1500:]}")
    if not dst.exists():
        row["result"] = "refused"
    elif want is None:
        row["result"] = "wrong"
    else:
        row["score"] = B.score(want, dst)
        row["result"] = "right" if row["score"]["within"] >= RIGHT else "wrong"
    return row


def write_markdown(rows, path):
    out = [
        "# Timing cases",
        "",
        "Written by `bench/timing.py`. Right means at least "
        f"{RIGHT:.0%} of the lines are within {B.TOLERANCE} s. For another film's "
        "subtitles, refusing is the right answer.",
        "",
        "| Kind | Cases | Right | Wrong, but saved | Refused |",
        "|---|---:|---:|---:|---:|",
    ]
    for group in dict.fromkeys(r["group"] for r in rows):
        got = [r["result"] for r in rows if r["group"] == group]
        right = "—" if group.startswith("Another") else got.count("right")
        bad = got.count("wrong")
        no = got.count("refused")
        out.append(f"| {group} | {len(got)} | {right} | {bad} | {no} |")
    out += [
        "",
        "| Case | Result | Lines right | Worst line | Cuts found |",
        "|---|---|---:|---:|---:|",
    ]
    for r in rows:
        s = r.get("score")
        lines = f"{s['within']:.0%}" if s else "—"
        worst = f"{s['worst']:.1f} s" if s and math.isfinite(s["worst"]) else "—"
        cuts = r["cuts"] if s else "—"
        out.append(f"| {r['case']} | {r['result']} | {lines} | {worst} | {cuts} |")
    path.write_text("\n".join(out) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--suba", type=Path, default=B.ROOT / "main.py")
    ap.add_argument("--out", type=Path, default=HERE / "timing")
    ap.add_argument("--only", default="", help="only cases with this in their name")
    ap.add_argument("--workers", type=int, default=3)
    args = ap.parse_args()

    # A cache per version: what one heard must not reach the other.
    version = hashlib.sha256(args.suba.read_bytes()).hexdigest()[:12]
    work = WORK / version
    work.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "XDG_CACHE_HOME": str(work / "cache")}
    todo = [c for c in cases() if args.only.lower() in f"{c[0]} {c[1]}".lower()]
    rows = []
    with ThreadPoolExecutor(args.workers) as pool:
        jobs = [
            pool.submit(attempt, args.suba.resolve(), work, env, n, c)
            for n, c in enumerate(todo)
        ]
        for job in jobs:
            rows.append(job.result())
            print(json.dumps(rows[-1]), flush=True)
    Path(f"{args.out}.json").write_text(json.dumps(rows, indent=2) + "\n")
    write_markdown(rows, Path(f"{args.out}.md"))


if __name__ == "__main__":
    main()
