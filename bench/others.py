#!/usr/bin/env python3
"""Add alass and lapse to both benchmarks, plus "recut" cases where the shift
jumps partway through.

    alass 2.0.0   https://github.com/kaegi/alass             default settings
    lapse 2.5.1   https://github.com/Schwponaco-org/lapse    default settings,
                  plus --no-cache (so its run times compare: it caches the
                  speech of every video it has seen) and --no-embedded (sync
                  on the sound, as the others do; none of these videos has a
                  subtitle track anyway)

Reuses the suba and ffsubsync results already in results.json and
features.json; only the recut cases run every tool.

    bench/fetch.sh && bench/fetch_features.sh
    ALASS=path/to/alass LAPSE=path/to/lapse python bench/others.py
"""

import json
import os
import statistics
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import features as F  # noqa: E402
import run as B  # noqa: E402

suba = B.suba
ALASS = os.environ.get("ALASS", "alass")
LAPSE = os.environ.get("LAPSE", "lapse")
WORK = B.MEDIA / "work-alass"
OTHERS = ("alass", "lapse")
# Exit codes that mean "ran and decided"; anything else means it failed.
# lapse exits 3 when it isn't sure, and then writes nothing at --output.
DECIDED = {"alass": {0}, "lapse": {0, 3}}


def command(name, src, video, dst):
    if name == "alass":
        return [ALASS, str(video), str(src), str(dst)]
    return [
        LAPSE,
        str(video),
        str(src),
        "--output",
        str(dst),
        "--no-backup",
        "--no-sidecar",
        "--no-cache",
        "--no-embedded",
    ]


def other(name, src, video):
    dst = WORK / f"{src.stem}.{name}.srt"
    dst.unlink(missing_ok=True)
    code, secs, log = B.run(command(name, src, video, dst))
    (WORK / f"{dst.name}.log").write_text(log)
    return dst, code, secs


# --suba-only: keep every other tool's result from the last others.json and
# rerun suba alone (its other results come from results.json and features.json).
SUBA_ONLY = False
PREV = {}


def keep_previous(row, names):
    old = PREV[row["case"]]
    for name in names:
        row[name] = old[name]


def attempt(src, prefix, video):
    if not SUBA_ONLY:
        return F.attempt(src, prefix, video)
    cmd = B.tools(src, prefix, video)["suba"]
    dst = Path(cmd[cmd.index("-o") + 1])
    dst.unlink(missing_ok=True)
    code, secs, log = B.run(cmd)
    (WORK / f"{dst.name}.log").write_text(log)
    return {"suba": (dst, code, secs)}


def run_others(row, ref, src, video):
    if SUBA_ONLY:
        return keep_previous(row, OTHERS)
    for name in OTHERS:
        score_row(row, name, ref, *other(name, src, video))


def mismatch_others(row, src, video):
    if SUBA_ONLY:
        return keep_previous(row, OTHERS)
    for name in OTHERS:
        dst, code, secs = other(name, src, video)
        row[name] = {"wrote_file": dst.exists(), "secs": secs, "code": code}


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


