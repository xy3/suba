#!/usr/bin/env python3
"""Download real subtitles from OpenSubtitles for the benchmark films.

Every subtitle uploaded for each film, in each language we have an official
track for (the official track is what the results are checked against).
The files go to bench/media/real/, which is not committed; the list of what
was downloaded goes to bench/real_manifest.json, which is.

Needs an OpenSubtitles API key and account, read from
~/.config/suba-bench/opensubtitles.key and opensubtitles.login (two lines:
user name, password).

    python bench/real_fetch.py
"""

import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
MEDIA = HERE / "media"
OUT = MEDIA / "real"
MANIFEST = HERE / "real_manifest.json"
CFG = Path.home() / ".config" / "suba-bench"
AGENT = "suba-bench v1.0"

# film: IMDb number, and the OpenSubtitles languages we can check, each
# with the official track it is checked against.
FILMS = {
    "charade": (
        56923,
        {"en": "en", "es": "es", "fr": "fr", "pt-BR": "pt", "pt-PT": "pt"},
    ),
    "tos": (
        2285752,
        {
            "en": "en",
            "de": "de",
            "es": "es",
            "fr": "fr",
            "it": "it",
            "nl": "nl",
            "ru": "ru",
            "ja": "ja",
            "zh-CN": "zh",
        },
    ),
    "sita": (1172203, {"pt-BR": "pt", "pt-PT": "pt"}),
}


def request(base, path, key, token=None, body=None):
    headers = {"Api-Key": key, "User-Agent": AGENT, "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    for attempt in range(5):
        try:
            req = urllib.request.Request(f"https://{base}/api/v1/{path}", data, headers)
            with urllib.request.urlopen(req, timeout=60) as r:
                time.sleep(0.25)  # the API allows 5 requests a second
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 4:
                raise
            time.sleep(2 + attempt * 2)


def main():
    key = (CFG / "opensubtitles.key").read_text().strip()
    user, password = (CFG / "opensubtitles.login").read_text().splitlines()[:2]
    login = request(
        "api.opensubtitles.com",
        "login",
        key,
        body={"username": user, "password": password},
    )
    token, base = login["token"], login["base_url"]

    manifest = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else []
    have = {m["file_id"] for m in manifest}
    for film, (imdb, langs) in FILMS.items():
        (OUT / film).mkdir(parents=True, exist_ok=True)
        page, found = 1, []
        while True:
            q = urllib.parse.urlencode(
                {
                    "imdb_id": imdb,
                    "languages": ",".join(sorted(langs)),
                    "page": page,
                }
            )
            d = request(base, f"subtitles?{q}", key, token)
            found += d["data"]
            if page >= d["total_pages"]:
                break
            page += 1
        print(f"{film}: {len(found)} subtitles")
        for s in found:
            a = s["attributes"]
            if a["feature_details"].get("imdb_id") != imdb:
                continue
            for f in a["files"]:
                if f["file_id"] in have:
                    continue
                path = OUT / film / f"{a['language']}-{f['file_id']}.srt"
                link = request(base, "download", key, token, {"file_id": f["file_id"]})
                req = urllib.request.Request(
                    link["link"], headers={"User-Agent": AGENT}
                )
                with urllib.request.urlopen(req, timeout=60) as r:
                    path.write_bytes(r.read())
                manifest.append(
                    {
                        "film": film,
                        "file_id": f["file_id"],
                        "subtitle_id": s["id"],
                        "language": a["language"],
                        "official": langs[a["language"]],
                        "file": str(path.relative_to(MEDIA)),
                        "release": a.get("release", ""),
                        "fps": a.get("fps"),
                        "downloads": a.get("download_count"),
                        "hearing_impaired": a.get("hearing_impaired"),
                        "foreign_parts_only": a.get("foreign_parts_only"),
                        "machine_translated": a.get("machine_translated"),
                        "ai_translated": a.get("ai_translated"),
                        "parts": len(a["files"]),
                    }
                )
                have.add(f["file_id"])
                print(f"  {path.name}  {a.get('release', '')[:60]}")
                MANIFEST.write_text(json.dumps(manifest, indent=1, ensure_ascii=False))
        MANIFEST.write_text(json.dumps(manifest, indent=1, ensure_ascii=False))
    print(f"{len(manifest)} files; {link.get('remaining', '?')} downloads left today")


if __name__ == "__main__":
    main()
