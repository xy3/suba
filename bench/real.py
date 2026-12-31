#!/usr/bin/env python3
"""Every tool on real subtitles people uploaded to OpenSubtitles.

bench/real_fetch.py downloads them.  Each one is checked line by line
against the film's official subtitle track in the same language: a line
whose words match an official line exactly (and only that one) should end
up where the official line starts.  Lines without such a match aren't
scored, and files with too few of them are left out:

  - other translations of the film, which share too few exact lines;
  - exact duplicates of a file already in the set;
  - files checked against an official track that is itself out of step with
    the film (see UNEVEN).

A file counts as fixed when a tool lands as many of its checked lines within
0.5 s as the file's own timing allows ("ceiling": the share of lines that sit
within 0.5 s of their neighbours' shift; a few subtitlers time a line early
or late), less two points.  A file that was already in sync and that a tool
left alone, or refused to touch, counts as kept.

Results are saved after every file, and a rerun skips files already done.

    ALASS=path/to/alass LAPSE=path/to/lapse python bench/real.py
    python bench/real.py --suba-only   # rerun suba alone on every file
"""

import bisect
import hashlib
import json
import statistics
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import features as F  # noqa: E402
import others as O  # noqa: E402
import run as B  # noqa: E402

suba = B.suba
MEDIA = B.MEDIA
WORK = MEDIA / "work-real"
RESULTS = HERE / "real.json"
MIN_MATCHED, MIN_SHARE = 30, 0.4
TOOLS = ("suba", "ffsubsync", "alass", "lapse")
# Official tracks that can't serve as the answer: Charade's Spanish track,
# aligned on the film's voice track 120 lines at a time, sits 0.4-1.1 s early
# for the first 45 minutes and within 0.15 s after (the other official tracks
# stay within 0.4 s throughout).  Every Spanish upload copied from it, or
# timed like it, would be scored against the wrong times.
UNEVEN = {("charade", "es")}

VIDEO = {
    "charade": MEDIA / "charade" / "charade.webm",
    "tos": B.VIDEO,
    "sita": MEDIA / "sita" / "sita.mp4",
}
TOS_NAMES = dict(en="en", de="de", es="es", fr="fr-orig", it="it", nl="nl")
TOS_NAMES.update(ru="ru", ja="JP", zh="CH")


def official(film, lang):
    if film == "charade":
        return MEDIA / "charade" / f"charade.{lang}.srt"
    if film == "sita":
        return MEDIA / "sita" / f"sita.{lang}.srt"
    return MEDIA / "subs" / f"TOS-{TOS_NAMES[lang]}.srt"


def norm(text):
    t = unicodedata.normalize("NFKC", suba.strip_tags(text)).lower()
    return " ".join("".join(c if c.isalnum() else " " for c in t).split())


def longest_chain(pairs):
    """The longest run of (line, official line) pairs in order in both."""
    tails, ends, prev = [], [], [None] * len(pairs)
    for k, (_, j) in enumerate(pairs):
        p = bisect.bisect_left(tails, j)
        if p == len(tails):
            tails.append(j)
            ends.append(k)
        else:
            tails[p], ends[p] = j, k
        prev[k] = ends[p - 1] if p else None
    out, k = [], ends[-1] if ends else None
    while k is not None:
        out.append(pairs[k])
        k = prev[k]
    return out[::-1]


def truth(sub, off):
    """{line index: where it belongs} for lines that match one official line."""
    where = {}
    for j, o in enumerate(off):
        where.setdefault(norm(o["text"]), []).append(j)
    pairs = []
    for i, e in enumerate(sub):
        n = norm(e["text"])
        if len(n) >= 8 and len(where.get(n, [])) == 1:
            pairs.append((i, where[n][0]))
    pairs = longest_chain(pairs)
    # A short common line can still pair with the wrong one: drop pairs
    # whose shift is far from their neighbours'.
    shift = [off[j]["start"] - sub[i]["start"] for i, j in pairs]
    keep = {}
    for k, (i, j) in enumerate(pairs):
        near = shift[max(0, k - 7) : k] + shift[k + 1 : k + 8]
        if near and abs(shift[k] - statistics.median(near)) <= 1.5:
            keep[i] = off[j]["start"]
    return keep


def ceiling(sub, t):
    """Share of checked lines a perfect smooth fix would land within 0.5 s."""
    ks = sorted(t)
    shift = [t[i] - sub[i]["start"] for i in ks]
    near = [statistics.median(shift[max(0, k - 7) : k + 8]) for k in range(len(ks))]
    return sum(abs(s - n) <= B.TOLERANCE for s, n in zip(shift, near)) / len(ks)


