#!/usr/bin/env python3
"""The README's comparison table, counted from bench/others.json.

Writes docs/compare-light.svg and docs/compare-dark.svg (the same table with
coloured cells: GitHub strips colour from markdown tables) and prints the
plain markdown version of it.

    python bench/summary.py
"""

import json
import statistics
from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent
DOCS = HERE.parent / "docs"
TOOLS = ("suba", "ffsubsync", "alass", "lapse")
FIXED = 0.99  # share of lines within the tolerance for a case to count as fixed


def kind(case):
    c = case["case"]
    if case.get("kind") == "early":  # rare in practice: kept in others.md only
        return None
    if case.get("kind") in ("recut", "adbreaks", "joined"):
        return case["kind"]
    if case.get("kind") == "mismatch":
        return "wrong"
    if "CD1" in c:
        return "half"
    if ", es " in c:  # Charade's Spanish track is itself unevenly timed: left out
        return None
    if "loud" in c:
        return "loud"
    if "+95" in c or "+150" in c:
        return "minutes"
    return "ordinary"


ROWS = [
    ("ordinary", "Ordinary shifts and PAL drift, 8 languages"),
    ("minutes", "Off by a minute or more"),
    ("loud", "Music as loud as the dialogue, or louder"),
    ("recut", "Scenes cut from the video, one or two"),
    ("adbreaks", "Four TV ad breaks, recorded or broadcast"),
    ("joined", "Two discs' subtitles in one file"),
    ("wrong", "Another film's subtitles"),
    ("half", 'Half a subtitle file, "CD1"'),
]


def outcome(tool, r):
    """'fixed', 'partial', 'refused', 'wrong' or 'unreadable' for one run."""
    x = r[tool]
    if "wrote_file" in x:  # subtitles for another film: writing anything is wrong
        if tool == "alass" and x["code"] != 0:
            return "unreadable"
        return "wrong" if x["wrote_file"] else "refused"
    s = x["score"]
    if s is None:
        return "refused"
    if s["within"] >= FIXED:
        return "fixed"
    return "partial" if s["within"] > 0.05 else "missed"


def cell(key, outcomes, tool):
    """(status, lines of text) for one tool on one row."""
    n = len(outcomes)
    count = {o: outcomes.count(o) for o in set(outcomes)}
    if key == "wrong":
        if count.get("refused") == n:
            return "good", [f"refused {n}"]
        lines = [f"wrong file ×{count['wrong']}"] if count.get("wrong") else []
        if count.get("unreadable"):
            lines.append(f"couldn't read {count['unreadable']}")
        if count.get("refused"):
            lines.append(f"refused {count['refused']}")
        return "bad", lines
    if key == "half":
        # Syncing the half that is there, without a word about the rest, hands
        # over a file that stops mid-film.  Refusing because the file is
        # incomplete is the right answer; refusing because the sync was
        # uncertain is safe, but it never noticed.
        o = outcomes[0]
        if o == "refused":
            return (
                ("good", ["refused", "file incomplete"])
                if tool == "suba"
                else ("medium", ["refused", "not sure"])
            )
        if o == "fixed":
            return "bad", ["synced half", "no warning"]
        return "bad", ["wrong file"]
    fixed = count.get("fixed", 0)
    lines = [str(fixed)]
    if count.get("refused"):
        lines = [f"{fixed}, refused {count['refused']}"]
    if fixed == n:
        return "good", lines
    if fixed == 0 and not count.get("refused"):
        return "bad", lines
    return "medium", lines


def table(out):
    rows = out["short"] + out["features"]
    body = []
    for key, label in ROWS:
        cases = [r for r in rows if kind(r) == key]
        cells = [cell(key, [outcome(t, r) for r in cases], t) for t in TOOLS]
        body.append((f"{label} ({len(cases)})", cells))
    for title, part in (("12-minute short", "short"), ("2-hour feature", "features")):
        t = {n: statistics.median(r[n]["secs"] for r in out[part]) for n in TOOLS}
        best = min(t.values())
        # Blue within a quarter of the fastest, orange up to 2.5 times slower,
        # red beyond that; the fastest is in bold.
        cells = [
            (
                "good"
                if t[n] <= best * 1.25
                else "medium"
                if t[n] <= best * 2.5
                else "bad",
                [f"{t[n]:.0f} s"],
                f"{t[n]:.0f}" == f"{best:.0f}",  # a tie on the chart is a tie
            )
            for n in TOOLS
        ]
        body.append((f"Median time, {title}", cells))
    return body


