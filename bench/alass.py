#!/usr/bin/env python3
"""Add alass (https://github.com/kaegi/alass, v2.0.0, default settings) to both
benchmarks, plus "recut" cases where the shift jumps partway through.

Reuses the suba and ffsubsync results already in results.json and
features.json; only the new recut cases run all three tools.

    bench/fetch.sh && bench/fetch_features.sh
    ALASS=path/to/alass python bench/alass.py     # writes bench/alass.md
"""

import json
import os
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import features as F  # noqa: E402
import run as B  # noqa: E402

suba = B.suba
ALASS = os.environ.get("ALASS", "alass")
WORK = B.MEDIA / "work-alass"


def alass(src, video):
    dst = WORK / f"{src.stem}.alass.srt"
    dst.unlink(missing_ok=True)
    code, secs, log = B.run([ALASS, str(video), str(src), str(dst)])
    (WORK / f"{dst.name}.log").write_text(log)
    return dst, code, secs


def recut(ref, shift, cut_at, extra):
    """A release with `extra` seconds more material before `cut_at`: every
    line after the cut is `extra` seconds later than the ones before it."""
    return [
        {
            **e,
            "start": e["start"] + shift + (extra if e["start"] >= cut_at else 0),
            "end": e["end"] + shift + (extra if e["start"] >= cut_at else 0),
        }
        for e in ref
    ]


def shifted(ref, shift, scale):
    return [
        {**e, "start": e["start"] * scale + shift, "end": e["end"] * scale + shift}
        for e in ref
    ]


