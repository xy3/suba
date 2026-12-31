# suba

[![PyPI](https://img.shields.io/pypi/v/suba)](https://pypi.org/project/suba/) [![Tests](https://github.com/xy3/suba/actions/workflows/test.yml/badge.svg)](https://github.com/xy3/suba/actions/workflows/test.yml) [![License](https://img.shields.io/github/license/xy3/suba)](LICENSE)

> Fix subtitle sync with Whisper, because `h` and `g` are for cowards.

---

You downloaded subtitles. The first line pops up during the studio logo. By the third act, characters are reacting to things that haven't happened yet. You've spent 20 minutes in VLC tapping keys and you're 90% sure you made it worse.

Usually that's because the subtitles were made for a different release of the film. Suba listens to your video, works out when people are talking, and moves the subtitles to match, including the awkward cases where no single shift fixes the whole film:

- late by a few seconds, or by a few minutes
- timed for a European DVD that runs at a different speed
- made for a different cut, with a scene removed or added
- timed from a TV recording with the ad breaks in
- slowly drifting, or right in some stretches and off in others

It works in any language, from when people speak. When that leaves any doubt and the subtitles are in the language being spoken, Whisper checks the words as well. When suba can't work a file out, it leaves it alone and tells you why.

**🌟 Star this repository if you find it helpful!**


![suba fixing German subtitles that drift against an English film](https://raw.githubusercontent.com/xy3/suba/main/docs/demo.gif)

On 49 real subtitle downloads from OpenSubtitles, suba got more lines right than
ffsubsync or alass, and more than the other sync tools I tried ([details](#how-it-compares)). The difference is in
files like this one, which drift by under a second over the film:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/xy3/suba/main/docs/drift-dark.svg">
  <img alt="A real English subtitle download for Charade that drifts 0.9 s over the film, synced by three tools. ffsubsync and alass each apply one offset, so their lines go from about 0.2 s early at the start to 0.8 s late at the end; 82% and 71% of lines land within half a second. suba follows the drift and stays flat, with 98% of lines within half a second." src="https://raw.githubusercontent.com/xy3/suba/main/docs/drift-light.svg">
</picture>

## Install

You need `ffmpeg` and [`uv`](https://docs.astral.sh/uv/). Then:

```bash
uv tool install suba --with openai-whisper
```

Or with pip:

```bash
pip install suba openai-whisper
```

Whisper is optional. Without it (`pip install suba`, no PyTorch), suba aligns
every subtitle on speech timing alone; with it, same-language subtitles also
get checked word by word.

Or with Docker (ffmpeg and Whisper included). This fixes every subtitle in a
library in place:

```bash
docker run --rm -v /media/movies:/media -v suba-cache:/cache \
  ghcr.io/xy3/suba batch /media
```

Image: [`ghcr.io/xy3/suba`](https://github.com/xy3/suba/pkgs/container/suba).
More in [Docker](#docker) and [Bazarr in Docker](#bazarr-in-docker).

## Use

```bash
suba subs.srt movie.mkv -o fixed.srt
```

```bash
suba <subtitles> <video> -o <output.srt|vtt|ass>
```

| Flag | What |
|------|------|
| `-o`, `--output` | Write corrected SRT/VTT/ASS |
| `-m`, `--model` | Whisper model (`base`, `small`, `medium`, `large`) |
| `-d`, `--duration` | Audio seconds to transcribe for text matching (default 60) |
| `--track` | When the subtitles are inside a video: which subtitle track, by number or language (default: the first, or one in `--sub-lang`) |
| `--reference-track` | Line up with a subtitle track inside the video instead of its audio (number, language or `auto`) |
| `-t`, `--start` | Manual start time in seconds, for text matching |
| `--threshold` | Minimum similarity to accept a match |
| `-A`, `--audio-lang` | Language spoken in the video (`en`, `english`, `eng`) |
| `-S`, `--sub-lang` | Language of the subtitle file (`it`, `italian`, `ita`) |
| `--align` | Force a strategy: `auto`, `text`, `translate`, `timing` |
| `--max-shift` | Largest offset to search for (default 300 s; if nothing fits, suba looks once more, up to an hour away) |
| `--min-peak-ratio` | How clearly the winning offset must beat the runner-up (default 1.4) |
| `--no-refine` | Skip the final sharpening against the film's voice track, and the drift and uneven-timing correction that comes with it |
| `--no-rescale` | Don't test for PAL/NTSC frame-rate conversions, only a shift |
| `--min-coverage` | Reject subtitles reaching less than this much of the runtime (default 0.7) |
| `--no-cuts` | Use one offset for the whole file; don't look for scenes cut from this release |
| `--ffmpeg-timeout` | Stop ffmpeg if it produces no audio for this many seconds, and carry on with what it read (default 120) |
| `--jobs` | Processes decoding the audio at once (default: your cores, up to 8; on a spinning hard disk 1 may be faster) |
| `--no-pyav` | Decode the audio with the ffmpeg command line even when PyAV is installed |
| `--no-cache` | Neither use nor keep what suba heard in this film (it keeps about 200 KB per film, up to 512 MB, so running suba again on the same film takes seconds) |

For a whole folder, see [A whole library](#a-whole-library).

## Subtitles inside a video, and .ass

suba reads subtitle tracks inside an `.mkv` or `.mp4`, and `.ass`/`.ssa` files.

```bash
suba movie.1080p.mkv movie.2160p.mkv -o fixed.srt         # the first subtitle track inside the 1080p file, synced to the 2160p one
suba movie.1080p.mkv movie.2160p.mkv --track fre -o fixed.srt   # the French one
suba subs.ass movie.mkv -o fixed.ass                      # styles, fonts and signs are kept
```

An `.ass` file comes back exactly as it was, only the times of its lines changed: styles, fonts, positioned signs and
karaoke are left alone, and signs move with the speech around them. Written as `.srt` instead, only the speech is kept.

## Lining up with another subtitle

Got a subtitle that is right, in any language, and one that is not? Line the second up with the first. Nothing is
decoded, so it takes about a second:

```bash
suba broken.fr.srt right.en.srt -o fixed.fr.srt
suba broken.fr.srt movie.mkv --reference-track eng -o fixed.fr.srt   # the English track inside the video
```

It finds shifts, PAL speed, scenes cut, ad breaks and two discs in one file, the same way it does against the audio.

Charade's official French, Portuguese and Spanish tracks, broken in known ways and lined up with the official English
one (fixed = 95% of lines within 1 s of the official timing; [details](bench/reference.md)):

| Broken in this way (3 files each) | suba | ffsubsync | alass |
|---|:---:|:---:|:---:|
| One offset: +37.3 s | **3** | **3** | **3** |
| One offset: 12.5 s early | **3** | **3** | **3** |
| PAL speed (25 / 23.976 fps) and +5 s | **3** | **3** | **3** |
| A scene cut: +7.3 s, then +90 s from 30:00 | **3** | 0 | **3** |
| Recut: +7.3 s, then +37.3 s from 60:00 | **3** | 0 | **3** |
| Four TV ad breaks, +7.3 s | **3** | 0 | 2 |
| Two discs' subtitles in one file | **3** | 0 | 0 |

Median run time: suba 0.7 s, ffsubsync 3.5 s, alass 3.0 s.

## Different languages

English movie, Italian subtitles? Tell it so:

```bash
suba movie.ita.srt movie.mkv -A en -S it -o fixed.srt
```

You usually don't have to. Suba reads the language off the filename
(`movie.ita.srt`), falls back to sniffing the subtitle text itself, and asks
Whisper what the audio is. The flags are there for when it guesses wrong.

Depending on the pair, it picks one of three strategies:

| Audio | Subtitles | Strategy | How |
|-------|-----------|----------|-----|
| en | en | `text` | Transcribe and compare the words |
| it | en | `translate` | Whisper translates the audio to English, then compare the words |
| en | it | `timing` | Compare *when* people speak, ignoring what they say |

The awkward case is the third one, because Whisper only translates **into**
English — it can't produce Italian to match against. So suba stops reading and
starts listening to the rhythm: it measures the energy of the waveform to find
every stretch where somebody is talking, marks every stretch where a subtitle is
on screen, and slides one over the other until the talking lines up with the
talking *and* the silence lines up with the silence. Dialogue has a fingerprint,
and translation doesn't change it.

Three things worth knowing about timing mode:

- **It reads the whole film**, not a sample. A five-minute window is enough for
  clean audio, but a scored feature film needs everything: the pauses that carry
  the signal are rarer and noisier, and a short window reads as noise. On a
  3h53m movie that costs about 30 seconds end to end, most of it ffmpeg.
- **It would rather say nothing than lie.** A correct alignment beats every
  other candidate offset by a wide margin — measured at 5-8x on real films,
  against 1.01x for a subtitle file belonging to a different film. When the best
  offset only edges out the runner-up, suba refuses instead of handing you a
  confidently wrong answer. `--min-peak-ratio` is the control that matters here;
  `--threshold` barely discriminates in this mode.
- **It's fast**, because it never transcribes. Pass both languages and Whisper
  is skipped entirely.

## Subtitles that drift

Some subtitles don't just start late — they run at the wrong *speed*. A track
ripped from a PAL disc is timed for 25 fps, and against a 23.976 fps video it
gains about four seconds every hundred. It starts nearly right and ends minutes
out, and no single offset can fix it.

Suba tests the standard conversions alongside the plain shift and reports one if
it fits better:

```
matched on speech modulation
frame-rate conversion detected: 25 → 23.976 fps (PAL)
SYNC OFFSET: +1.200 s
```

That's a real Italian track against a 2h30m film. Before: 33% of its lines
landed within a second of the right moment, and the worst were fifteen seconds
out. After: 99.6%, with the worst at 0.4s. Pass `--no-rescale` to only ever
shift.

Real downloads also drift in smaller ways. A file timed by hand, or against a
slightly different encode, can gain a second over the film, or sit half a
second early for one reel and right for the next. No single offset fits those
either. So once suba has its offset, it checks the film again in stretches of a
few minutes each. A steady drift is folded into the speed; a file that wanders
gets a small correction per stretch:

```
  uneven timing: some stretches sit up to 0.68 s off the rest; each stretch of the film gets its own offset
  SYNC OFFSET: +8.120 s   (+8120 ms)
```

It only does this when several stretches clearly agree on it; one odd stretch,
like the end credits, isn't enough. 8 of the 49 real downloads in the
benchmark drift or wander like this.

## Half a subtitle file is not a subtitle file

Subtitle sites still carry tracks split across two discs, and a `CD1` file looks
exactly like a normal one until you notice its last line lands 90 minutes into a
four-hour film. Suba can align that perfectly well — on the half it has — and
hand you a file that dies at the intermission.

So it checks first and refuses:

```
error: these subtitles run out at 01:39:38.435, only 43% of the 03:53:15.014 film.
       That is usually one disc of a multi-disc rip. Syncing cannot fill in the
       missing part — find a complete file, or pass --min-coverage 0 to align
       the part that is there anyway.
```

The check runs before any audio is read, so it costs nothing. Ending at 90% is
normal — that's end credits — and only gets a passing mention.

Both discs pasted into one file is fine, though. Each disc's subtitles count
from its own start, so halfway through the times start over; suba notices,
lines the second disc up after the first, and finds the exact join like any
other cut.

## Recut releases

A show re-released for streaming loses a scene to music rights; a director's cut
gains one. Subtitles timed for the other release are right up to that point and
wrong after it, and no single offset fixes both halves.

So suba checks the whole film for a point where the offset jumps, and shifts
each side on its own:

```
  cut found at 01:00:04.565: +7.070 s before it, +37.001 s after it
  The video was cut differently from these subtitles: 1 cut, each part
  shifted on its own (the offset above is the first part's).
  If that looks wrong, --no-cuts uses one offset for the whole file.
```

A cut only counts if each side, aligned by itself, clearly lands on its own
offset; otherwise another film's subtitles could pass as a "recut" made of
lucky pieces. If part of the film clearly wants a different offset but no clean
cut explains it, suba refuses. Lines
for footage the video doesn't have are dropped, and suba says how many.
`--no-cuts` forces a single offset. A jump of less
than a second is not treated as a cut; that's handled as uneven timing (see
[Subtitles that drift](#subtitles-that-drift)).

One cut is the easy case. Two are harder: of 56 test files with two cuts, suba
fixed 28, refused 6 and saved 22 with some lines still out of sync
([bench/timing.md](bench/timing.md)). If your release has several cuts, check a
few lines near the end.

## TV recordings and ad breaks

Record an episode from TV and the adverts stay in; subtitles made for the
show don't have them, so every break pushes the rest of the episode later.
Subtitles captured from a broadcast have the opposite problem on the clean
release. With four or five breaks, no one offset fits even half the file, so
there is nothing for an ordinary sync to find.

When that happens, suba lines the film up ten minutes at a time, then places
every cut together, preferring the pauses between scenes, where breaks go:

```
  no one offset fits; aligned a few minutes at a time on speech modulation
  cut found at 00:15:02.381: +7.340 s before it, +157.520 s after it
  cut found at 00:35:09.487: +157.520 s before it, +337.420 s after it
  cut found at 00:56:38.283: +337.420 s before it, +487.410 s after it
  cut found at 01:15:12.002: +487.410 s before it, +667.370 s after it
```

The offsets can add up past `--max-shift`; only each jump has to fit in it.
Every part still has to line up on its own, which is what keeps another film's
subtitles out: 15 of 15 such pairings were refused, including two on a
recording with adverts. Adverts are often talk, though, so a few lines next to
a break can land on the wrong side of it (99.4% of lines were right on the
benchmark's TV recordings).

A recording can also start early: the match before the film overran, and the
film begins 25 minutes in. When nothing fits within five minutes, suba searches
once more, up to an hour either way, for a single offset:

```
Nothing fits within 300 s. Searching up to 60 minutes either way, in case the recording started early …
  SYNC OFFSET: -1499.920 s   (-1499920 ms)
```

## Finding the talking

Timing alignment lives or dies on knowing which parts of the audio are speech,
and there are two ways to guess, neither of which wins everywhere:

- **Loudness** in the speech band. Near-perfect on clean audio with real silence
  between lines.
- **Modulation** — how much the speech-band energy wobbles around its own local
  average. Speech pulses at the syllable rate; an orchestra doesn't.

On a scored action film, loudness is worse than useless: the loudest frames are
music and effects, so the mask tracks the score and *anti*-correlates with the
dialogue. Measured on one, every candidate offset scored negative — there was no
alignment to find at all. Modulation took the same film from -0.09 to +0.52.

But modulation smooths, and smoothing costs precision: on clean audio loudness
scores 0.996 where modulation manages 0.69. So suba computes both, and picks
whichever correlates better against your subtitles. It says which one won.

Both detectors are coarse: they place speech to within a few
tenths of a second, not a few hundredths. So once suba has its answer — from
text or from timing — it takes one last step with a sharp detector: the
[WebRTC voice detector](https://github.com/wiseman/py-webrtcvad), the one
ffsubsync uses, run over the whole film. It may only move the answer by up to
two seconds:

```
  matched on speech modulation (40% of frames look like speech)
  sharpened on voice activity: +7.550 s → +7.400 s
```

The order matters. Searching a film with a sharp voice detector alone is what
fails under a loud score — it starts hearing the orchestra. Used only to nudge
an answer already found, it brings the precision without the risk. Over the
whole film it also settles which frame-rate conversion fits, where five
minutes of dialogue can't tell 25→24 fps from 25→23.976 fps. Pass
`--no-refine` to skip it.

## How it compares

### Real downloads

85 subtitles people uploaded to OpenSubtitles for three films with official
subtitle tracks. 49 of them could be checked line by line against the official
track; the rest were other translations, duplicates, or one disc of two. Each
tool ran with its default settings:

| Real subtitles | suba | ffsubsync | alass | lapse |
|---|:---:|:---:|:---:|:---:|
| Off by one offset (18): fixed | **18** | 17 | 17 | 17 |
| Drifting or uneven (8): lines landing right | **94%** | 68% | 76% | 91% |
| Already in sync (23): left alone | **23** | 22 | 8 | 22 |
| Median time, Charade (2 h) | **8 s** | 64 s | 59 s | 11 s |

A file counts as fixed when its lines land within half a second as well as its
own timing allows. The drifting and uneven files are where the tools differ:
suba got the most lines right on 6 of the 8. lapse did better on one, a real
recut where the timing changes gradually over eight minutes (93% against
suba's 81%), and both refused one whose timing is too uneven to fix. Every
file, with its release name and each tool's score, is in
[bench/real.md](bench/real.md).

On Charade, suba is the faster of the two: 8 s against lapse's 11 s, timed one after the other on the same files ([bench/speed.py](bench/speed.py)). ffsubsync and alass were timed in an earlier run. suba reads the speech timing of the whole film first, and only turns to Whisper when that leaves any doubt: on 47 of the 49 files it didn't, which took the median from 36 s down to 9 s.

### Broken on purpose

Real downloads have few recuts or TV recordings, so for those the official
tracks were broken in known ways.

Four tools, each with its default settings:
[ffsubsync](https://github.com/smacke/ffsubsync), the established one, and a
good one; [alass](https://github.com/kaegi/alass), the other one people reach
for; [lapse](https://github.com/Schwponaco-org/lapse), the newest; and suba.
They were run on [Tears of Steel](https://mango.blender.org/) (12 min, official
subtitles in many languages) and two features:
[Charade](https://commons.wikimedia.org/wiki/File:Charade_(1963).webm) (1963,
public domain, volunteer tracks timed to that exact file) and
[Sita Sings the Blues](https://archive.org/details/Sita_Sings_the_Blues) (2008,
CC-BY-SA, a musical whose dialogue is mostly 1920s jazz recordings). Every
track was broken in a known way, so the right answer is exact. A case counts as
fixed when at least 99% of lines land within half a second of the official
timing. The ad-break and two-disc cases are built the same way:
Charade's soundtrack with four breaks of Tears of Steel and Sita Sings the
Blues spliced in, and its track cut and pasted as two discs would be.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/xy3/suba/main/docs/compare-dark.svg">
  <img alt="Ordinary shifts and PAL drift, 8 languages (16): suba 16, ffsubsync 16, alass 4, lapse 16; Off by a minute or more (9): suba 9, ffsubsync 0, alass 4, lapse 9; Music as loud as the dialogue, or louder (4): suba 4, ffsubsync 2, alass 0, lapse 4; Scenes cut from the video, one or two (8): suba 8, ffsubsync 0, alass 2, lapse 4, refused 3; Four TV ad breaks, recorded or broadcast (4): suba 4, ffsubsync 0, alass 1, lapse 0, refused 4; Two discs&#x27; subtitles in one file (1): suba 1, ffsubsync 0, alass 0, lapse 1; Another film&#x27;s subtitles (5): suba refused 5, ffsubsync wrong file ×5, alass wrong file ×3 couldn&#x27;t read 2, lapse refused 5; Half a subtitle file, &quot;CD1&quot; (1): suba refused file incomplete, ffsubsync synced half no warning, alass wrong file, lapse refused not sure; Median time, 12-minute short: suba 2 s, ffsubsync 7 s, alass 5 s, lapse 2 s; Median time, 2-hour feature: suba 10 s, ffsubsync 68 s, alass 62 s, lapse 10 s" src="https://raw.githubusercontent.com/xy3/suba/main/docs/compare-light.svg">
</picture>

<details>
<summary>The same table as text</summary>

| Case | suba | ffsubsync | alass | lapse |
|------|:---:|:---:|:---:|:---:|
| Ordinary shifts and PAL drift, 8 languages (16) | 16 | 16 | 4 | 16 |
| Off by a minute or more (9) | 9 | 0 | 4 | 9 |
| Music as loud as the dialogue, or louder (4) | 4 | 2 | 0 | 4 |
| Scenes cut from the video, one or two (8) | 8 | 0 | 2 | 4, refused 3 |
| Four TV ad breaks, recorded or broadcast (4) | 4 | 0 | 1 | 0, refused 4 |
| Two discs' subtitles in one file (1) | 1 | 0 | 0 | 1 |
| Another film's subtitles (5) | refused 5 | wrong file ×5 | wrong file ×3, couldn't read 2 | refused 5 |
| Half a subtitle file, "CD1" (1) | refused, file incomplete | synced half, no warning | wrong file | refused, not sure |
| Median time, 12-minute short | 2 s | 7 s | 5 s | 2 s |
| Median time, 2-hour feature | 10 s | 68 s | 62 s | 10 s |

</details>

In the two time rows, blue is within a quarter of the fastest tool, orange up to 2.5 times slower and red slower than that; the fastest is in bold. These times come from one sitting on a quiet machine, with every tool run on every case.
suba's 2-hour time was measured again for 0.8.5. These are the hard cases (cuts,
ad breaks, drift), so they take a little longer than the real downloads above.

Every case, line by line, is in [bench/others.md](bench/others.md). Reading it
honestly:

- **lapse is the closest.** It matched suba on every ordinary, long and loud
  case and refused every wrong subtitle. On speed the two are level here: about 10 s each
  on a feature film, and 2 s each on the short one. Charade's own Spanish track is unevenly timed, about 0.7 s early for the
  first hour, right for the next half hour, and 0.45 s early after that
  (aligning each part on its own confirms it; the English and French tracks,
  split the same way, agree within 0.15 s). Both lapse and suba now follow the
  audio there, so the track can't serve as the right answer: its four cases
  are left out of the table, and its uploads out of the real-download test. Where suba
  pulls ahead is cuts. On the short film lapse wasn't sure about the recuts and
  left all three alone, which is safe but not a fix. With four ad breaks it
  found the right offsets in three of the four files, but wasn't sure enough
  to write any of them; suba fixed all four. It
  also left the half subtitle file alone because it wasn't sure, not because it
  noticed half was missing. lapse is better with very few lines, though: given
  80 lines spread across Charade (as with forced or "signs and songs"
  subtitles), lapse synced them and suba refused; both refused 40. Off the
  table, both handled a crowd talking under the dialogue and subtitles for the
  deaf and hard of hearing, with sounds like [door slams], equally well.
- **ffsubsync** ties on ordinary cases. It fails every offset of a minute or
  more (raising `--max-offset-seconds` to 300 didn't change that), follows the
  music under the loudest score and lands 39 s out, and always writes a file,
  even for another film's subtitles. Given half a subtitle file, it syncs the
  half that's there without a word about the rest, and the subtitles stop
  mid-film. suba refuses and says the file is incomplete (`--min-coverage 0`
  aligns the half anyway).
- **alass** handles Charade's English and French tracks, but lands about 40 s
  out on every Tears of Steel track. That looked like a setup mistake, so it
  was rerun with `--no-split`, and landed about two minutes out instead. If
  there's a setting that fixes it, open an issue and the table will change.

Off the table: when a TV recording starts 25 or 40 minutes before the film,
suba fixed all four cases and lapse, which searches 15 minutes either way,
refused them (see [bench/others.md](bench/others.md)).

Reproduce them with `bench/fetch.sh && python bench/run.py` and
`bench/fetch_features.sh && python bench/features.py`, then
`ALASS=path/to/alass LAPSE=path/to/lapse python bench/others.py` for alass,
lapse, the recut, ad-break and early-recording cases. The real downloads need
an OpenSubtitles account: `python bench/real_fetch.py`, then
`python bench/real.py`.

## A whole library

```bash
suba batch /media/movies
```

Finds every subtitle file sitting next to its video (`Film (2016).en.srt` beside
`Film (2016).mkv`, the way Jellyfin, Plex and Kodi name them), syncs each one in
place, and keeps the original as `Film (2016).en.srt.unsynced`. Files that
already have a backup are skipped unless the subtitle has been replaced since, so
running it again — from cron, say — only touches what's new. A file suba isn't sure about is left exactly as it was, and skipped after that until the subtitle, the video, your options or suba itself change (`--retry` tries it anyway).
`--dry-run` lists the pairs; `--lang fr,de` syncs only subtitles in those languages (read from the file name), `--exclude-lang en` leaves some alone. `--every 24` keeps suba running and looks again every 24 hours, so a container can stay up and fix new subtitles as they arrive. Any other flag is passed through to suba.

## Docker

```bash
docker run --rm -v /media/movies:/media -v suba-cache:/cache \
  ghcr.io/xy3/suba batch /media
```

ffmpeg, Whisper and a CPU-only PyTorch are inside. The cache volume keeps
Whisper's model between runs.

On Unraid, search Community Applications for suba.

<p align="center"><img alt="suba in Unraid Community Applications: Apps, search for suba, Install. It mounts your media folder read-write and runs batch /media --every 24." src="https://raw.githubusercontent.com/xy3/suba/main/docs/unraid.svg" width="720"></p>

## Bazarr

Bazarr can run suba on every subtitle it downloads. In *Settings → Subtitles →
Custom Post-Processing*, set the command to:

```
suba "{{subtitles}}" "{{episode}}" -A {{episode_language_code2}} -S {{subtitles_language_code2}} -o "{{subtitles}}"
```

Turn off Bazarr's own sync (it runs ffsubsync first) so suba starts from the
downloaded file. When suba refuses, the subtitle is left untouched.

### Bazarr in Docker

Bazarr's container doesn't include suba, but it's a one-line addition. The
[linuxserver.io image](https://docs.linuxserver.io/images/docker-bazarr/)
already has everything suba needs (Python, numpy, ffmpeg and the voice
detector, since ffsubsync uses them too), so add to its `environment:`

```yaml
- DOCKER_MODS=linuxserver/mods:universal-package-install
- INSTALL_PIP_PACKAGES=suba
```

and restart. suba is installed at every start, and the post-processing command
above works as-is.

Inside the container, suba runs without Whisper: it aligns on speech timing,
which needs no transcription. On the benchmark that gives the same results —
every same-language case fixed at the same precision, every wrong-film
subtitle refused. Whisper adds a second check on the words; it needs PyTorch,
which is too heavy for that image.

## How it works

- Reads when people speak across the whole film and lines the subtitles up against it; when one offset stands well clear of every other, that settles it and Whisper isn't needed
- If that leaves any doubt, finds the densest 60 seconds of subtitles (more lines = more talking, probably)
- Extracts that audio with ffmpeg
- Transcribes it with Whisper
- Matches every distinctive subtitle line against what Whisper heard, and only trusts an offset that at least three lines agree on — under a plain shift or a PAL/NTSC speed conversion
- Checks the whole film's voice track for points where the offset jumps (a recut, or ad breaks), sharpens each offset against it, and follows a slow drift or uneven timing stretch by stretch
- Shifts (and if needed rescales) every timestamp and writes a fixed SRT
- Leaves lines that are only a sound, like `[door slams]`, out of the matching, and moves them with the rest
- Given a subtitle instead of a video to line up with, compares when each one is talking and skips all of the above
- Keeps what it heard in each film (about 200 KB), so running it again on that film takes seconds

When the subtitles aren't in the language being spoken, the middle steps change
— see [Different languages](#different-languages) — but the last one doesn't.
Your subtitle text is never rewritten, only re-timed.


## Development note

Much of suba's recent development — the cross-language alignment, the
benchmark and the library mode — was done with the help of an AI coding
agent, reviewed and released by the maintainer.

## FAQ

### Why are my subtitles out of sync with my video?

Almost always because they were made for a different release of the film: another cut, another frame rate (a PAL DVD runs about 4% fast), a TV recording with ad breaks in, or a version with a scene added or removed. The words are right; the timing belongs to some other file. suba listens to your video, works out when people are talking and moves the subtitles to match.

### How do I fix subtitles that start in sync and drift later?

Run `suba subs.srt movie.mkv -o fixed.srt`. suba tests for PAL/NTSC speed conversions and follows slow drift or uneven timing stretch by stretch, so lines at the end land as well as lines at the start. See [Subtitles that drift](#subtitles-that-drift).

### How do I fix subtitles when scenes were cut, or the video has ad breaks?

The same command. suba looks for the points where the offset jumps and gives each stretch its own offset. See [Recut releases](#recut-releases) and [TV recordings and ad breaks](#tv-recordings-and-ad-breaks).

### Can I sync subtitles in a different language from the one spoken?

Yes. It works from when people speak, not from what they say, so French subtitles on an English film work. See [Different languages](#different-languages).

### How do I fix every subtitle in a Jellyfin, Plex or Kodi library at once?

`suba batch /media/movies` finds each subtitle next to its video, syncs it in place and keeps the original as `*.unsynced`. There is a [Docker image](#docker) and a [Bazarr](#bazarr) setup. Use `--lang` and `--exclude-lang` to pick languages.

### Does it work with .ass files or subtitles inside an .mkv?

Yes. `.ass` files come back with their styles, fonts and signs untouched, and only the line times change. Subtitle tracks inside a video can be read, and a track or another subtitle file can be the thing you line up with. See [Subtitles inside a video, and .ass](#subtitles-inside-a-video-and-ass).

### What if I give it the wrong subtitles?

suba refuses and leaves the file alone: another film's subtitles, or half of a two-disc pair, are reported instead of being "synced" into a mess. Every file it does change is backed up first in batch mode.

### How is it different from ffsubsync or alass?

ffsubsync and alass apply one offset (and a speed change) to the whole file. suba also handles cuts, ad breaks, drift and two discs in one file, and refuses wrong subtitles. The measured comparison, with every file and the scripts to rerun it, is in [How it compares](#how-it-compares); it also says where other tools are faster or better.

### Do I need a GPU or Whisper?

No. Without Whisper (`pip install suba`) it aligns on speech timing alone, which settles nearly every file. Whisper is used only when the timing leaves doubt, and only for subtitles in the language being spoken.