def kind(sub, t):
    ks = sorted(t)
    shift = [t[i] - sub[i]["start"] for i in ks]
    third = max(1, len(ks) // 3)
    a, b = statistics.median(shift[:third]), statistics.median(shift[-third:])
    if abs(a) < B.TOLERANCE and abs(b) < B.TOLERANCE:
        return "in sync", a, b
    return ("offset" if abs(a - b) < 1.0 else "drift or cut"), a, b


def score(sub, t, out_path):
    """Share of checked lines within 0.5 s of where they belong."""
    if not out_path.exists():
        return None
    queues = {}
    for o in suba.parse_subtitle(str(out_path)):
        queues.setdefault(norm(o["text"]), []).append(o["start"])
    where = {}
    for i, e in enumerate(sub):
        q = queues.get(norm(e["text"]))
        if q:
            where[i] = q.pop(0)
    errs = [abs(where[i] - t[i]) if i in where else float("inf") for i in t]
    return {
        "within": sum(e <= B.TOLERANCE for e in errs) / len(errs),
        "median": statistics.median(errs),
        "dropped": sum(e == float("inf") for e in errs),
    }


def cases():
    manifest = json.loads((HERE / "real_manifest.json").read_text())
    seen, out, skipped = set(), [], []
    for m in manifest:
        if (m["film"], m["official"]) in UNEVEN:
            skipped.append((m["file"], "official track out of step with the film"))
            continue
        if m["parts"] > 1:  # one disc of two: not this benchmark
            skipped.append((m["file"], "one disc of two"))
            continue
        sub = suba.parse_subtitle(str(MEDIA / m["file"]))
        key = hashlib.sha1(
            json.dumps([(round(e["start"], 2), norm(e["text"])) for e in sub]).encode()
        ).hexdigest()
        if key in seen:
            skipped.append((m["file"], "duplicate"))
            continue
        seen.add(key)
        t = truth(sub, suba.parse_subtitle(str(official(m["film"], m["official"]))))
        if len(t) < MIN_MATCHED or len(t) < MIN_SHARE * len(sub):
            skipped.append((m["file"], f"only {len(t)} of {len(sub)} lines checkable"))
            continue
        out.append((m, sub, t))
    return out, skipped


def outcome(row, name):
    r = row[name]
    if r["score"] is None:
        return "kept" if row["kind"] == "in sync" else "refused"
    ok = r["score"]["within"] >= row["ceiling"] - 0.02
    if row["kind"] == "in sync":
        return "kept" if ok else "broke"
    return "fixed" if ok else "wrong"


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    done = (
        {r["file"]: r for r in json.loads(RESULTS.read_text())}
        if RESULTS.exists()
        else {}
    )
    todo, skipped = cases()
    suba_only = "--suba-only" in sys.argv
    for m, sub, t in todo:
        if suba_only and m["file"] in done:
            row = done[m["file"]]
            src, stem = MEDIA / m["file"], f"{m['film']}-{Path(m['file']).stem}"
            cmd = B.tools(src, WORK / stem, VIDEO[m["film"]])["suba"]
            dst = Path(cmd[cmd.index("-o") + 1])
            dst.unlink(missing_ok=True)
            code, secs, log = B.run(cmd)
            (WORK / f"{dst.name}.log").write_text(log)
            row["suba"] = {"score": score(sub, t, dst), "secs": secs, "code": code}
            row["suba"]["outcome"] = outcome(row, "suba")
            RESULTS.write_text(
                json.dumps(list(done.values()), indent=1, ensure_ascii=False)
            )
            print(f"{m['file']:34s} suba {row['suba']['outcome']}", flush=True)
            continue
        if m["file"] in done:
            continue
        k, a, b = kind(sub, t)
        row = {
            "file": m["file"],
            "film": m["film"],
            "language": m["language"],
            "release": m["release"],
            "subtitle_id": m["subtitle_id"],
            "lines": len(sub),
            "checked": len(t),
            "ceiling": ceiling(sub, t),
            "kind": k,
            "shift_start": a,
            "shift_end": b,
        }
        src = MEDIA / m["file"]
        video = VIDEO[m["film"]]
        stem = f"{m['film']}-{src.stem}"
        tools = F.attempt(src, WORK / stem, video)
        for name, (dst, code, secs) in tools.items():
            row[name] = {"score": score(sub, t, dst), "secs": secs, "code": code}
        for name in O.OTHERS:
            dst = WORK / f"{stem}.{name}.srt"
            dst.unlink(missing_ok=True)
            code, secs, log = B.run(O.command(name, src, video, dst))
            (WORK / f"{dst.name}.log").write_text(log)
            row[name] = {"score": score(sub, t, dst), "secs": secs, "code": code}
        for name in TOOLS:
            row[name]["outcome"] = outcome(row, name)
        done[m["file"]] = row
        RESULTS.write_text(
            json.dumps(list(done.values()), indent=1, ensure_ascii=False)
        )
        print(
            f"{m['file']:34s} {k:12s} {a:+8.2f}→{b:+8.2f}  "
            + "  ".join(f"{n} {row[n]['outcome']}" for n in TOOLS),
            flush=True,
        )
    print(f"\n{len(todo)} files run; left out:")
    for f, why in skipped:
        print(f"  {f}: {why}")


def one_offset_best(sub, t):
    """Share of checked lines the best single offset lands within 0.5 s."""
    shift = statistics.median(t[i] - sub[i]["start"] for i in t)
    return sum(abs(t[i] - sub[i]["start"] - shift) <= B.TOLERANCE for i in t) / len(t)


def group(row, sub, t):
    if row["kind"] == "in sync":
        return "Already in sync"
    if one_offset_best(sub, t) < row["ceiling"] - 0.02:
        return "Drifts or uneven: no single offset fits"
    return "Off by one offset"


GROUPS = (
    "Off by one offset",
    "Drifts or uneven: no single offset fits",
    "Already in sync",
)


def write_markdown(path=HERE / "real.md"):
    rows = json.loads(RESULTS.read_text())
    manifest = {
        m["file"]: m for m in json.loads((HERE / "real_manifest.json").read_text())
    }
    by = {g: [] for g in GROUPS}
    for r in rows:
        m = manifest[r["file"]]
        sub = suba.parse_subtitle(str(MEDIA / r["file"]))
        t = truth(sub, suba.parse_subtitle(str(official(m["film"], m["official"]))))
        r["group"] = group(r, sub, t)
        by[r["group"]].append(r)

    def pct(r, name):
        s = r[name]["score"]
        return "refused" if s is None else f"{100 * s['within']:.1f}%"

    out = [
        "# Real subtitles from OpenSubtitles",
        "",
        f"{len(rows)} subtitles people uploaded for Charade, Tears of Steel and "
        "Sita Sings the Blues, run through each tool against our copy of the "
        "film and checked line by line against the official track.  How they "
        "were chosen and scored: `bench/real.py`.",
        "",
        "| | " + " | ".join(TOOLS) + " |",
        "|---|" + "---|" * len(TOOLS),
    ]
    for g in GROUPS:
        rs = by[g]
        if not rs:
            continue
        good = "kept" if g == "Already in sync" else "fixed"
        cells = []
        for n in TOOLS:
            k = sum(r[n]["outcome"] == good for r in rs)
            ws = [r[n]["score"]["within"] for r in rs if r[n]["score"] is not None]
            mean = f", {100 * statistics.mean(ws):.1f}% of lines" if ws else ""
            cells.append(f"{k} {good}{mean}")
        out.append(f"| {g} ({len(rs)}) | " + " | ".join(cells) + " |")
    secs = {
        n: statistics.median(r[n]["secs"] for r in rows if r["film"] == "charade")
        for n in TOOLS
    }
    out.append(
        "| Median time, Charade | "
        + " | ".join(f"{secs[n]:.0f} s" for n in TOOLS)
        + " |"
    )
    out += [
        "",
        "A file counts as fixed when a tool lands its checked lines within 0.5 s "
        "as well as the file's own timing allows, less two points; a file "
        "already in sync counts as kept when it stays that way.  The share of "
        "lines is the mean over the group's files, for the files each tool "
        "wrote.",
        "",
        "The tools were timed on different days here.  `bench/speed.py` runs suba "
        "and lapse in turn on the same Charade files: median 8 s for suba 0.8.5, "
        "11 s for lapse.",
        "",
    ]
    for g in GROUPS:
        if not by[g]:
            continue
        out += [
            f"## {g}",
            "",
            "| File | Release | Lines checked | Best possible | "
            + " | ".join(TOOLS)
            + " |",
            "|---|---|---|---|" + "---|" * len(TOOLS),
        ]
        for r in by[g]:
            name = Path(r["file"]).name
            link = f"[{name}](https://www.opensubtitles.com/en/subtitles/{r['subtitle_id']})"
            out.append(
                f"| {link} | {r['release'][:48]} | {r['checked']} of {r['lines']} | "
                f"{100 * r['ceiling']:.1f}% | "
                + " | ".join(pct(r, n) for n in TOOLS)
                + " |"
            )
        out.append("")
    path.write_text("\n".join(out))


if __name__ == "__main__":
    if "--report" not in sys.argv:
        main()
    write_markdown()
