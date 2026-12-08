#!/usr/bin/env python3
"""Subtitles lined up with another subtitle track, not with the audio.

A reference is a subtitle file that is already right (an English track, say)
for the film.  suba, ffsubsync and alass can all line a broken file up with
one; none of them has to decode the film, so it takes seconds.  Here the broken
files are Charade's official French, Portuguese and Spanish tracks, broken in
known ways, lined up with the official English one, so the right answer is
exact.

    python bench/reference.py            # writes bench/reference.json and .md
"""

import json
import os
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import features as F  # noqa: E402
import others as O  # noqa: E402
import run as B  # noqa: E402

suba = B.suba
ALASS = os.environ.get("ALASS", "alass")
WORK = B.MEDIA / "work-reference"
# The reference is another language's track, and its lines sit up to about half
# a second from the official ones (Charade's Spanish track is 0.4 s away from
# the English one however well it is lined up), so "right" is within a second.
B.TOLERANCE = 1.0
FIXED = 0.95  # of the lines within that of the official timing
LANGS = ("fr", "pt", "es")


def joined(ref, at=3300.0):
    """Two discs' subtitles pasted into one file: the times start over at `at`."""
    return [
        {
            **e,
            "start": e["start"] + 7.3 - (at if e["start"] >= at else 0.0),
            "end": e["end"] + 7.3 - (at if e["start"] >= at else 0.0),
        }
        for e in ref
    ]


def kinds():
    return [
        ("One offset: +37.3 s", lambda ref: O.shifted(ref, 37.3, 1.0)),
        ("One offset: 12.5 s early", lambda ref: O.shifted(ref, -12.5, 1.0)),
        ("PAL speed (25 / 23.976 fps) and +5 s", lambda r: O.shifted(r, 5.0, 25 / 23.976)),
        ("A scene cut: +7.3 s, then +90 s from 30:00", lambda ref: O.cuts(ref, 7.3, [(1800.0, 90.0)])),
        ("Recut: +7.3 s, then +37.3 s from 60:00", lambda ref: O.recut(ref, 7.3, 3600.0, 30.0)),
        ("Four TV ad breaks, +7.3 s", lambda ref: O.cuts(ref, 7.3, O.BROADCAST_BREAKS)),
        ("Two discs' subtitles in one file", joined),
    ]  # fmt: skip


def commands(src, ref, prefix):
    return {
        "suba": [sys.executable, str(B.ROOT / "main.py"), str(src), str(ref),
                 "-o", f"{prefix}.suba.srt"],
        "ffsubsync": ["ffs", str(ref), "-i", str(src), "-o", f"{prefix}.ffsubsync.srt"],
        "alass": [ALASS, str(ref), str(src), f"{prefix}.alass.srt"],
    }  # fmt: skip


def rescore():
    """Score the files already written, without running anything again."""
    rows = json.loads((HERE / "reference.json").read_text())
    for k, (label, _) in enumerate(kinds()):
        for r in (r for r in rows if r["case"] == label):
            truth = suba.parse_subtitle(
                str(F.MEDIA / "charade" / f"charade.{r['lang']}.srt")
            )
            for name in ("suba", "ffsubsync", "alass"):
                dst = WORK / f"case{k}_{r['lang']}.{name}.srt"
                r[name]["score"] = B.score(truth, dst)
    (HERE / "reference.json").write_text(json.dumps(rows, indent=1))
    write_markdown(rows)


def main():
    if "--rescore" in sys.argv:
        return rescore()
    WORK.mkdir(parents=True, exist_ok=True)
    rows = []
    for k, (label, make) in enumerate(kinds()):
        for lang in LANGS:
            truth = suba.parse_subtitle(
                str(F.MEDIA / "charade" / f"charade.{lang}.srt")
            )
            stem = f"case{k}_{lang}"
            src = WORK / f"{stem}.srt"
            suba.write_subtitle(str(src), make(truth))
            row = {"case": label, "lang": lang}
            for name, cmd in commands(
                src, F.MEDIA / "charade" / "charade.en.srt", WORK / stem
            ).items():
                dst = Path(cmd[-1])
                dst.unlink(missing_ok=True)
                code, secs, _ = B.run(cmd)
                row[name] = {"score": B.score(truth, dst), "secs": secs, "code": code}
            rows.append(row)
            print(
                json.dumps(
                    {
                        k: (
                            v
                            if k in ("case", "lang")
                            else (v["score"] or {}).get("within")
                        )
                        for k, v in row.items()
                    }
                ),
                flush=True,
            )
    (HERE / "reference.json").write_text(json.dumps(rows, indent=1))
    write_markdown(rows)


def fixed(row, tool):
    s = row[tool]["score"]
    return s is not None and s["within"] >= FIXED


def write_markdown(rows, path=HERE / "reference.md"):
    tools = ("suba", "ffsubsync", "alass")
    out = [
        "# Lining up with another subtitle track",
        "",
        f"Charade's official French, Portuguese and Spanish tracks, broken in known ways and lined "
        f"up with the official English one. Fixed means at least {FIXED:.0%} of lines within "
        "1 s of the official timing (the English track is itself up to half a second from the others).",
        "",
        "| Broken in this way (3 files each) | suba | ffsubsync | alass |",
        "|---|:---:|:---:|:---:|",
    ]
    cases = list(dict.fromkeys(r["case"] for r in rows))
    for case in cases:
        group = [r for r in rows if r["case"] == case]
        counts = [sum(fixed(r, t) for r in group) for t in tools]
        best = max(counts)
        cells = [f"**{c}**" if c == best else str(c) for c in counts]
        out.append(f"| {case} | " + " | ".join(cells) + " |")
    out.append("")
    out.append(
        "Median run time: "
        + ", ".join(
            f"{t} {statistics.median(r[t]['secs'] for r in rows):.1f} s" for t in tools
        )
        + "."
    )
    path.write_text("\n".join(out) + "\n")


if __name__ == "__main__":
    main()
