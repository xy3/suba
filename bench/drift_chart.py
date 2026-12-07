#!/usr/bin/env python3
"""The README's drift chart: one real download, synced by each tool.

Reads a subtitle from bench/real.py's run (the file and each tool's output in
bench/media), measures how late every checked line lands against the official
track, and draws the 5-minute medians as docs/drift-light.svg and
docs/drift-dark.svg.

    python bench/drift_chart.py
"""

import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import real as R  # noqa: E402

import main as suba  # noqa: E402

DOCS = HERE.parent / "docs"
FILE = "real/charade/en-718618.srt"
OTHERS = ("ffsubsync", "alass", "lapse")
STEP = 5  # minutes per median
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"

THEMES = {
    "light": {
        "surface": "#ffffff",
        "ink": "#191919",
        "ink2": "#666666",
        "rule": "#e7e7e7",
        "band": "#edf3fc",
        "suba": "#257de0",
        "other": "#a3a9b0",
    },
    "dark": {
        "surface": "#0d1117",
        "ink": "#efefef",
        "ink2": "#9c9c9c",
        "rule": "#303030",
        "band": "#152030",
        "suba": "#338ced",
        "other": "#6e7681",
    },
}


def errors():
    """{tool: (share within tolerance, [(minute, error s), ...])}."""
    manifest = {
        m["file"]: m for m in json.loads((HERE / "real_manifest.json").read_text())
    }
    m = manifest[FILE]
    sub = suba.parse_subtitle(str(R.MEDIA / FILE))
    t = R.truth(sub, suba.parse_subtitle(str(R.official(m["film"], m["official"]))))
    stem = f"{m['film']}-{Path(FILE).stem}"
    out = {}
    for tool in ("suba", *OTHERS):
        queues = {}
        for o in suba.parse_subtitle(str(R.MEDIA / "work-real" / f"{stem}.{tool}.srt")):
            queues.setdefault(R.norm(o["text"]), []).append(o["start"])
        pts = []
        for i, e in enumerate(sub):
            q = queues.get(R.norm(e["text"]))
            w = q.pop(0) if q else None
            if i in t and w is not None:
                pts.append((t[i] / 60, w - t[i]))
        within = sum(abs(v) <= R.B.TOLERANCE for _, v in pts) / len(t)
        out[tool] = (within, pts)
    first = statistics.median(t[i] - sub[i]["start"] for i in sorted(t)[:100])
    last = statistics.median(t[i] - sub[i]["start"] for i in sorted(t)[-100:])
    return out, len(t), abs(last - first)


def medians(pts):
    end = max(m for m, _ in pts)
    out = []
    for b in range(0, int(end) + 1, STEP):
        e = [v for m, v in pts if b <= m < b + STEP]
        if len(e) >= 8:
            out.append((b + STEP / 2, statistics.median(e)))
    return out