# Validated with the dataviz skill's palette checker (all pairs, both modes).
THEMES = {
    "light": {
        "surface": "#ffffff",
        "ink": "#191919",
        "ink2": "#666666",
        "rule": "#e7e7e7",
        "good": ("#257de0", "#ffffff"),
        "medium": ("#e8822a", "#0b0b0b"),
        "bad": ("#c93545", "#ffffff"),
        "time": ("#f2f2f2", "#191919"),
    },
    "dark": {
        "surface": "#0d1117",
        "ink": "#efefef",
        "ink2": "#9c9c9c",
        "rule": "#303030",
        "good": ("#338ced", "#ffffff"),
        "medium": ("#d97a22", "#0b0b0b"),
        "bad": ("#b8304a", "#ffffff"),
        "time": ("#21262d", "#efefef"),
    },
}
ICON = {"good": "✓", "medium": "~", "bad": "✗"}
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"


def svg(body, theme):
    th = THEMES[theme]
    label_w, col_w, head_h, row_h, gap, pad = 380, 150, 40, 46, 3, 12
    width = label_w + col_w * len(TOOLS) + pad
    legend_h = 34
    height = head_h + row_h * len(body) + legend_h + pad
    alt = alt_text(body)
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{escape(alt)}" '
        f'font-family="{FONT}" font-size="14">',
        f'<rect width="{width}" height="{height}" rx="6" fill="{th["surface"]}"/>',
    ]
    for i, tool in enumerate(TOOLS):
        x = label_w + col_w * i + col_w / 2
        out.append(
            f'<text x="{x}" y="{head_h - 14}" text-anchor="middle" font-weight="600" '
            f'fill="{th["ink"]}">{tool}</text>'
        )
    for j, (label, cells) in enumerate(body):
        y = head_h + row_h * j
        out.append(
            f'<line x1="{pad}" x2="{width - pad}" y1="{y}" y2="{y}" stroke="{th["rule"]}"/>'
        )
        out.append(
            f'<text x="{pad}" y="{y + row_h / 2 + 5}" fill="{th["ink"]}">{escape(label)}</text>'
        )
        for i, c in enumerate(cells):
            status, lines = c[0], c[1]
            fill, ink = th[status]
            x = label_w + col_w * i
            out.append(
                f'<rect x="{x + gap}" y="{y + gap}" width="{col_w - 2 * gap}" '
                f'height="{row_h - 2 * gap}" rx="4" fill="{fill}"/>'
            )
            timing = len(c) > 2  # a time cell: no tick, the fastest in bold
            if status in ICON and not timing:
                lines = [f"{ICON[status]} {lines[0]}", *lines[1:]]
            weight = ' font-weight="600"' if timing and c[2] else ""
            first = y + row_h / 2 + 5 - 8 * (len(lines) - 1)
            for k, line in enumerate(lines):
                out.append(
                    f'<text x="{x + col_w / 2}" y="{first + 16 * k}" text-anchor="middle" '
                    f'fill="{ink}"{weight}>{escape(line)}</text>'
                )
    y = head_h + row_h * len(body) + 24
    x = pad
    for status, text in (
        ("good", "all fixed, or a bad subtitle refused"),
        ("medium", "some fixed, or left alone safely"),
        ("bad", "none fixed, or a bad file written"),
    ):
        fill, ink = th[status]
        out.append(
            f'<rect x="{x}" y="{y - 13}" width="18" height="18" rx="4" fill="{fill}"/>'
        )
        out.append(
            f'<text x="{x + 9}" y="{y + 1}" text-anchor="middle" font-size="12" '
            f'fill="{ink}">{ICON[status]}</text>'
        )
        out.append(
            f'<text x="{x + 26}" y="{y + 1}" font-size="13" fill="{th["ink2"]}">{text}</text>'
        )
        x += 26 + 6.9 * len(text) + 18
    out.append("</svg>")
    return "\n".join(out) + "\n"


def alt_text(body):
    return "; ".join(
        f"{label}: " + ", ".join(f"{t} {' '.join(c[1])}" for t, c in zip(TOOLS, cells))
        for label, cells in body
    )


def markdown(body):
    lines = [
        "| Case | " + " | ".join(TOOLS) + " |",
        "|------|" + "|".join(":---:" for _ in TOOLS) + "|",
    ]
    for label, cells in body:
        lines.append(
            f"| {label} | " + " | ".join(", ".join(c[1]) for c in cells) + " |"
        )
    return "\n".join(lines)


def main():
    body = table(json.loads((HERE / "others.json").read_text()))
    DOCS.mkdir(exist_ok=True)
    for theme in THEMES:
        (DOCS / f"compare-{theme}.svg").write_text(svg(body, theme))
    print(markdown(body))
    print("\nalt text:", alt_text(body))


if __name__ == "__main__":
    main()