def score_row(row, name, ref, dst, code, secs):
    row[name] = {"score": B.score(ref, dst), "secs": secs, "code": code}


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    out = {"short": [], "features": []}

    # --- Tears of Steel: the same broken tracks run.py makes --------------
    old = {r["case"]: r for r in json.loads((HERE / "results.json").read_text())}
    for case, lang, shift, scale, *video in B.CASES:
        video = B.MEDIA / video[0] if video else B.VIDEO
        ref, bad = B.broken_track(lang, shift, scale)
        tag = B.LANG_TAG.get(lang, lang)
        src = WORK / f"tos_{case.replace(' ', '_').replace(',', '')}.{tag}.srt"
        suba.write_subtitle(str(src), bad)
        row = dict(old[case])
        score_row(row, "alass", ref, *alass(src, video))
        out["short"].append(row)
        print(json.dumps(row), flush=True)

    sintel = suba.parse_subtitle(str(B.MEDIA / "subs" / "sintel_en.srt"))
    for label, stem, entries in [
        ("Sintel's subtitles (another film), en", "sintel.en", sintel),
        ("Sintel's subtitles (another film), as de", "sintel.de", sintel),
        ("made-up dialogue track, en", "madeup.en", B.wrong_film()),
    ]:
        src = WORK / f"tos_{stem}.srt"
        suba.write_subtitle(str(src), entries)
        row = dict(old[label])
        dst, code, secs = alass(src, B.VIDEO)
        row["alass"] = {"wrote_file": dst.exists(), "secs": secs, "code": code}
        out["short"].append(row)
        print(json.dumps(row), flush=True)

    label = "first 43% of the track (CD1), en +7.3 s"
    ref = suba.parse_subtitle(str(B.MEDIA / "subs" / "TOS-en.srt"))
    ref = ref[: int(len(ref) * 0.43)]
    src = WORK / "tos_half.en.srt"
    suba.write_subtitle(str(src), shifted(ref, 7.3, 1.0))
    row = dict(old[label])
    score_row(row, "alass", ref, *alass(src, B.VIDEO))
    out["short"].append(row)
    print(json.dumps(row), flush=True)

    # Recut: the subtitles' release has extra material halfway through.
    for lang, extra in (("en", 20.0), ("de", 20.0), ("en", 60.0)):
        ref = suba.parse_subtitle(str(B.MEDIA / "subs" / f"TOS-{lang}.srt"))
        cut = ref[len(ref) // 2]["start"]
        label = f"{lang} recut: +7.3 s, then +{7.3 + extra:g} s after {cut / 60:.0f}:00"
        src = WORK / f"tos_recut_{lang}_{extra:g}.{lang}.srt"
        suba.write_subtitle(str(src), recut(ref, 7.3, cut, extra))
        row = {"case": label, "kind": "recut", "before": B.score(ref, src)}
        for name, (dst, code, secs) in F.attempt(src, WORK / src.stem, B.VIDEO).items():
            score_row(row, name, ref, dst, code, secs)
        score_row(row, "alass", ref, *alass(src, B.VIDEO))
        out["short"].append(row)
        print(json.dumps(row), flush=True)

    # --- Feature films ------------------------------------------------------
    F.WORK = WORK
    old = {r["case"]: r for r in json.loads((HERE / "features.json").read_text())}
    for label, video, path, tag, shift, scale in F.CASES:
        ref = suba.parse_subtitle(str(path))
        src = WORK / f"ft_{label.replace(' ', '_').replace(',', '')}.{tag}.srt"
        suba.write_subtitle(str(src), shifted(ref, shift, scale))
        row = dict(old[label])
        score_row(row, "alass", ref, *alass(src, video))
        out["features"].append(row)
        print(json.dumps(row), flush=True)

    for label, video, path, tag in F.MISMATCH:
        src = WORK / f"ft_mismatch.{tag}.srt"
        src.write_bytes(path.read_bytes())
        row = dict(old[label])
        dst, code, secs = alass(src, video)
        row["alass"] = {"wrote_file": dst.exists(), "secs": secs, "code": code}
        out["features"].append(row)
        print(json.dumps(row), flush=True)

    for lang in ("en", "fr"):
        path = F.MEDIA / "charade" / f"charade.{lang}.srt"
        ref = suba.parse_subtitle(str(path))
        cut = ref[len(ref) // 2]["start"]
        label = f"Charade, {lang} recut: +7.3 s, then +37.3 s after {cut / 60:.0f}:00"
        src = WORK / f"ft_recut_{lang}.{lang}.srt"
        suba.write_subtitle(str(src), recut(ref, 7.3, cut, 30.0))
        row = {"case": label, "kind": "recut", "before": B.score(ref, src)}
        for name, (dst, code, secs) in F.attempt(
            src, WORK / src.stem, F.CHARADE
        ).items():
            score_row(row, name, ref, dst, code, secs)
        score_row(row, "alass", ref, *alass(src, F.CHARADE))
        out["features"].append(row)
        print(json.dumps(row), flush=True)

    (HERE / "alass.json").write_text(json.dumps(out, indent=2))
    write_markdown(out)


def write_markdown(out, path=HERE / "alass.md"):
    names = ("suba", "ffsubsync", "alass")
    verdict = {True: "**wrote a wrong file**", False: "refused"}
    lines = []
    for title, rows in (
        ("Tears of Steel (12 min)", out["short"]),
        ("Feature films", out["features"]),
    ):
        lines += [
            f"### {title}",
            "",
            "| Case | Before | suba | ffsubsync | alass |",
            "|------|--------|------|-----------|-------|",
        ]
        for r in rows:
            if r.get("kind") == "mismatch":
                cells = " | ".join(
                    "couldn't read the file"  # alass stops on a malformed line
                    if n == "alass" and r[n]["code"] != 0
                    else verdict[r[n]["wrote_file"]]
                    for n in names
                )
                lines.append(f"| {r['case']} | — | {cells} |")
                continue
            b = r["before"]
            cells = " | ".join(B.cell(r[n]) for n in names)
            lines.append(
                f"| {r['case']} | {100 * b['within']:.0f}% · {b['median']:.2f} s | {cells} |"
            )
        t = {n: statistics.median(r[n]["secs"] for r in rows) for n in names}
        lines += [
            "",
            "Median run time: " + ", ".join(f"{n} {t[n]:.0f} s" for n in names) + ".",
            "",
        ]
    lines.append(
        f"Cells: share of lines within {B.TOLERANCE} s of the official timing · median error. "
        "alass 2.0.0 with default settings (split detection and frame-rate guessing on)."
    )
    path.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    if sys.argv[1:] == ["--markdown"]:  # re-render from alass.json
        write_markdown(json.loads((HERE / "alass.json").read_text()))
    else:
        main()