def cuts(ref, shift, at):
    """Shifted by `shift`, then by each (time, extra) for lines after time."""
    out = []
    for e in ref:
        add = shift + sum(x for t, x in at if e["start"] >= t)
        out.append({**e, "start": e["start"] + add, "end": e["end"] + add})
    return out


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
        run_others(row, ref, src, video)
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
        mismatch_others(row, src, B.VIDEO)
        out["short"].append(row)
        print(json.dumps(row), flush=True)

    label = "first 43% of the track (CD1), en +7.3 s"
    ref = suba.parse_subtitle(str(B.MEDIA / "subs" / "TOS-en.srt"))
    ref = ref[: int(len(ref) * 0.43)]
    src = WORK / "tos_half.en.srt"
    suba.write_subtitle(str(src), shifted(ref, 7.3, 1.0))
    row = dict(old[label])
    run_others(row, ref, src, B.VIDEO)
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
        for name, (dst, code, secs) in attempt(src, WORK / src.stem, B.VIDEO).items():
            score_row(row, name, ref, dst, code, secs)
        if SUBA_ONLY:
            keep_previous(row, ["ffsubsync"])
        run_others(row, ref, src, B.VIDEO)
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
        run_others(row, ref, src, video)
        out["features"].append(row)
        print(json.dumps(row), flush=True)

    for label, video, path, tag in F.MISMATCH:
        src = WORK / f"ft_mismatch.{tag}.srt"
        src.write_bytes(path.read_bytes())
        row = dict(old[label])
        mismatch_others(row, src, video)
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
        for name, (dst, code, secs) in attempt(src, WORK / src.stem, F.CHARADE).items():
            score_row(row, name, ref, dst, code, secs)
        if SUBA_ONLY:
            keep_previous(row, ["ffsubsync"])
        run_others(row, ref, src, F.CHARADE)
        out["features"].append(row)
        print(json.dumps(row), flush=True)

    # Harder recuts: two scenes cut (a TV rip with its ad breaks taken out
    # leaves the same pattern), and a cut on top of PAL drift.
    for lang, label, stem, make in (
        (
            "en",
            "Charade, en two cuts: +7.3 s, +27.3 s after 40:00, +52.3 s after 80:00",
            "ft_twocuts_en",
            lambda ref: cuts(ref, 7.3, [(2400.0, 20.0), (4800.0, 25.0)]),
        ),
        (
            "fr",
            "Charade, fr two cuts: +7.3 s, +27.3 s after 40:00, +52.3 s after 80:00",
            "ft_twocuts_fr",
            lambda ref: cuts(ref, 7.3, [(2400.0, 20.0), (4800.0, 25.0)]),
        ),
        (
            "fr",
            "Charade, fr PAL drift and a cut: +30 s more after 60:00",
            "ft_palcut_fr",
            lambda ref: cuts(shifted(ref, 7.3, B.PAL), 0.0, [(3600.0 * B.PAL, 30.0)]),
        ),
    ):
        ref = suba.parse_subtitle(str(F.MEDIA / "charade" / f"charade.{lang}.srt"))
        src = WORK / f"{stem}.{lang}.srt"
        suba.write_subtitle(str(src), make(ref))
        row = {"case": label, "kind": "recut", "before": B.score(ref, src)}
        new_case = label not in PREV
        tools = (
            F.attempt(src, WORK / src.stem, F.CHARADE)
            if new_case
            else attempt(src, WORK / src.stem, F.CHARADE)
        )
        for name, (dst, code, secs) in tools.items():
            score_row(row, name, ref, dst, code, secs)
        if SUBA_ONLY and not new_case:
            keep_previous(row, ["ffsubsync", *OTHERS])
        else:
            for name in OTHERS:
                score_row(row, name, ref, *other(name, src, F.CHARADE))
        out["features"].append(row)
        print(json.dumps(row), flush=True)

    # Ad breaks.  A TV recording keeps the adverts the subtitles never had;
    # subtitles captured from a broadcast keep the gaps the clean release
    # doesn't.  Four breaks, so the offsets add up past --max-shift.
    tv = tv_recording()
    for lang in ("en", "fr"):
        ref = suba.parse_subtitle(str(F.MEDIA / "charade" / f"charade.{lang}.srt"))
        on_tv = cuts(ref, 0.0, TV_BREAKS)  # where each line is in the recording
        for label, stem, video, truth, bad in (
            (
                f"Charade, {lang} on a TV recording: four ad breaks left in, +7.3 s",
                f"ft_tv_{lang}",
                tv,
                on_tv,
                shifted(ref, 7.3, 1.0),
            ),
            (
                f"Charade, {lang} timed for a broadcast: four ad breaks, +7.3 s",
                f"ft_broadcast_{lang}",
                F.CHARADE,
                ref,
                cuts(ref, 7.3, BROADCAST_BREAKS),
            ),
        ):
            src = WORK / f"{stem}.{lang}.srt"
            suba.write_subtitle(str(src), bad)
            row = {"case": label, "kind": "adbreaks", "before": B.score(truth, src)}
            fresh_row(row, truth, src, video)
            out["features"].append(row)
            print(json.dumps(row), flush=True)

    # Two discs' subtitles pasted into one file: the times start over.
    ref = suba.parse_subtitle(str(F.MEDIA / "charade" / "charade.en.srt"))
    at = 3300.0
    joined = [
        {
            **e,
            "start": e["start"] + 7.3 - (at if e["start"] >= at else 0.0),
            "end": e["end"] + 7.3 - (at if e["start"] >= at else 0.0),
        }
        for e in ref
    ]
    label = "Charade, en: two discs' subtitles in one file, restarting at 55:00"
    src = WORK / "ft_joined_en.en.srt"
    suba.write_subtitle(str(src), joined)
    row = {"case": label, "kind": "joined", "before": B.score(ref, src)}
    fresh_row(row, ref, src, F.CHARADE)
    out["features"].append(row)
    print(json.dumps(row), flush=True)

    # A recording that started early: the programme before it (here, part of
    # Sita Sings the Blues) runs first, so the whole film comes that much later.
    for pad in EARLY_PADS:
        video = early_recording(pad)
        for lang in ("en", "fr"):
            ref = suba.parse_subtitle(str(F.MEDIA / "charade" / f"charade.{lang}.srt"))
            truth = shifted(ref, pad, 1.0)
            label = f"Charade, {lang} on a recording that started {pad / 60:g} minutes early"
            src = WORK / f"ft_early{pad:g}_{lang}.{lang}.srt"
            suba.write_subtitle(str(src), ref)
            row = {"case": label, "kind": "early", "before": B.score(truth, src)}
            fresh_row(row, truth, src, video)
            out["features"].append(row)
            print(json.dumps(row), flush=True)

    (HERE / "others.json").write_text(json.dumps(out, indent=2))
    write_markdown(out)


