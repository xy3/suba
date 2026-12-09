#!/usr/bin/env python3
"""Time suba and lapse on the same Charade files, one after the other.

Run times on a shared machine drift while a benchmark runs, so timing the tools
in separate passes can favour whichever ran in a quiet moment.  This runs the
two alternately on each file (both without their caches), so they meet the same
conditions, and prints the medians.

    LAPSE=path/to/lapse python bench/speed.py [N files, default all]
"""

import json
import os
import statistics
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run as B  # noqa: E402

LAPSE = os.environ.get("LAPSE", "lapse")
VIDEO = B.MEDIA / "charade" / "charade.webm"


def main():
    rows = [
        r
        for r in json.loads((HERE / "real.json").read_text())
        if r["film"] == "charade"
    ]
    if len(sys.argv) > 1:
        rows = rows[: int(sys.argv[1])]
    times = {"suba": [], "lapse": []}
    with tempfile.TemporaryDirectory() as tmp:
        for r in rows:
            src = B.MEDIA / r["file"]
            out = Path(tmp) / "out.srt"
            for name, cmd in (
                ("suba", [sys.executable, str(B.ROOT / "main.py"), str(src), str(VIDEO),
                          "-o", str(out), "--no-cache"]),
                ("lapse", [LAPSE, str(VIDEO), str(src), "--output", str(out), "--no-backup",
                           "--no-sidecar", "--no-cache", "--no-embedded"]),
            ):  # fmt: skip
                out.unlink(missing_ok=True)
                code, secs, _ = B.run(cmd)
                times[name].append(secs)
                print(f"{r['file']:36s} {name:6s} {secs:5.1f} s", flush=True)
    print()
    for name, t in times.items():
        print(
            f"{name:6s} median {statistics.median(t):5.1f} s  (fastest {min(t):.1f}, slowest {max(t):.1f}, {len(t)} files)"
        )


if __name__ == "__main__":
    main()