def draw(data, checked, drift, th):
    W, H = 1000, 480
    L, Rm, T, B = 90, 250, 92, 70
    pw, ph = W - L - Rm, H - T - B
    X1 = 120
    Y0, Y1 = -0.6, 1.0
    x = lambda m: L + m / X1 * pw  # noqa: E731
    y = lambda s: T + (Y1 - s) / (Y1 - Y0) * ph  # noqa: E731
    line = lambda ps: "M" + " L".join(f"{x(m):.1f},{y(v):.1f}" for m, v in ps)  # noqa: E731
    pct = lambda tool: f"{round(100 * data[tool][0])}%"  # noqa: E731
    o = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
        f'viewBox="0 0 {W} {H}" font-family="{FONT}">',
        f'<rect width="{W}" height="{H}" rx="6" fill="{th["surface"]}"/>',
        f'<text x="{L}" y="38" font-size="22" font-weight="700" fill="{th["ink"]}">'
        f"A real download that drifts {drift:.1f} s over the film, synced by each tool</text>",
        f'<text x="{L}" y="64" font-size="15" fill="{th["ink2"]}">Charade (1963), English '
        f"subtitles from OpenSubtitles. {checked:,} lines checked against the official "
        f"track; {STEP}-minute medians.</text>",
        f'<rect x="{L}" y="{y(0.5):.1f}" width="{pw}" height="{y(-0.5) - y(0.5):.1f}" '
        f'fill="{th["band"]}"/>',
        f'<text x="{L + 8}" y="{y(0.5) + 18:.1f}" font-size="13" fill="{th["ink2"]}">'
        "within half a second: counts as right</text>",
    ]
    for v in (-0.5, 0, 0.5, 1):
        o.append(
            f'<line x1="{L}" x2="{L + pw}" y1="{y(v):.1f}" y2="{y(v):.1f}" '
            f'stroke="{th["rule"]}" stroke-width="1"/>'
        )
        o.append(
            f'<text x="{L - 10}" y="{y(v) + 5:.1f}" font-size="13" fill="{th["ink2"]}" '
            f'text-anchor="end">{v:+.1f} s</text>'
        )
    for m in range(0, X1 + 1, 20):
        o.append(
            f'<text x="{x(m):.1f}" y="{T + ph + 24}" font-size="13" fill="{th["ink2"]}" '
            f'text-anchor="middle">{m} min</text>'
        )
    o.append(
        f'<text x="{L + pw / 2}" y="{H - 16}" font-size="14" fill="{th["ink2"]}" '
        'text-anchor="middle">Time in the film</text>'
    )
    o.append(
        f'<text transform="translate(24,{T + ph / 2}) rotate(-90)" font-size="14" '
        f'fill="{th["ink2"]}" text-anchor="middle">How late each line shows (s)</text>'
    )
    for tool in OTHERS:
        o.append(
            f'<path d="{line(medians(data[tool][1]))}" fill="none" stroke="{th["other"]}" '
            'stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>'
        )
    s = medians(data["suba"][1])
    o.append(
        f'<path d="{line(s)}" fill="none" stroke="{th["surface"]}" stroke-width="6" '
        'stroke-linejoin="round"/>'
    )
    o.append(
        f'<path d="{line(s)}" fill="none" stroke="{th["suba"]}" stroke-width="3" '
        'stroke-linejoin="round" stroke-linecap="round"/>'
    )
    gx = x(X1) + 12
    ge = statistics.mean(medians(data[t][1])[-1][1] for t in OTHERS)
    se = s[-1][1]
    o += [
        f'<text x="{gx}" y="{y(ge) - 20:.1f}" font-size="14" font-weight="700" '
        f'fill="{th["ink"]}">{", ".join(OTHERS)}</text>',
        f'<text x="{gx}" y="{y(ge) - 2:.1f}" font-size="13" fill="{th["ink2"]}">'
        "one offset for the whole film</text>",
        f'<text x="{gx}" y="{y(ge) + 16:.1f}" font-size="13" fill="{th["ink2"]}">'
        f"{', '.join(pct(t) for t in OTHERS)} of lines right</text>",
        f'<line x1="{gx - 8}" x2="{gx - 3}" y1="{y(se) - 3:.1f}" y2="{y(se) - 3:.1f}" '
        f'stroke="{th["suba"]}" stroke-width="3"/>',
        f'<text x="{gx}" y="{y(se) + 2:.1f}" font-size="14" font-weight="700" '
        f'fill="{th["ink"]}">suba</text>',
        f'<text x="{gx}" y="{y(se) + 20:.1f}" font-size="13" fill="{th["ink2"]}">'
        "follows the drift</text>",
        f'<text x="{gx}" y="{y(se) + 38:.1f}" font-size="13" fill="{th["ink2"]}">'
        f"{pct('suba')} of lines right</text>",
        "</svg>",
    ]
    return "\n".join(o)


def main():
    data, checked, drift = errors()
    for name, th in THEMES.items():
        (DOCS / f"drift-{name}.svg").write_text(draw(data, checked, drift, th) + "\n")
    print(
        "Share of lines within half a second: "
        + ", ".join(f"{t} {100 * data[t][0]:.1f}%" for t in ("suba", *OTHERS))
    )


if __name__ == "__main__":
    main()