def fresh_row(row, truth, src, video):
    """Every tool on a case; with --suba-only, others only if it's new."""
    new_case = row["case"] not in PREV
    tools = (
        F.attempt(src, WORK / src.stem, video)
        if new_case
        else attempt(src, WORK / src.stem, video)
    )
    for name, (dst, code, secs) in tools.items():
        score_row(row, name, truth, dst, code, secs)
    if SUBA_ONLY and not new_case:
        keep_previous(row, ["ffsubsync", *OTHERS])
    else:
        for name in OTHERS:
            score_row(row, name, truth, *other(name, src, video))


# Film time and length of each break: in the recording, everything after a
# break plays that much later.  Cut at pauses, as broadcasters do.
TV_BREAKS = [(933.0, 150.0), (2091.0, 180.0), (3345.0, 150.0), (4506.5, 180.0)]
BROADCAST_BREAKS = [(900.0, 150.0), (2100.0, 180.0), (3300.0, 150.0), (4500.0, 180.0)]


EARLY_PADS = (1500.0, 2400.0)


def early_recording(pad):
    """Charade's soundtrack after `pad` seconds of another programme."""
    dst = F.MEDIA / "charade" / f"charade_early{pad:g}.mka"
    if dst.exists():
        return dst
    fmt = "aformat=sample_rates=48000:channel_layouts=stereo"
    graph = (
        f"[0:a]{fmt},atrim=600:{600 + pad:g},asetpts=N/SR/TB[p];"
        f"[1:a]{fmt},asetpts=N/SR/TB[c];[p][c]concat=n=2:v=0:a=1[out]"
    )
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(F.MEDIA / "sita" / "sita.mp4"),
            "-i",
            str(F.CHARADE),
            "-filter_complex",
            graph,
            "-map",
            "[out]",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            str(dst),
        ],
        check=True,
    )
    return dst


def tv_recording():
    """Charade's soundtrack with four ad breaks left in, made once.

    The adverts are Tears of Steel's dialogue and Sita Sings the Blues'
    songs: talk and music, as real ones are.
    """
    dst = F.MEDIA / "charade" / "charade_tv.mka"
    if dst.exists():
        return dst
    ads = [("t", 0, 150), ("s", 600, 780), ("t", 300, 450), ("s", 2400, 2580)]
    fmt = "aformat=sample_rates=48000:channel_layouts=stereo"
    graph = [
        f"[0:a]{fmt},asplit=5[c0][c1][c2][c3][c4]",
        f"[1:a]{fmt},asplit=2[t0][t1]",
        f"[2:a]{fmt},asplit=2[s0][s1]",
    ]
    edges = [0.0] + [at for at, _ in TV_BREAKS] + [None]
    order = []
    for k in range(5):
        end = f":{edges[k + 1]}" if edges[k + 1] is not None else ""
        graph.append(f"[c{k}]atrim={edges[k]}{end},asetpts=N/SR/TB[p{k}]")
        order.append(f"[p{k}]")
        if k < 4:
            src, a, b = ads[k]
            n = sum(1 for x in ads[:k] if x[0] == src)
            graph.append(f"[{src}{n}]atrim={a}:{b},asetpts=N/SR/TB[ad{k}]")
            order.append(f"[ad{k}]")
    graph.append("".join(order) + "concat=n=9:v=0:a=1[out]")
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(F.CHARADE),
            "-i",
            str(B.VIDEO),
            "-i",
            str(F.MEDIA / "sita" / "sita.mp4"),
            "-filter_complex",
            ";".join(graph),
            "-map",
            "[out]",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            str(dst),
        ],
        check=True,
    )
    return dst


def write_markdown(out, path=HERE / "others.md"):
    names = ("suba", "ffsubsync", *OTHERS)
    verdict = {True: "**wrote a wrong file**", False: "refused"}
    lines = []
    for title, rows in (
        ("Tears of Steel (12 min)", out["short"]),
        ("Feature films", out["features"]),
    ):
        lines += [
            f"### {title}",
            "",
            "| Case | Before | suba | ffsubsync | alass | lapse |",
            "|------|--------|------|-----------|-------|-------|",
        ]
        for r in rows:
            if r.get("kind") == "mismatch":
                cells = " | ".join(
                    "couldn't read the file"  # alass stops on a malformed line
                    if n in DECIDED and r[n]["code"] not in DECIDED[n]
                    else verdict[r[n]["wrote_file"]]
                    for n in names
                )
                lines.append(f"| {r['case']} | — | {cells} |")
                continue
            b = r["before"]
            cells = " | ".join(
                "failed"
                if n in DECIDED and r[n]["code"] not in DECIDED[n]
                else B.cell(r[n])
                for n in names
            )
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
        "alass 2.0.0 with default settings (split detection and frame-rate guessing on); "
        "lapse 2.5.1 with default settings plus `--no-cache` and `--no-embedded`."
    )
    path.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    if sys.argv[1:] == ["--markdown"]:  # re-render from others.json
        write_markdown(json.loads((HERE / "others.json").read_text()))
    else:
        if sys.argv[1:] == ["--suba-only"]:
            SUBA_ONLY = True
            prev = json.loads((HERE / "others.json").read_text())
            PREV = {r["case"]: r for r in prev["short"] + prev["features"]}
        main()
