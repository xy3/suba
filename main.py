#!/usr/bin/env python3
"""suba — Detect subtitle sync offset using Whisper transcription."""

import argparse
import atexit
import contextlib
import difflib
import functools
import hashlib
import importlib.util
import io
import json
import multiprocessing
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import wave
from pathlib import Path

# numpy's OpenBLAS splits even tiny products over every core, and on a busy
# machine with many of them the threads mostly wait for each other: a 2 ms step
# took seconds.  Set before numpy is first imported; worker processes inherit it.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

# Importing Whisper loads torch, which takes a second or two, and most runs
# never transcribe: it is only imported once it is needed.  Timing alignment
# works without it; load_whisper() explains.
HAVE_WHISPER = importlib.util.find_spec("whisper") is not None


def _whisper():
    import whisper

    return whisper


try:
    import webrtcvad  # the voice detector ffsubsync uses; sharpens the final offset
except ImportError:
    webrtcvad = None


def load_whisper(model_name: str):
    """Load a Whisper model, or exit with install instructions."""
    if not HAVE_WHISPER:
        sys.exit(
            "This alignment needs openai-whisper, which is not installed.\n"
            "Install it:  pip install openai-whisper\n"
            "(Or drop --align, or use --align timing: it never transcribes.)"
        )
    return _whisper().load_model(model_name)


def ts_to_seconds(ts: str) -> float:
    """Parse SRT/VTT timestamp (HH:MM:SS,mmm or HH:MM:SS.mmm) to float seconds."""
    h, m, rest = 0, 0, ts
    parts = ts.split(":")
    if len(parts) == 3:
        h, m, rest = parts
    elif len(parts) == 2:
        m, rest = parts
    s, ms = (
        rest.replace(",", ".").split(".")
        if ("." in rest or "," in rest)
        else (rest, "0")
    )
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000


def strip_tags(text: str) -> str:
    """Remove VTT/HTML-style tags like <c>, <v>, </c>, etc."""
    return re.sub(r"<[^>]+>", "", text)


def styled_text(e: dict, ext: str) -> str:
    """The entry's text as it goes into an .srt or .vtt file, formatting included.

    Back into the format it came from, the text is exactly what was read.  Into
    the other one, only the tags both know (italic, bold, underline) are kept."""
    if "_raw" not in e:
        return e["text"]
    came_from, raw = e["_raw"]
    if came_from == ext:
        return raw
    return re.sub(r"<(?!/?[ibu]>)[^>]+>", "", raw)


# A cue that is only a sound ("[door slams]", "(laughs)") is for deaf and
# hard-of-hearing viewers: nobody speaks there, so it is no use for lining up.
_OPEN, _CLOSE = "[(（【「", "])）】」"


def is_sound_cue(text: str) -> bool:
    """True if every line of the cue is a bracketed sound, not speech."""
    lines = [ln.strip() for ln in strip_tags(text).splitlines() if ln.strip()]
    if not lines:
        return False
    for ln in lines:
        k = _OPEN.find(ln[0])
        # A bracket left open ("[door slams") is still not speech.
        if k < 0 or (ln[-1] != _CLOSE[k] and _CLOSE[k] in ln):
            return False
    return True


def spoken_lines(entries: list[dict]) -> list[int]:
    """Indices of the cues someone says; all of them if few are left."""
    keep = [
        i
        for i, e in enumerate(entries)
        if not e.get("mute") and not is_sound_cue(e["text"])
    ]
    return (
        keep if len(keep) >= max(10, len(entries) // 2) else list(range(len(entries)))
    )


ASS_EXTS = {".ass", ".ssa"}


class AssSource:
    """An .ass/.ssa file as read, so it can be written back re-timed with every
    style, font and override intact."""

    def __init__(self, lines, fmt):
        self.lines = lines
        self.fmt = fmt  # column names of the [Events] Format line, lowercased
        self.start, self.end = fmt.index("start"), fmt.index("end")

    def split(self, line_no):
        body = self.lines[line_no].split(":", 1)[1].lstrip()
        return body.split(",", len(self.fmt) - 1)


def _ass_ts(text: str) -> float:
    h, m, sec = text.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + float(sec)


def _ass_text(raw: str) -> str:
    raw = re.sub(r"\{[^}]*\}", "", raw)
    return raw.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ").strip()


# Plenty of subtitles are not UTF-8.  Bytes that don't decode are carried through
# as they are and written back the same: only the times need to be understood.
KEEP_BYTES = "surrogateescape"


def parse_ass(path: str) -> list[dict]:
    """Read the Dialogue lines of an .ass/.ssa file.

    Each entry keeps `_ass`, (the file, its line number), for write_ass.
    """
    with open(path, encoding="utf-8-sig", errors=KEEP_BYTES) as f:
        lines = f.read().splitlines()
    fmt, src, entries, in_events = None, None, [], False
    for n, line in enumerate(lines):
        low = line.strip().lower()
        if low.startswith("["):
            in_events = low == "[events]"
            continue
        if not in_events:
            continue
        if low.startswith("format:") and fmt is None:
            fmt = [c.strip().lower() for c in line.split(":", 1)[1].split(",")]
            if "start" not in fmt or "end" not in fmt or "text" not in fmt:
                return []
            src = AssSource(lines, fmt)
        elif low.startswith("dialogue:") and src is not None:
            fields = src.split(n)
            if len(fields) < len(fmt):
                continue
            try:
                start, end = _ass_ts(fields[src.start]), _ass_ts(fields[src.end])
            except ValueError:
                continue
            raw = fields[fmt.index("text")]
            # A drawing or a styled sign has no speech, but it is timed like the
            # rest and has to move with it: kept, and left out of the matching.
            text = "" if "\\p1" in raw else _ass_text(raw)
            e = {"start": start, "end": end, "text": text, "_ass": (src, n)}
            if not text:
                e["mute"] = True
            entries.append(e)
    return entries


def seconds_to_ass_ts(t: float) -> str:
    cs = max(0, int(round(t * 100)))
    h, r = divmod(cs, 360000)
    m, r = divmod(r, 6000)
    return f"{h}:{m:02d}:{r // 100:02d}.{r % 100:02d}"


def write_ass(path: str, entries: list[dict]) -> None:
    """Write entries as .ass.  From an .ass input the file comes back with
    only its Dialogue times (and which lines are kept) changed."""
    ours = [e for e in entries if "_ass" in e]
    if not ours:  # from SRT or VTT: a plain file with one style
        with open(path, "w", encoding="utf-8", errors=KEEP_BYTES) as f:
            f.write(
                "[Script Info]\nScriptType: v4.00+\nPlayResX: 1920\nPlayResY: 1080\n\n"
                "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, "
                "SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, "
                "StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
                "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
                "Style: Default,Arial,64,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,"
                "0,0,0,0,100,100,0,0,1,3,1,2,40,40,40,1\n\n"
                "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, "
                "MarginV, Effect, Text\n"
            )
            for e in entries:
                text = e["text"].replace("\n", "\\N")
                f.write(
                    f"Dialogue: 0,{seconds_to_ass_ts(e['start'])},"
                    f"{seconds_to_ass_ts(e['end'])},Default,,0,0,0,,{text}\n"
                )
        return
    src = ours[0]["_ass"][0]
    first_dialogue = next(
        (
            n
            for n, ln in enumerate(src.lines)
            if ln.strip().lower().startswith("dialogue:")
        ),
        len(src.lines),
    )
    new = []
    for e in ours:
        _, n = e["_ass"]
        fields = src.split(n)
        fields[src.start] = seconds_to_ass_ts(e["start"])
        fields[src.end] = seconds_to_ass_ts(e["end"])
        head = src.lines[n].split(":", 1)[0]
        new.append(f"{head}: " + ",".join(fields))
    out = []
    for n, line in enumerate(src.lines):
        if line.strip().lower().startswith("dialogue:"):
            if n == first_dialogue:
                out.extend(new)
        else:
            out.append(line)
    with open(path, "w", encoding="utf-8", errors=KEEP_BYTES) as f:
        f.write("\n".join(out) + "\n")


def parse_subtitle(path: str) -> list[dict]:
    """Parse an SRT, VTT or ASS file into [{'start', 'end', 'text'}]."""
    # A backup from `suba batch` is 'name.ass.unsynced': still an ASS file.
    name = path[: -len(BACKUP_SUFFIX)] if path.endswith(BACKUP_SUFFIX) else path
    if Path(name).suffix.lower() in ASS_EXTS:
        return parse_ass(path)
    return parse_srt_vtt(path)


def parse_srt_vtt(path: str) -> list[dict]:
    """Parse SRT or VTT file into [{'start': float, 'end': float, 'text': str}]."""
    with open(path, encoding="utf-8-sig", errors=KEEP_BYTES) as f:
        content = f.read()

    kind = ".vtt" if content.startswith("WEBVTT") else ".srt"
    entries = []

    def add_text(e, more):
        _, raw = e.get("_raw", (kind, e["text"]))
        raw = f"{raw}\n{more}".strip()
        e["text"] = strip_tags(raw).strip()
        if raw != e["text"]:
            e["_raw"] = (kind, raw)  # for write_subtitle; matching uses the plain text

    # Split on blank lines
    blocks = re.split(r"\n\s*\n", content.strip())

    for block in blocks:
        block = block.strip()
        if not block:
            continue
        lines = block.split("\n")

        # Find the line containing '-->'
        ts_idx = None
        for i, line in enumerate(lines):
            if "-->" in line:
                ts_idx = i
                break
        if ts_idx is None:
            # A blank line inside an .srt cue: the rest of its text.  In .vtt a
            # block without times is a note or a style.
            if kind == ".srt" and entries and not block.isdigit():
                add_text(entries[-1], block)
            continue

        ts_line = lines[ts_idx]
        m = re.match(r"([\d:,.-]+?)\s*-->\s*([\d:,.-]+)", ts_line)
        if not m:
            continue

        start = ts_to_seconds(m.group(1).strip())
        end = ts_to_seconds(m.group(2).strip())
        entries.append({"start": start, "end": end, "text": ""})
        add_text(entries[-1], "\n".join(lines[ts_idx + 1 :]).strip())

    return entries


def find_dialogue_region(entries: list[dict], duration: float) -> float:
    """Pick a start time in the video where subtitle density is highest."""
    if not entries:
        return 0.0

    t_min = entries[0]["start"]
    t_max = entries[-1]["end"]

    # A window longer than the dialogue itself has only one sensible position.
    if t_max - t_min <= duration:
        return t_min

    best_start = entries[0]["start"]
    best_count = 0
    step = 5.0

    t = t_min
    while t + duration <= t_max:
        count = sum(1 for e in entries if t <= e["start"] < t + duration)
        if count > best_count:
            best_count = count
            best_start = t
        t += step

    # If absolutely nothing found (sparse subtitles), fall back to 25% into the range
    if best_count == 0:
        best_start = t_min + (t_max - t_min) * 0.25

    return best_start


def media_duration(path: str) -> float | None:
    """Length of a media file in seconds, or None if ffprobe can't say."""
    if Path(path).suffix.lower() in SUB_EXTS:
        return None  # a reference subtitle file has no length of its own
    try:
        out = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=nw=1:nk=1",
                path,
            ],
            check=True,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=FFMPEG_STALL or None,
        ).stdout.strip()
        return float(out)
    except (
        subprocess.CalledProcessError,
        subprocess.TimeoutExpired,
        ValueError,
        OSError,
    ):
        return None


def wav_duration(path: str) -> float | None:
    """Length of the WAV we extracted, which may be shorter than we asked for."""
    try:
        with wave.open(path) as w:
            rate = w.getframerate()
            return w.getnframes() / rate if rate else None
    except (wave.Error, OSError, EOFError):  # missing, empty or truncated
        return None


# Seconds ffmpeg may go without producing audio before suba gives up on it
# (--ffmpeg-timeout).  0 waits forever.
FFMPEG_STALL = 120.0


class AudioStream:
    """ffmpeg decoding a video's audio to mono 16-bit PCM on a background thread.

    The samples are saved as a WAV at `wav_path` and, if `consume` is given,
    also handed to it as an iterator of byte chunks; its return value ends up
    in `.value`.

    Some files make ffmpeg spin near their very end: busy, but producing no
    more audio, forever (seen on DTS-HD and AC-3 tracks on Windows).  A
    watchdog stops it after FFMPEG_STALL seconds without new audio.  Whatever
    it decoded until then stays usable: the WAV is closed properly, and
    `.stalled` says it was cut short.
    """

    def __init__(self, cmd: list[str], wav_path: str, rate: int, consume=None):
        self.wav_path = wav_path
        self.rate = rate
        self.value = None
        self.error: Exception | None = None
        self.stalled = False
        self.bytes = 0
        self._consume = consume
        self._stall = FFMPEG_STALL
        self._last = time.monotonic()
        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._dog = threading.Thread(target=self._watch, daemon=True)
        self._dog.start()

    def _run(self):
        try:
            stream = self._proc.stdout
            with wave.open(self.wav_path, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(self.rate)

                def chunks():
                    while chunk := stream.read(1 << 16):
                        self._last = time.monotonic()
                        self.bytes += len(chunk)
                        w.writeframes(chunk)
                        yield chunk

                if self._consume is None:
                    for _ in chunks():
                        pass
                else:
                    self.value = self._consume(chunks())
        except Exception as e:  # reported by the caller, never a hang
            self.error = e
            self._proc.kill()

    def _watch(self):
        while True:
            try:
                self._proc.wait(timeout=1.0)
                return
            except subprocess.TimeoutExpired:
                pass
            if self._stall and time.monotonic() - self._last > self._stall:
                self.stalled = True
                self._proc.kill()
                return

    @property
    def seconds(self) -> float:
        return self.bytes / (2 * self.rate)

    def wait(self) -> bool:
        """Wait for the end of the audio; True if there is audio to use."""
        self._thread.join()
        self._proc.wait()
        self._dog.join()
        if self.stalled:
            print(
                f"warning: ffmpeg produced no audio for {self._stall:g} s, "
                f"{fmt_time(self.seconds)} into what it was asked to read; "
                "stopped it, and carrying on with what it read.",
                file=sys.stderr,
            )
        ok = self._proc.returncode == 0 or self.stalled
        return ok and self.error is None and self.bytes > 0

    def stop(self):
        if self._proc.poll() is None:
            self._proc.kill()
        self._proc.wait()
        self._thread.join()


def _cpus() -> int:
    try:
        return len(os.sched_getaffinity(0))  # respects Docker's CPU limits
    except AttributeError:
        return os.cpu_count() or 1


# ffmpeg decodes audio on one core, and on a feature film that is nearly all
# of suba's run time.  Several ffmpegs, each on its own stretch of the film,
# finish several times sooner (--jobs).
DECODE_JOBS = min(8, _cpus())
CHUNK_MIN = 300.0  # seconds of audio per ffmpeg, at least
USE_PYAV = True  # --no-pyav turns it off
_SPAWN = multiprocessing.get_context("spawn")  # fork is unsafe beside our threads
OVERLAP = 2.0  # each chunk starts this much early, to find exactly where it is
SLIP = 0.05  # how far from the asked-for time a seek may land, searched for


def _read_pcm(path: str):
    import numpy as np

    try:
        with wave.open(path) as w:
            return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    except (wave.Error, OSError, EOFError):
        return np.zeros(0, dtype=np.int16)


def _seek_error(tail, chunk, rate: int) -> int:
    """Samples by which `chunk` starts late (+) or early (-).

    `tail` is the audio already written, ending where `chunk`'s overlap should
    end; the middle of the overlap is found in it.  A seek lands a few
    milliseconds off (the resampler restarts mid-sample), and the error is
    measured, not assumed.  Silence in the overlap gives nothing to match: then
    the seek is taken at its word, a few milliseconds at worst.
    """
    import numpy as np

    ov, slip = int(OVERLAP * rate), int(SLIP * rate)
    if len(tail) < ov + slip or len(chunk) < ov:
        return 0
    seg = chunk[slip : ov - slip].astype(np.float64)
    ref = tail[-(ov + slip) :].astype(np.float64)
    c = np.correlate(ref, seg, "valid")
    k = int(np.argmax(c))
    norm = np.linalg.norm(seg) * np.linalg.norm(ref[k : k + len(seg)])
    if norm == 0 or c[k] / norm < 0.6:
        return 0
    return k - 2 * slip


HAVE_AV = importlib.util.find_spec("av") is not None


def _pyav_piece(video_path, rate, start_s, length_s, out_path) -> None:
    """Decode one stretch of a video's audio to a mono 16-bit WAV with PyAV.

    Runs in its own process.  PyAV decodes in-process, which on a feature film
    costs a fraction of the system time the ffmpeg command line does (it is
    the many small reads and context switches that add up there).  The seek
    lands on the keyframe before `start_s`; the samples before it are dropped
    by timestamp, so the result starts where it was asked to.
    """
    import av
    import numpy as np

    want = None if length_s is None else int(round(length_s * rate))
    chunks, have, drop = [], 0, 0
    with av.open(video_path) as box:
        st = box.streams.audio[0]
        # ffmpeg counts time from the container's start (a WebM whose audio
        # begins 20 ms in still has its first sample at 0), so do the same.
        zero = (box.start_time or 0) / 1e6
        if start_s > 0:
            try:
                box.seek(int((start_s + zero) / st.time_base), stream=st, backward=True)
            except av.error.FFmpegError:
                # Before the first audio packet there may be no audio seek
                # point. Seek on the container clock and let the PTS pad it.
                box.seek(round((start_s + zero) * 1e6), backward=True)
        rs = None
        expected = start_s + zero

        def take(frames):
            nonlocal have, drop
            for fr in frames:
                if fr is None:
                    continue
                a = fr.to_ndarray().reshape(-1).copy()  # the frame reuses its buffer
                if drop:
                    cut = min(drop, len(a))
                    a, drop = a[cut:], drop - cut
                chunks.append(a)
                have += len(a)

        for pkt in box.demux(st):
            for fr in pkt.decode():
                pts = fr.time
                # Ignore timestamp rounding. At a real discontinuity, flush
                # the buffered samples before padding a gap or trimming an
                # overlap, even if the seek landed before the gap.
                if rs is None or (pts is not None and abs(pts - expected) > 0.1):
                    if rs is not None:
                        take(rs.resample(None))
                    if pts is not None:
                        expected = pts
                        pos = round((pts - zero - start_s) * rate)
                        drop = max(0, have - pos)
                        if want is not None:
                            pos = min(pos, want)
                        if pos > have:
                            chunks.append(np.zeros(pos - have, np.int16))
                            have = pos
                    # Big output frames keep the number of Python calls down.
                    rs = av.AudioResampler(
                        format="s16",
                        layout="mono",
                        rate=rate,
                        frame_size=max(rate, 4096),
                    )
                expected += fr.samples / fr.sample_rate
                take(rs.resample(fr))
            if want is not None and have >= want:
                break
        if rs is not None:
            take(rs.resample(None))
    data = np.concatenate(chunks) if chunks else np.zeros(0, np.int16)
    if want is not None:
        data = data[:want]
    with wave.open(out_path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data.tobytes())


class Decode:
    """A video's audio, decoded to a mono 16-bit WAV by several ffmpegs at once.

    The film is cut into one stretch per job.  Every stretch but the first
    starts OVERLAP seconds early; matching that overlap against the audio
    already written says exactly where it landed, so the joined audio lines up
    with a single decode to within a fraction of a sample.  Each ffmpeg has its
    own stall watchdog (AudioStream); a stretch that stopped short is padded
    with silence so everything after it stays in place.
    """

    def __init__(
        self, video_path, rate, wav_path, start_s=0.0, duration_s=None, jobs=None
    ):
        self.video_path, self.rate, self.wav_path = video_path, rate, wav_path
        self.start_s, self.duration_s = start_s, duration_s
        self.stalled = False
        span = duration_s
        if span is None:
            total = media_duration(video_path)
            span = None if total is None else total - start_s
        jobs = DECODE_JOBS if jobs is None else jobs
        n = 1 if span is None else max(1, min(jobs, int(span // CHUNK_MIN)))
        self._streams, self._paths, self._procs = [], [], []
        self._stopped = False
        if n == 1:
            cmd = ffmpeg_pcm(video_path, rate, start_s, duration_s)
            self._streams.append(AudioStream(cmd, wav_path, rate))
            return
        r = rate
        self._bounds = [round(span * i / n * r) for i in range(n + 1)]
        ov, slip = int(OVERLAP * r), int(SLIP * r)
        for i in range(n):
            lead = ov if i else 0
            first = self._bounds[i] - lead
            last = i == n - 1
            if last and duration_s is None:
                length = None  # to the end, however long the audio really is
            else:
                length = (self._bounds[i + 1] - first + (0 if last else 2 * slip)) / r
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                self._paths.append(tmp.name)
            if HAVE_AV and USE_PYAV:
                self._procs.append(
                    _SPAWN.Process(
                        target=_pyav_piece,
                        args=(video_path, rate, start_s + first / r, length, tmp.name),
                        daemon=True,
                    )
                )
                self._procs[-1].start()
                continue
            cmd = ffmpeg_pcm(video_path, rate, start_s + first / r, length)
            self._streams.append(AudioStream(cmd, tmp.name, rate))

    def stop(self):
        self._stopped = True  # before the decoders die, or wait() starts over
        for st in self._streams:
            st.stop()
        for p in self._procs:
            if p.is_alive():
                p.terminate()
            p.join()
        self._cleanup()

    def _wait_procs(self) -> bool:
        """Wait for the PyAV workers; False if any failed or went quiet."""
        deadline = time.monotonic() + max(FFMPEG_STALL, 1.0) if FFMPEG_STALL else None
        for p in self._procs:
            left = None if deadline is None else max(0.0, deadline - time.monotonic())
            p.join(left)
        ok = all(not p.is_alive() and p.exitcode == 0 for p in self._procs)
        for p in self._procs:
            if p.is_alive():
                p.terminate()
                p.join()
        return ok

    def _cleanup(self):
        # Both the reader and whoever stops it early clean up, maybe at once.
        for path in self._paths:
            Path(path).unlink(missing_ok=True)

    def wait(self) -> bool:
        """Wait for all of it; True if there is audio to use."""
        if self._procs:
            if self._wait_procs():
                try:
                    return self._stitch()
                finally:
                    self._cleanup()
            if self._stopped:
                return False
            # PyAV couldn't read it (a codec it lacks, a file that won't seek):
            # ffmpeg decodes it in one go, as it always did.
            self._cleanup()
            single = AudioStream(
                ffmpeg_pcm(self.video_path, self.rate, self.start_s, self.duration_s),
                self.wav_path,
                self.rate,
            )
            ok = single.wait()
            self.stalled = single.stalled
            return ok
        oks = [st.wait() for st in self._streams]
        self.stalled = any(st.stalled for st in self._streams)
        if len(self._streams) == 1:
            return oks[0]
        if self._stopped:
            return False
        try:
            # A stretch that failed outright (not a stall: those keep what they
            # read) means trouble with seeking in this file: decode it in one go.
            if not all(
                ok or st.stalled or i == len(oks) - 1
                for i, (ok, st) in enumerate(zip(oks, self._streams))
            ):
                single = AudioStream(
                    ffmpeg_pcm(
                        self.video_path, self.rate, self.start_s, self.duration_s
                    ),
                    self.wav_path,
                    self.rate,
                )
                ok = single.wait()
                self.stalled = single.stalled
                return ok
            return self._stitch()
        finally:
            self._cleanup()

    def _stitch(self) -> bool:
        import numpy as np

        r = self.rate
        ov, slip = int(OVERLAP * r), int(SLIP * r)
        n = len(self._paths)
        tail = np.zeros(0, dtype=np.int16)
        written = 0
        with wave.open(self.wav_path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(r)
            for i, path in enumerate(self._paths):
                data = _read_pcm(path)
                if i:
                    lag = _seek_error(tail, data, r)
                    data = data[max(0, ov - lag) :]
                if i < n - 1:  # exactly its share: the next stretch takes over
                    want = self._bounds[i + 1] - self._bounds[i]
                    data = data[:want]
                    if len(data) < want:
                        data = np.concatenate(
                            (data, np.zeros(want - len(data), np.int16))
                        )
                w.writeframes(data.tobytes())
                written += len(data)
                tail = np.concatenate((tail, data))[-(ov + slip) :]
        return written > 0


def ffmpeg_pcm(video_path: str, rate: int, start_s: float = 0.0, duration_s=None):
    """The ffmpeg command for a mono 16-bit PCM stream on stdout."""
    # Seeking to 0 is not a no-op: in a file whose video starts a little after
    # its audio (common in WebM), ffmpeg lines up on the video and drops the
    # first ~80 ms of sound, skewing every timestamp.  Only seek when needed.
    # A video keyframe at the seek point can omit an audio packet that
    # spans it. Decode a short lead-in and trim it on the output clock.
    lead = min(OVERLAP, start_s)
    seek = ["-ss", str(start_s - lead)] if start_s > lead else []
    trim = ["-ss", str(lead)] if lead > 0 else []
    limit = ["-t", str(duration_s)] if duration_s is not None else []
    return [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        *seek,
        "-i",
        video_path,
        "-vn",
        "-af",
        "aresample=async=1:first_pts=0",
        *trim,
        *limit,  # limit the output, including any leading silence
        "-ac",
        "1",
        "-ar",
        str(rate),
        "-f",
        "s16le",
        "-",
    ]


def extract_audio(
    video_path: str,
    start_s: float,
    duration_s: float,
    output_path: str,
    rate: int = 16000,
) -> None:
    """Extract a mono WAV audio segment via ffmpeg.

    Whisper wants 16 kHz.  The speech mask only needs enough bandwidth for the
    voice band, so it asks for 8 kHz and halves the bytes on a feature film.
    Exits with an error, rather than hanging or crashing, if ffmpeg yields no
    audio at all.
    """
    if not Decode(video_path, rate, output_path, start_s, duration_s).wait():
        print(
            f"error: ffmpeg couldn't read any audio from {video_path} "
            f"(from {fmt_time(start_s)}). Try playing that part of the file, "
            "or check that it has an audio track.",
            file=sys.stderr,
        )
        sys.exit(1)


# --------------------------------------------------------------------------- #
# Language handling
# --------------------------------------------------------------------------- #

# Tags subtitle sites append that are not languages.  'hi' is the trap: it means
# hearing-impaired here, but it is also the code for Hindi.
# Used only when Whisper (and its language table) is not installed.
_FALLBACK_LANGS = {
    alias: code
    for code, aliases in {
        "en": "en eng english",
        "it": "it ita italian",
        "es": "es spa spanish",
        "fr": "fr fra fre french",
        "de": "de deu ger german",
        "pt": "pt por portuguese",
        "nl": "nl nld dut dutch",
        "sv": "sv swe swedish",
        "da": "da dan danish",
        "no": "no nor norwegian",
        "fi": "fi fin finnish",
        "ru": "ru rus russian",
        "ja": "ja jpn japanese",
        "zh": "zh zho chi chinese",
        "ko": "ko kor korean",
        "ar": "ar ara arabic",
        "el": "el ell gre greek",
        "he": "he heb hebrew",
        "pl": "pl pol polish",
        "tr": "tr tur turkish",
    }.items()
    for alias in aliases.split()
}

_NON_LANG_TAGS = {"hi", "sdh", "cc", "forced", "full", "srt", "vtt", "sub"}


@functools.cache
def _whisper_languages():
    """Whisper's language tables, read without importing Whisper and torch.

    The tokenizer module stands on its own; the package around it does not.
    """
    try:
        spec = importlib.util.find_spec("whisper")
        path = Path(next(iter(spec.submodule_search_locations))) / "tokenizer.py"
        found = importlib.util.spec_from_file_location("_suba_whisper_langs", path)
        module = importlib.util.module_from_spec(found)
        found.loader.exec_module(module)
        return module.LANGUAGES, module.TO_LANGUAGE_CODE
    except Exception:  # no Whisper, or one laid out differently
        try:
            from whisper.tokenizer import LANGUAGES, TO_LANGUAGE_CODE
        except ImportError:
            return None
        return LANGUAGES, TO_LANGUAGE_CODE


def normalize_lang(name: str | None) -> str | None:
    """Normalize a language name or code ('Italian', 'ita', 'IT') to 'it'.

    Returns None if the value is empty or Whisper doesn't recognise it.
    """
    if not name:
        return None
    key = name.strip().lower()
    tables = _whisper_languages()
    if tables is None:
        return _FALLBACK_LANGS.get(key)
    LANGUAGES, TO_LANGUAGE_CODE = tables

    if key in LANGUAGES:  # already a code like 'it'
        return key
    if key in TO_LANGUAGE_CODE:  # full name like 'italian', or an alias
        return TO_LANGUAGE_CODE[key]
    # 3-letter codes ('ita', 'ger'): match against the English language names
    for code, full in LANGUAGES.items():
        if full.startswith(key):
            return code
    return None


def lang_from_filename(path: str) -> str | None:
    """Guess a language from a subtitle filename such as 'movie.ita.srt'.

    Walks the dot/underscore-separated tags from the right so that names like
    'movie.en.hi.srt' still resolve to English rather than to the 'hi' tag.
    """
    tokens = re.split(r"[._\-\s]+", Path(path).stem)
    for i in range(len(tokens) - 1, 0, -1):  # never treat the whole name as a code
        # 'pt-BR' and 'zh_TW' are a language and a region: BR is not Breton.
        if (
            len(tokens[i]) == 2
            and tokens[i].isupper()
            and len(tokens[i - 1]) in (2, 3)
            and normalize_lang(tokens[i - 1])
        ):
            continue
        tok = tokens[i].lower()
        if not tok.isalpha() or len(tok) > 3:
            continue
        if tok in _NON_LANG_TAGS:
            continue
        code = normalize_lang(tok)
        if code:
            return code
    return None


# Function words that give a language away.  Deliberately small: we only need
# to tell languages apart, not identify one from scratch.
_STOPWORDS = {
    "en": "the and you that this what with have not for are was your they but know just its there here all who how",
    "it": "che non di il la le per con una sono cosa questo come quando perche gli mio piu tutto niente bene qui sei siamo mi ti",
    "es": "que no de la el es lo un una los las por con para pero mas como cuando porque esta muy todo nada bien aqui eres tienes",
    "fr": "que ne pas de le la les des un une pour avec vous nous est mais comme quand tout rien bien ici moi toi cest je",
    "de": "der die das und nicht ich du sie ist ein eine mit fur auf aber was wenn haben wir sich noch nur hier alles",
    "pt": "que nao de da do os as uma para com mas como quando porque esta muito tudo nada bem aqui voce isso entao agora sao ele",
    "nl": "de het een en niet ik je is dat met voor maar wat als hebben we zijn op naar hij ook nog dit",
    "sv": "att och inte det en jag du ar som med for men vad nar har vi hon han den har bara",
    "da": "at og ikke det en jeg du er som med for men hvad har vi han hun den bare noget",
    "no": "at og ikke det en jeg du er som med for men hva har vi han hun den bare noe",
    "fi": "on ei ja se etta mina sina mutta kun niin vain han ole tama nyt me te ne",
    "pl": "nie ze to jest na do sie jak ale co tak mnie ciebie jestem tu ja bym juz",
    "cs": "se na je to ne ze co ale jsem jak tak me te jsi tady jen uz",
    "tr": "bir ve bu icin ama ne cok var yok ben sen bana seni daha sey degil",
    "ro": "sa nu ca de si este pentru cu care dar ce cand mai bine eu tu ai",
    "hu": "az es nem hogy egy ez de mit van meg csak nekem te en jo most",
}
_STOPWORDS = {k: set(v.split()) for k, v in _STOPWORDS.items()}

# Non-Latin scripts identify themselves, which is far more reliable than words.
_SCRIPTS = [
    ("ru", 0x0400, 0x04FF),
    ("el", 0x0370, 0x03FF),
    ("he", 0x0590, 0x05FF),
    ("ar", 0x0600, 0x06FF),
    ("ko", 0xAC00, 0xD7AF),
    ("ja", 0x3040, 0x30FF),
    ("zh", 0x4E00, 0x9FFF),
]


def _deaccent(text: str) -> str:
    """Strip diacritics so 'perché' matches the plain 'perche' in the tables."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def detect_subtitle_language(entries: list[dict]) -> str | None:
    """Guess the subtitle language from its own text.

    This exists to stop the tool silently producing a confident, wrong offset:
    two Latin-script languages score deceptively well on character similarity,
    so without this a forgotten --sub-lang looks like a successful match.
    Returns None whenever the evidence is thin, so callers fall back to flags.
    """
    sample = " ".join(e["text"] for e in entries[:500])
    if not sample.strip():
        return None

    # Script wins outright when a decent share of the text is in one.
    letters = [c for c in sample if c.isalpha()]
    if letters:
        for code, lo, hi in _SCRIPTS:
            hits = sum(1 for c in letters if lo <= ord(c) <= hi)
            if hits / len(letters) > 0.2:
                return code

    words = re.findall(r"[^\W\d_]+", _deaccent(sample).lower())
    if len(words) < 20:  # too little text to be sure of anything
        return None

    ranked = sorted(
        (
            (sum(w in sw for w in words) / len(words), code)
            for code, sw in _STOPWORDS.items()
        ),
        reverse=True,
    )
    (best, code), (runner_up, _) = ranked[0], ranked[1]
    # Demand both a real hit rate and a win over the next language.  The margin
    # is deliberately loose: mixing up close relatives (es/pt, da/no) is
    # harmless here, since either way the answer differs from the audio and we
    # fall back to timing.  Failing to detect anything is the costly outcome.
    if best < 0.04 or best < runner_up * 1.25:
        return None
    return code


def detect_audio_language(model, audio_path: str) -> str | None:
    """Ask Whisper which language the extracted audio is in (first 30 s)."""
    try:
        whisper = _whisper()
        audio = whisper.pad_or_trim(whisper.load_audio(audio_path))
        mel = whisper.log_mel_spectrogram(audio, getattr(model.dims, "n_mels", 80)).to(
            model.device
        )
        _, probs = model.detect_language(mel)
        return max(probs, key=probs.get)
    except Exception:
        return None


def early_strategy(
    align: str, audio_lang: str | None, sub_lang: str | None, have_whisper: bool
) -> str | None:
    """The strategy if it can be settled before any transcription, else None.

    Without Whisper there is nothing to transcribe, but timing alignment needs
    no words at all, so `auto` falls back to it instead of stopping.  On the
    benchmark it fixed every case timing was tried on, and it refuses
    another film's subtitles just the same.  An explicit `--align text`
    still asks for Whisper.
    """
    if align == "timing":
        return "timing"
    if align != "auto":
        return None
    if not have_whisper:
        return "timing"
    if audio_lang and sub_lang:
        return choose_strategy(audio_lang, sub_lang)
    return None


def choose_strategy(audio_lang: str | None, sub_lang: str | None) -> str:
    """Pick an alignment strategy from the two language codes.

    'text'      — same language, compare transcription to subtitle text
    'translate' — Whisper translates the audio to English, compare to English subs
    'timing'    — compare speech/silence patterns only, ignoring the words
    """
    if not audio_lang or not sub_lang or audio_lang == sub_lang:
        return "text"
    # Whisper can only translate *into* English, so that is the one cross-language
    # pair where we still get comparable text.
    if sub_lang == "en":
        return "translate"
    return "timing"


# --------------------------------------------------------------------------- #
# Text matching
# --------------------------------------------------------------------------- #


def _clean(s: str) -> str:
    return re.sub(r"[^\w\s]", "", s.lower())


def text_similarity(a: str, b: str) -> float:
    """Calculate similarity ratio (0–1) between two strings, ignoring punctuation."""
    a, b = _clean(a), _clean(b)
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _best_text_matches(lines: list[str], combos: list[str], floor: float):
    """For each line, (score, index) of the first combo text_similarity likes
    best, or None if nothing reaches `floor`.

    The same answer as scoring every pair, minus most of the work: a feature
    film is ~1500 lines against a few hundred snippets, and difflib's full
    ratio is slow.  Its cheap upper bounds (length, then letters in common)
    rule out most pairs before the full comparison is needed.
    """
    a = [_clean(t) for t in lines]
    best = [None] * len(lines)
    sm = difflib.SequenceMatcher(None)
    for j, text in enumerate(combos):
        b = _clean(text)
        if not b:
            continue
        sm.set_seq2(b)  # difflib caches its analysis of the second string
        for i, ai in enumerate(a):
            if not ai:
                continue
            bar = floor if best[i] is None else max(floor, best[i][0])
            sm.set_seq1(ai)
            # Strictly better than the best so far, as max() would keep the
            # first of equals; and at least the floor.
            if best[i] is None:
                if sm.real_quick_ratio() < bar or sm.quick_ratio() < bar:
                    continue
                r = sm.ratio()
                if r >= bar:
                    best[i] = (r, j)
            else:
                if sm.real_quick_ratio() <= bar or sm.quick_ratio() <= bar:
                    continue
                r = sm.ratio()
                if r > bar:
                    best[i] = (r, j)
    return best


def token_similarity(a: str, b: str) -> float:
    """Word-level similarity, for comparing a translation against a subtitle.

    A machine translation rarely reproduces a subtitler's exact phrasing, so
    character-level matching is too strict.  This scores shared vocabulary
    (Dice coefficient) blended with word-order agreement.
    """

    def words(s: str) -> list[str]:
        return re.findall(r"\w+", s.lower())

    wa, wb = words(a), words(b)
    if not wa or not wb:
        return 0.0

    sa, sb = set(wa), set(wb)
    dice = 2 * len(sa & sb) / (len(sa) + len(sb))
    order = difflib.SequenceMatcher(None, wa, wb).ratio()
    return dice * 0.6 + order * 0.4


def compress_ws(s: str) -> str:
    """Collapse whitespace."""
    return re.sub(r"\s+", " ", s).strip()


# A pair of lines only counts as evidence when it is long enough to be
# distinctive ("No!" matches half the film) and actually reads the same.
MIN_LINE_CHARS = 12
LINE_MATCH = {"text": 0.6, "translate": 0.35}
AGREE_TOLERANCE = 2.0  # s: Whisper segment starts wobble this much
MIN_LEAD = 2.0  # the winning offset needs this many times the best rival's votes
MIN_AGREEING = 3
FEW_AGREEING = 8  # fewer than this need the voice track to confirm them


def line_matches(
    transcription: dict,
    entries: list[dict],
    seg_start: float,
    seg_dur: float,
    max_shift: float,
    sim_fn=text_similarity,
    min_sim: float = 0.6,
) -> list[tuple[float, float, float, dict, dict]]:
    """Every subtitle line that clearly matches something Whisper heard.

    Returns (subtitle_time, video_time, similarity, entry, segment) per line,
    with no assumption about where in the window the line should be: the whole
    point is to find out.
    """
    segments = [s for s in transcription.get("segments", []) if s["text"].strip()]
    combos = []
    for i in range(len(segments)):
        for win in (1, 2, 3):
            if i + win <= len(segments):
                text = compress_ws(
                    " ".join(s["text"].strip() for s in segments[i : i + win])
                )
                combos.append((segments[i], text))

    lo, hi = seg_start - max_shift, seg_start + seg_dur + max_shift
    picked = []
    for e in entries:
        text = compress_ws(e["text"])
        if lo <= e["start"] < hi and len(re.sub(r"\W", "", text)) >= MIN_LINE_CHARS:
            picked.append((e, text))
    if sim_fn is text_similarity and min_sim > 0:
        out = []
        found = _best_text_matches(
            [t for _, t in picked], [c for _, c in combos], min_sim
        )
        for (e, _), got in zip(picked, found):
            if got is not None:
                seg = combos[got[1]][0]
                out.append((e["start"], seg_start + seg["start"], got[0], e, seg))
        return out
    out = []
    for e, text in picked:
        best = max(
            ((sim_fn(text, c), seg) for seg, c in combos),
            default=None,
            key=lambda x: x[0],
        )
        if best and best[0] >= min_sim:
            out.append((e["start"], seg_start + best[1]["start"], best[0], e, best[1]))
    return out


def consensus_offset(matches, try_scales: bool = True, scales=None):
    """Find the (diff, scale) most matched lines agree on, or None.

    One matching line proves nothing: unrelated sentences can look alike, and a
    single pair can't reveal a subtitle track running at the wrong speed.  Each
    candidate frame-rate conversion predicts its own offset per line; the one
    under which the most lines agree wins.  Returns
    (diff, scale, label, agreeing, total, example_match).
    """
    if not matches:
        return None
    if scales is None:
        scales = FRAME_RATE_SCALES if try_scales else FRAME_RATE_SCALES[:1]
    best, rival = None, 0
    for label, scale in scales:
        diffs = sorted(
            ((st * scale - vt, m) for m in matches for st, vt in [m[:2]]),
            key=lambda item: item[0],
        )
        groups = []
        for i, (d0, _) in enumerate(diffs):
            group = [x for x in diffs[i:] if x[0] - d0 <= AGREE_TOLERANCE]
            mid = group[len(group) // 2]
            groups.append((len(group), mid[0], mid[1]))
        size, diff, example = max(groups, key=lambda g: g[0])
        if best is None or size > best[3]:
            # Votes for a clearly different offset, under this same scale.
            rival = max(
                (g[0] for g in groups if abs(g[1] - diff) > 2 * AGREE_TOLERANCE),
                default=0,
            )
            best = (diff, scale, label, size, len(matches), example)
    if best[3] < MIN_AGREEING or best[3] < MIN_LEAD * rival:
        return None
    return best


# --------------------------------------------------------------------------- #
# Timing matching (language-agnostic)
# --------------------------------------------------------------------------- #

MASK_RESOLUTION = 0.05  # seconds per frame in the speech masks
VAD_SAMPLE_RATE = 8000  # plenty for the speech band, half the bytes


def _build_mask(intervals, t0: float, t1: float, res: float = MASK_RESOLUTION):
    """Rasterize (start, end) pairs into a binary 'is someone talking' array."""
    import numpy as np

    n = max(1, int(round((t1 - t0) / res)))
    mask = np.zeros(n, dtype=np.float32)
    for start, end in intervals:
        a = int(round((start - t0) / res))
        b = int(round((end - t0) / res))
        a, b = max(0, a), min(n, b)
        if b > a:
            mask[a:b] = 1.0
    return mask


SPEECH_LO, SPEECH_HI = 300.0, 3400.0  # the band human speech lives in

# Fraction of frames the mask calls speech.  Measured across two very different
# films, anything from 0.3 to 0.5 behaves the same, so this is not delicate.
SPEECH_FRACTION = 0.40

# Rival lags nearer than this to the winner are the shoulders of the same peak,
# not competing alignments, so they don't count when judging confidence.
PEAK_GUARD = 15.0


def _speech_envelope(path: str, res: float, first: int = 0, count: int | None = None):
    """Speech-band energy per frame, in dB. Read in chunks; None if unusable.

    `first` and `count` pick a stretch of frames, for hearing a film in parts;
    left out, it is the whole file, and None if that is too short to judge.
    """
    import numpy as np

    try:
        w = wave.open(path)
    except (wave.Error, OSError, EOFError, ValueError):
        return None
    with w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1:
            return None
        rate, total = w.getframerate(), w.getnframes()
        if not rate or total <= 0:
            return None
        size = max(1, int(round(res * rate)))
        whole = count is None
        if whole:
            count = total // size
            if count < 40:
                return None
        count = min(count, total // size - first)
        if count <= 0:
            return None

        freq = np.fft.rfftfreq(size, 1.0 / rate)
        band = (freq >= SPEECH_LO) & (freq <= min(SPEECH_HI, rate / 2.0 - 1.0))
        if not band.any():
            return None
        window = np.hanning(size)

        db = np.empty(count, dtype=np.float32)
        filled = 0
        w.setpos(first * size)
        while filled < count:
            want = min(20000, count - filled)
            raw = np.frombuffer(w.readframes(want * size), dtype=np.int16)
            got = len(raw) // size
            if got == 0:
                break
            block = raw[: got * size].astype(np.float32).reshape(got, size) * window
            power = np.abs(np.fft.rfft(block, axis=1)) ** 2
            db[filled : filled + got] = 10 * np.log10(power[:, band].sum(axis=1) + 1e-6)
            filled += got
    if whole:
        return db[:filled] if filled >= 40 else None
    return db[:filled]


def _threshold_mask(feature, fraction: float = SPEECH_FRACTION):
    """Take the top `fraction` of frames by some speech-likeness score."""
    import numpy as np

    mask = (feature > np.quantile(feature, 1.0 - fraction)).astype(np.float64)
    return mask if 0.05 < mask.mean() < 0.95 else None


def _modulation(db, res: float, window_s: float = 0.5):
    """How much the speech-band energy wobbles around its own local average.

    Speech pulses at the syllable rate; a sustained orchestral bed does not.
    """
    import numpy as np

    span = max(2, int(round(window_s / res)))
    n = len(db)
    idx = np.arange(n)
    lo = np.maximum(0, idx - span // 2)
    hi = np.minimum(n, idx + span // 2)
    width = (hi - lo).astype(np.float64)

    csum = np.concatenate(([0.0], np.cumsum(db, dtype=np.float64)))
    swing = db - (csum[hi] - csum[lo]) / width
    csum2 = np.concatenate(([0.0], np.cumsum(swing.astype(np.float64) ** 2)))
    return np.sqrt((csum2[hi] - csum2[lo]) / width)


def speech_mask_candidates(
    path: str, res: float = MASK_RESOLUTION
) -> list[tuple[str, object]]:
    """Two ways of calling a frame speech, because neither wins everywhere.

    *Loudness* is near-perfect on clean audio with real silence between lines,
    and useless on a scored action film: there the loudest frames are music and
    effects, so the mask tracks the score and *anti*-correlates with dialogue —
    measured on one film, every candidate offset scored negative.

    *Modulation* finds dialogue under music by looking for syllable-rate wobble
    rather than level, but smoothing costs it about a second of precision.

    On clean audio loudness scores 0.996 against modulation's 0.69; on the
    action film modulation scores 0.52 against loudness's -0.09.  So return
    both and let the correlation decide, the same way frame rates are chosen.
    """
    return _mask_candidates(_speech_envelope(path, res), res)


def _mask_candidates(db, res: float = MASK_RESOLUTION):
    """speech_mask_candidates, from an envelope already measured."""
    import numpy as np

    if db is None or len(db) < 40:
        return []
    if float(np.percentile(db, 95) - np.percentile(db, 5)) < 3.0:
        return []  # no contrast: silence, or a solid wall of noise

    out = []
    for label, feature in (
        ("loudness", db),
        ("speech modulation", _modulation(db, res)),
    ):
        mask = _threshold_mask(feature)
        if mask is not None:
            out.append((label, mask))
    return out


def _fft_size(n: int) -> int:
    """The smallest size of at least n that an FFT is quick at: 2^a, 3*2^a or 5*2^a."""
    return min(
        k << max(0, int(n - 1).bit_length() - k.bit_length() + up)
        for k in (1, 3, 5)
        for up in (0, 1)
        if k << max(0, int(n - 1).bit_length() - k.bit_length() + up) >= n
    )


def _lag_scores(audio_mask, sub_mask):
    """Pearson correlation of the audio mask against every lag of the subtitles.

    A whole film is ~280k frames, where a direct O(n*m) correlation would take
    minutes; via FFT it is a tenth of a second.  Normalizing per lag (rather
    than scoring raw overlap) is what makes matching silence count as evidence.
    """
    import numpy as np

    n, total = len(audio_mask), len(sub_mask)
    lags = total - n + 1
    if lags <= 0:
        return None

    a_mean = float(audio_mask.mean())
    a_std = float(audio_mask.std())
    if a_std == 0:  # all speech or all silence — nothing to correlate
        return None

    if n * lags <= 4_000_000:
        dot = np.correlate(sub_mask, audio_mask, mode="valid")
    else:
        # Room for the subtitles is enough: what wraps around lands before the
        # first full overlap, which isn't read.
        size = _fft_size(total)
        spectrum = np.fft.rfft(audio_mask[::-1], size) * np.fft.rfft(sub_mask, size)
        dot = np.fft.irfft(spectrum, size)[n - 1 : n - 1 + lags]

    csum = np.concatenate(([0.0], np.cumsum(sub_mask)))
    s_mean = (csum[n : n + lags] - csum[:lags]) / n
    # The mask is binary, so sum(x**2) == sum(x) and the variance simplifies.
    s_std = np.sqrt(np.maximum(s_mean - s_mean**2, 0.0))

    denom = a_std * s_std
    return np.where(
        denom > 1e-9, (dot / n - a_mean * s_mean) / np.maximum(denom, 1e-9), 0.0
    )


def find_offset_by_timing(
    audio_mask,
    entries: list[dict],
    seg_start: float,
    seg_dur: float,
    max_shift: float,
) -> tuple[float, float, float] | None:
    """Align on speech rhythm alone. Returns (correction, score, peak_ratio).

    Words are useless across languages, but *when* people speak is the same in
    every dub and translation.  We rasterize the Whisper segments and the
    subtitle entries into binary speech masks and slide the subtitle mask over
    the audio mask.

    Scoring is a Pearson correlation rather than a plain overlap count: dense
    dialogue overlaps well at almost any lag, so we have to reward matching
    *silence* too and penalize speech landing on silence.  That turns a broad
    mushy hill into a sharp peak.

    `correction` is the number of seconds to add to every subtitle timestamp.
    `peak_ratio` compares the winning lag to the best rival lag elsewhere; it is
    what separates a real alignment from a coincidence.
    """
    import numpy as np

    if audio_mask is None or not len(audio_mask) or not entries:
        return None

    a0, a1 = seg_start, seg_start + seg_dur
    audio_mask = np.asarray(audio_mask, dtype=np.float64)

    # Subtitle mask spans the audio window plus the search margin on both sides.
    sub_mask = _build_mask(
        [(e["start"], e["end"]) for e in entries],
        a0 - max_shift,
        a1 + max_shift,
    ).astype(np.float64)
    if len(sub_mask) < len(audio_mask):
        return None

    scores = _lag_scores(audio_mask, sub_mask)
    if scores is None or not len(scores):
        return None

    best_j = int(np.argmax(scores))
    best_score = float(scores[best_j])
    if best_score <= 0:
        return None

    # Lags close to the winner belong to the same peak, so skip them.
    guard = int(round(PEAK_GUARD / MASK_RESOLUTION))
    rivals = np.concatenate(
        (scores[: max(0, best_j - guard)], scores[best_j + guard + 1 :])
    )
    runner_up = float(rivals.max()) if rivals.size else 0.0
    peak_ratio = best_score / runner_up if runner_up > 0 else float("inf")

    correction = max_shift - best_j * MASK_RESOLUTION
    return correction, best_score, peak_ratio


# Subtitles ripped from a PAL disc run 4% fast against a 23.976 fps video, and
# no single shift can fix that — the error grows through the film.  Trying a
# handful of standard conversions costs one extra correlation each.
FRAME_RATE_SCALES = (
    ("native", 1.0),
    ("25 → 23.976 fps (PAL)", 25.0 / 23.976),
    ("23.976 → 25 fps", 23.976 / 25.0),
    ("25 → 24 fps", 25.0 / 24.0),
    ("24 → 25 fps", 24.0 / 25.0),
    ("24 → 23.976 fps", 24.0 / 23.976),
    ("23.976 → 24 fps", 23.976 / 24.0),
)


def timing_alignment(
    video_path: str,
    entries: list[dict],
    max_shift: float,
    try_scales: bool = True,
    verbose: bool = True,
    refine: bool = True,
    cuts: bool = True,
    min_ratio: float = 1.4,
    film=None,
):
    """Align on speech rhythm across the whole film.

    `film` is what was already heard in it (FilmAudio); without it, the film
    is read now, or taken from the cache.

    Returns (diff, score, peak_ratio, scale, scale_label, parts, conflict,
    warp); a subtitle timestamp maps to video time as `t * scale - diff`, or,
    when the film was recut, `parts` holds a diff per run of lines (see
    find_cuts), or, when the timing wanders, `warp` an offset per stretch
    (see follow_film).

    A five-minute sample is enough when the audio is clean, but a scored feature
    film needs the whole thing: the pauses that carry the signal are rarer and
    noisier, and a short window reads as noise.  Reading the waveform is cheap
    and needs no transcription, so there is no reason to look at less.

    The range is clipped to where the subtitles actually are, which keeps a
    partial track (one disc of a two-disc rip, say) aligning on its own region
    instead of being diluted by an hour of film it never covers.
    """
    total = media_duration(video_path)
    lo = max(0.0, entries[0]["start"] - max_shift - 30.0)
    hi = entries[-1]["end"] + max_shift + 30.0
    if total:
        hi = min(hi, total)
    span = hi - lo
    if span < 30.0:
        return None

    if verbose:
        print(f"Reading speech from {fmt_time(lo)} to {fmt_time(hi)} …")
    if film is None:
        film = film_audio(video_path)
    if film is None:
        print(
            f"error: couldn't read enough audio from {video_path}. Try "
            "playing the file, or check that it has an audio track.",
            file=sys.stderr,
        )
        sys.exit(1)
    if verbose and film.cached:
        print(
            "  (heard this film before: using what suba kept; --no-cache listens again)"
        )
    lo, candidates = film.masks(lo, hi)
    if not candidates:
        return None

    scales = FRAME_RATE_SCALES if try_scales else FRAME_RATE_SCALES[:1]
    scaled_cache = {}
    best, tried = None, []
    for mask_label, mask in candidates:
        seg_dur = len(mask) * MASK_RESOLUTION
        for label, scale in scales:
            if scale not in scaled_cache:
                scaled_cache[scale] = (
                    entries
                    if scale == 1.0
                    else [
                        {"start": e["start"] * scale, "end": e["end"] * scale}
                        for e in entries
                    ]
                )
            found = find_offset_by_timing(
                mask, scaled_cache[scale], lo, seg_dur, max_shift
            )
            if found is None:
                continue
            correction, score, ratio = found
            tried.append((-correction, score, ratio, scale, label, mask_label, mask))
            if best is None or score > best[1]:
                best = tried[-1]

    if best is None:
        return None
    if verbose:
        print(
            f"  matched on {best[5]} "
            f"({100 * best[6].mean():.0f}% of frames look like speech)"
        )
        if best[3] != 1.0:
            print(f"  frame-rate conversion detected: {best[4]}")
    scaled = scaled_cache[best[3]]
    parts, conflict = [(0, best[0])], None
    # A recut splits the correlation between two peaks, so the whole-track
    # score sinks below the usual bar; each part must clear it on its own.
    if cuts and best[1] >= CUT_FLOOR:
        parts, conflict = find_cuts(best[6], lo, scaled, best[0], max_shift, min_ratio)
        # On a recut the split pulls every detector's whole-track score
        # down, and two can end up within a hair of each other: which one
        # "wins" is then a coin toss.  Before refusing, look for the cut
        # with the others too.  A cut must still hold up on both sides.
        if len(parts) == 1 and conflict is None and best[1] < TIMING_THRESHOLD:
            for alt in sorted(tried, key=lambda r: -r[1]):
                if alt is best or alt[1] < CUT_FLOOR:
                    continue
                alt_parts, alt_conflict = find_cuts(
                    alt[6], lo, scaled_cache[alt[3]], alt[0], max_shift, min_ratio
                )
                if len(alt_parts) > 1 and alt_conflict is None:
                    best, scaled, parts = alt, scaled_cache[alt[3]], alt_parts
                    if verbose:
                        print(f"  the cut shows on {best[5]}")
                    break
    # Many cuts (ad breaks): no offset fits enough of the film to show up in
    # the whole-track search, so align it a few minutes at a time.  That also
    # finds a cut whose offset is within PEAK_GUARD of the winner, and tells a
    # cut from a small speed difference: whatever fits the film best wins.
    weak = len(parts) == 1 and (best[1] < TIMING_THRESHOLD or conflict)
    if cuts and not (
        len(parts) == 1
        and conflict is None
        and best[1] >= SURE_SCORE
        and best[2] >= max(min_ratio, SURE_RATIO)
        and _consistent_offset(best[6], lo, scaled, best[0], max_shift, min_ratio)
    ):
        for alt in sorted(tried, key=lambda r: (r[3] != 1.0, -r[1])):
            if alt[3] != 1.0 and alt[3] != best[3]:
                continue
            # With a confident whole-track answer, the detector that gave it
            # is enough; the others only add time.
            if not weak and alt[6] is not best[6]:
                continue
            many = find_cuts_by_slices(
                alt[6], lo, scaled_cache[alt[3]], max_shift, min_ratio
            )
            if many is None:
                continue
            if not weak:
                # The cut must fit better than the whole-track answer.
                cut_fit = _total_fit(best[6], lo, scaled_cache[alt[3]], many)
                if cut_fit <= _total_fit(best[6], lo, scaled, parts):
                    continue
                # A speed change and a cut can compete at different scales.
                # Compare on one mask, in film time. A reference track can
                # disprove a cut, but we never copy its wander into the file.
                if len(parts) == 1 and (refine or isinstance(film, SubtitleFilm)):
                    smooth = _smooth_alternative(
                        film.voice_between(lo, hi),
                        lo,
                        entries,
                        scaled_cache,
                        best,
                        alt,
                        cut_fit,
                        min_ratio,
                    )
                    if smooth is not None:
                        # Only choose the coarse result here. The refinement
                        # below is still optional.
                        best, scaled = smooth, scaled_cache[smooth[3]]
                        parts = [(0, smooth[0])]
                        continue
            best, scaled, parts, conflict = alt, scaled_cache[alt[3]], many, None
            if verbose:
                print(
                    f"  no one offset fits; aligned a few minutes at a time "
                    f"on {best[5]}"
                )
            break
    warp = None
    if best[1] >= TIMING_THRESHOLD or len(parts) > 1:  # no polish for a refusal
        voice = film.voice_between(lo, hi) if refine else None
        if len(parts) > 1:
            if voice is not None:
                parts = sharpen_parts(voice, lo, scaled, parts)
            if verbose:
                describe_cuts(scaled, parts)
        elif voice is not None:
            snapped = snap_to_voice(voice, lo, scaled, best[0])
            if snapped is not None:
                if verbose:
                    print(
                        f"  sharpened on voice activity: {best[0]:+.3f} s → {snapped[0]:+.3f} s"
                    )
                best = (snapped[0], *best[1:])
                parts = [(0, snapped[0])]
            diff, scale, warp, note = follow_film(voice, lo, scaled, best[0], best[3])
            if note is not None:
                if verbose:
                    print(f"  {note}")
                if scale != best[3]:
                    label = (best[4] if best[3] != 1.0 else "native") + ", plus "
                    best = (diff, *best[1:3], scale, label + DRIFT_LABEL, *best[5:])
                parts = [(0, diff)]
    return (*best[:5], parts, conflict, warp)


# --------------------------------------------------------------------------- #
# Final sharpening on voice activity
# --------------------------------------------------------------------------- #

VOICE_RES = 0.01  # webrtcvad judges 10 ms frames
VOICE_RATE = 8000
SNAP_WINDOW = 2.0  # seconds either side of the coarse answer


def voice_frames(chunks):
    """webrtcvad's verdict on every 10 ms frame of 8 kHz mono PCM chunks.

    The coarse search needs detectors that survive a loud score, and those
    smear speech by a few hundred milliseconds.  webrtcvad is sharp, but
    on its own it can lock onto music (ffsubsync's failure mode).  Used
    only within a couple of seconds of an answer already found, it gets the
    precision without the risk.
    """
    return _usable_voice(_voice_verdicts(chunks))


def _usable_voice(frames):
    """A voice track worth sharpening on, as floats; None if it isn't one."""
    import numpy as np

    if frames is None:
        return None
    frames = np.asarray(frames, dtype=np.float64)
    return frames if len(frames) >= 1000 and 0.02 < frames.mean() < 0.98 else None


def _voice_verdicts(chunks):
    """webrtcvad's raw 0/1 per 10 ms frame (uint8); None without webrtcvad."""
    import numpy as np

    if webrtcvad is None:
        return None
    vad = webrtcvad.Vad(3)
    size = int(VOICE_RATE * VOICE_RES) * 2  # bytes per frame
    out, buf = bytearray(), b""
    for chunk in chunks:
        buf += chunk
        n = len(buf) // size
        out.extend(
            vad.is_speech(buf[i * size : (i + 1) * size], VOICE_RATE) for i in range(n)
        )
        buf = buf[n * size :]
    return np.frombuffer(bytes(out), dtype=np.uint8).copy()


def wav_chunks(
    path: str, frames_per_read: int = 1 << 20, first: int = 0, count: int | None = None
):
    """The samples of a 16-bit mono WAV at VOICE_RATE, in chunks of bytes."""
    with wave.open(path) as w:
        if (
            w.getframerate() != VOICE_RATE
            or w.getsampwidth() != 2
            or w.getnchannels() != 1
        ):
            return
        w.setpos(first)
        left = w.getnframes() - first if count is None else count
        while left > 0 and (chunk := w.readframes(min(frames_per_read, left))):
            left -= len(chunk) // 2
            yield chunk


# --------------------------------------------------------------------------- #
# What suba heard in a film, and the cache that keeps it
# --------------------------------------------------------------------------- #

CACHE_VERSION = 3  # v2 could collapse gaps in the audio timestamps
CACHE_MAX_BYTES = 512 << 20  # oldest entries go past this
USE_CACHE = True  # --no-cache


def cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or (
        os.environ.get("LOCALAPPDATA") if os.name == "nt" else None
    )
    return Path(base or Path.home() / ".cache") / "suba"


def film_key(video_path: str) -> str | None:
    """The same file, wherever it lives: its size and first and last MiB.

    Cheap even on a network share, and a re-encode, a remux or a different
    release all change it.  The settings that shape what is kept go in too, so
    a new suba never reads an old suba's measurements.
    """
    h = hashlib.sha256(
        repr(
            (
                CACHE_VERSION,
                HAVE_AV and USE_PYAV and DECODE_JOBS > 1,
                MASK_RESOLUTION,
                VOICE_RES,
                VAD_SAMPLE_RATE,
                SPEECH_LO,
                SPEECH_HI,
            )
        ).encode()
    )
    try:
        size = os.path.getsize(video_path)
        with open(video_path, "rb") as f:
            h.update(str(size).encode())
            h.update(f.read(1 << 20))
            if size > 2 << 20:
                f.seek(-(1 << 20), os.SEEK_END)
                h.update(f.read(1 << 20))
    except OSError:
        return None
    return h.hexdigest()[:32]


_POOL_SIZE = 1


def _envelope_part(wav_path: str, first: int, count: int):
    return _speech_envelope(wav_path, MASK_RESOLUTION, first, count)


def _start_envelope_parts(wav_path: str, pool):
    """Hand the speech envelope to the pool in parts; None if it isn't worth it
    (or the file isn't what we expect, and the plain way will say so)."""
    if pool is None:
        return None
    try:
        with wave.open(wav_path) as w:
            rate, total = w.getframerate(), w.getnframes()
        count = total // max(1, int(round(MASK_RESOLUTION * rate)))
        parts = min(_POOL_SIZE, count // 2000)
        if parts < 2:
            return None
        edges = [count * i // parts for i in range(parts + 1)]
        return [
            pool.apply_async(_envelope_part, (wav_path, x, y - x))
            for x, y in zip(edges, edges[1:])
        ]
    except Exception:
        return None


def hearing_pool():
    """Processes to hear a film in parts, started early so they are ready (and
    have imported numpy) when the audio is. None if there is only one core."""
    global _POOL_SIZE
    if DECODE_JOBS < 2:
        return None
    _POOL_SIZE = DECODE_JOBS
    try:
        return _SPAWN.Pool(_POOL_SIZE)
    except (OSError, ValueError):
        return None


class FilmAudio:
    """The speech envelope and voice track of a whole film, from 0:00.

    Small (a few hundred kB for a feature), so it is kept in the cache: the
    next subtitle for the same film skips decoding altogether.  Everything
    downstream reads the float16 envelope, cached or not, so a run that hits
    the cache gives exactly the answer the first run gave.
    """

    def __init__(self, envelope, voice, cached=False):
        import numpy as np

        self.envelope = np.asarray(envelope, dtype=np.float16).astype(np.float32)
        self.voice = None if voice is None else np.asarray(voice, dtype=np.uint8)
        self.cached = cached

    @property
    def duration(self) -> float:
        return len(self.envelope) * MASK_RESOLUTION

    def masks(self, lo: float, hi: float):
        """(start actually used, speech mask candidates) for lo..hi seconds."""
        i = max(0, int(round(lo / MASK_RESOLUTION)))
        j = int(round(hi / MASK_RESOLUTION))
        return i * MASK_RESOLUTION, _mask_candidates(self.envelope[i:j])

    def voice_between(self, lo: float, hi: float | None = None):
        if self.voice is None:
            return None
        i = max(0, int(round(lo / VOICE_RES)))
        j = None if hi is None else int(round(hi / VOICE_RES))
        return _usable_voice(self.voice[i:j])

    @classmethod
    def hear(cls, wav_path: str, pool=None):
        """Measure a film's audio.  With a pool of processes the speech
        envelope is measured in parts while webrtcvad, which has to hear the
        film in order, runs alongside it."""
        import numpy as np

        jobs = _start_envelope_parts(wav_path, pool)
        voice = _voice_verdicts(wav_chunks(wav_path))
        db = None
        if jobs:
            try:
                parts = [j.get(timeout=max(60.0, FFMPEG_STALL or 0)) for j in jobs]
                if all(p is not None for p in parts):
                    db = np.concatenate(parts)
            except Exception:  # a pool that fails just means doing it here
                db = None
        if db is None:
            db = _speech_envelope(wav_path, MASK_RESOLUTION)
        return None if db is None else cls(db, voice)

    @classmethod
    def load(cls, key: str):
        import numpy as np

        path = cache_dir() / f"{key}.npz"
        try:
            with np.load(path, allow_pickle=False) as z:
                env = z["envelope"]
                voice = None
                if "voice" in z.files:
                    voice = np.unpackbits(z["voice"])[: int(z["voice_len"])]
            os.utime(path)  # recently used: kept longest
        except (OSError, KeyError, ValueError, EOFError):
            return None
        if env.ndim != 1 or len(env) < 40:
            return None
        return cls(env, voice, cached=True)

    def save(self, key: str):
        import numpy as np

        folder = cache_dir()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            data = {"envelope": self.envelope.astype(np.float16)}
            if self.voice is not None:
                data["voice"] = np.packbits(self.voice)
                data["voice_len"] = np.array(len(self.voice))
            tmp = folder / f".{key}.{os.getpid()}.npz"
            np.savez_compressed(tmp, **data)
            os.replace(tmp, folder / f"{key}.npz")
            _prune_cache(folder)
        except OSError:
            pass  # a cache that can't be written just isn't one


TEXT_SUB_CODECS = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text"}


def subtitle_tracks(video_path: str) -> list[dict]:
    """The text subtitle tracks inside a video: [{'n', 'index', 'codec', 'lang', 'title'}].

    `n` counts from 1 among the video's subtitle tracks, picture tracks (PGS,
    VobSub) included, so it matches what a player shows.
    """
    import json

    try:
        out = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "s",
                "-show_entries", "stream=index,codec_name:stream_tags=language,title",
                "-of", "json", video_path,
            ],
            check=True, capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=FFMPEG_STALL or None,
        ).stdout  # fmt: skip
        streams = json.loads(out).get("streams", [])
    except (subprocess.SubprocessError, ValueError, OSError):
        return []
    tracks = []
    for n, st in enumerate(streams, 1):
        tags = st.get("tags") or {}
        if st.get("codec_name") in TEXT_SUB_CODECS:
            tracks.append(
                {
                    "n": n,
                    "index": st["index"],
                    "codec": st["codec_name"],
                    "lang": normalize_lang(tags.get("language")) or "",
                    "title": tags.get("title", ""),
                }
            )
    return tracks


def pick_track(tracks: list[dict], which: str | None, lang: str | None = None):
    """The track asked for by number or language, else one in `lang`, else the first."""
    if which:
        if which.isdigit():
            return next((t for t in tracks if t["n"] == int(which)), None)
        want = normalize_lang(which)
        return next((t for t in tracks if want and t["lang"] == want), None)
    if lang:
        match = [t for t in tracks if t["lang"] == lang]
        if match:
            return match[0]
    return tracks[0] if tracks else None


def extract_track(video_path: str, track: dict, folder: str) -> str:
    """Write one embedded subtitle track to a file in `folder` and return it.

    ASS and SSA come out as .ass with every style intact; the rest as SRT.
    """
    ext = ".ass" if track["codec"] in ("ass", "ssa") else ".srt"
    out = os.path.join(folder, f"track{track['n']}{ext}")
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", video_path,
         "-map", f"0:{track['index']}", "-y", out],
        check=True, stdin=subprocess.DEVNULL, timeout=FFMPEG_STALL or None,
    )  # fmt: skip
    return out


class SubtitleFilm(FilmAudio):
    """A reference subtitle track standing in for the film's audio.

    Its lines say when people speak, exactly: the same speech masks the audio
    gives, without decoding anything.  Everything downstream (shifts, frame
    rates, cuts, drift) works as it does on a film.
    """

    def __init__(self, entries: list[dict]):
        import numpy as np

        keep = [entries[i] for i in spoken_lines(entries)]
        end = max(e["end"] for e in keep) + 30.0
        self.mask = _build_mask(
            [(e["start"], e["end"]) for e in keep], 0.0, end, MASK_RESOLUTION
        )
        voice = _build_mask(
            [(e["start"], e["end"]) for e in keep], 0.0, end, VOICE_RES
        ).astype(np.uint8)
        super().__init__(self.mask, voice)

    def masks(self, lo: float, hi: float):
        i = max(0, int(round(lo / MASK_RESOLUTION)))
        j = int(round(hi / MASK_RESOLUTION))
        return i * MASK_RESOLUTION, [("subtitle timing", self.mask[i:j])]


class FilmNotes:
    """Small facts about a film worth not working out twice: the language
    Whisper heard, and what it transcribed from a given stretch."""

    def __init__(self, video_path: str):
        self.key = film_key(video_path) if USE_CACHE else None
        self.notes = {}
        if self.key:
            import json

            path = cache_dir() / f"{self.key}.json"
            try:
                notes = json.loads(path.read_text(encoding="utf-8"))
                os.utime(path)
            except (OSError, ValueError):
                notes = {}
            self.notes = notes if isinstance(notes, dict) else {}

    def get(self, name: str):
        return self.notes.get(name)

    def put(self, name: str, value):
        if not self.key:
            return
        import json

        self.notes[name] = value
        folder = cache_dir()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            tmp = folder / f".{self.key}.{os.getpid()}.json"
            tmp.write_text(json.dumps(self.notes), encoding="utf-8")
            os.replace(tmp, folder / f"{self.key}.json")
            _prune_cache(folder)
        except OSError:
            pass


def _prune_cache(folder: Path):
    files = sorted(
        [*folder.glob("*.npz"), *folder.glob("*.json")],
        key=lambda f: f.stat().st_mtime,
    )
    total = sum(f.stat().st_size for f in files)
    for f in files:
        if total <= CACHE_MAX_BYTES:
            break
        total -= f.stat().st_size
        f.unlink(missing_ok=True)


class FilmReader:
    """Hear the whole film in the background, or take it from the cache.

    Decoding a feature takes ffmpeg most of a minute, about as long as Whisper
    takes on its sample, so the two run side by side.
    """

    def __init__(self, video_path: str):
        self.video_path = video_path
        self.key = film_key(video_path) if USE_CACHE else None
        self._film = None
        self._decode = None
        self._stopped = False
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        try:
            if self.key:
                self._film = FilmAudio.load(self.key)
            if self._film is None:
                self._film = self._listen()
        except Exception:  # a failed refinement must never sink the sync
            self._film = None

    def _listen(self):
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            wav = tmp.name
        pool = None
        try:
            with self._lock:
                if self._stopped:
                    return None
                self._decode = Decode(self.video_path, VOICE_RATE, wav)
            pool = hearing_pool()  # starts importing while the audio is decoded
            if not self._decode.wait():
                return None
            film = FilmAudio.hear(wav, pool)
            # A stall may have been the network share, not the file: hearing
            # only part of the film is fine for this run, not for the next.
            if film is not None and self.key and not self._decode.stalled:
                film.save(self.key)
            return film
        finally:
            if pool is not None:
                pool.terminate()
            if os.path.exists(wav):
                os.unlink(wav)

    def film(self):
        """The FilmAudio once heard; None if the audio couldn't be read."""
        self._thread.join()
        return self._film

    def result(self):
        """The whole film's voice track for sharpening, or None."""
        film = self.film()
        return None if film is None else film.voice_between(0.0)

    def stop(self):
        with self._lock:
            self._stopped = True
            if self._decode is not None:
                self._decode.stop()
        self._thread.join()


def film_audio(video_path: str):
    """FilmReader, waited for."""
    return FilmReader(video_path).film()


def snap_to_voice(
    voice, t0: float, entries: list[dict], diff: float, window: float = SNAP_WINDOW
):
    """Nudge `diff` (subtitle time - diff = video time) onto the voice track.

    Returns (new_diff, score), or None when the nudge isn't trustworthy: a
    peak pinned to the edge of the window means the answer lies outside it,
    and a flat window means the detector heard nothing it could use.
    """
    import numpy as np

    if voice is None or len(voice) < 100 or not entries:
        return None
    voice = np.asarray(voice, dtype=np.float64)
    t1 = t0 + len(voice) * VOICE_RES
    sub = _build_mask(
        [(e["start"] - diff, e["end"] - diff) for e in entries],
        t0 - window,
        t1 + window,
        VOICE_RES,
    ).astype(np.float64)
    scores = _lag_scores(voice, sub)
    if scores is None or not len(scores):
        return None
    j = int(np.argmax(scores))
    correction = window - j * VOICE_RES
    if abs(correction) > 0.9 * window or scores[j] - np.median(scores) < 0.01:
        return None
    return diff - correction, float(scores[j])


def refine_offset(
    audio_path: str,
    entries: list[dict],
    diff: float,
    seg_start: float,
    seg_dur: float,
    window: float = 6.0,
) -> tuple[float, float] | None:
    """Sharpen a text-derived offset against the waveform.

    Matching text tells us *which* subtitle line the audio is playing, but only
    to the precision of a Whisper segment start — and those can span ten seconds
    or more, especially on the translate task.  Shifting the subtitles by the
    text estimate should land them nearly on top of the speech, so a short
    correlation search around zero recovers the remaining error at frame
    resolution.  Returns (new_diff, score), or None if it isn't confident.
    """
    candidates = speech_mask_candidates(audio_path)
    if not candidates:
        return None

    correction = -diff
    shifted = [
        {"start": e["start"] + correction, "end": e["end"] + correction}
        for e in entries
    ]
    found = None
    for _, mask in candidates:
        got = find_offset_by_timing(
            mask,
            shifted,
            seg_start,
            min(seg_dur, len(mask) * MASK_RESOLUTION),
            window,
        )
        if got is not None and (found is None or got[1] > found[1]):
            found = got
    if found is None:
        return None

    delta, score, _ = found
    # A weak correlation, or a peak pinned to the edge of the search window,
    # means the waveform disagrees with the text match. Keep the text answer.
    if score < 0.25 or abs(delta) > window * 0.9:
        return None
    return -(correction + delta), score


# --------------------------------------------------------------------------- #
# Recuts: one shift before a cut, another after it
# --------------------------------------------------------------------------- #
#
# A TV episode re-edited for music rights, or a film with a scene trimmed, has
# subtitles that are right up to the cut and off by the cut's length after it.
# No single offset fits.  The whole-track correlation then shows two peaks,
# so the search tries splitting the lines between pairs of peaks, and keeps a
# split only when each side, aligned on its own, independently lands on its
# offset with a clear peak.  Subtitles from another film produce peaks too,
# but neither side of any split stands up on its own.

CUT_GAIN = 0.15  # a split must fit the track this much better than one shift
CUT_MIN_LINES = 20  # and leave at least this many lines (or a tenth) a side
CUT_MAX_PARTS = 4
CUT_AGREE = 1.0  # s: each side's own best offset must land this close
CUT_PEAKS = 5
CUT_FLOOR = 0.15  # whole-track score below which a cut isn't worth looking for


def _track_peaks(mask, t0: float, entries, max_shift: float, n: int = CUT_PEAKS):
    """The n best whole-track offsets (as diffs), at least PEAK_GUARD apart."""
    import numpy as np

    t1 = t0 + len(mask) * MASK_RESOLUTION
    sub = _build_mask(
        [(e["start"], e["end"]) for e in entries], t0 - max_shift, t1 + max_shift
    ).astype(np.float64)
    scores = _lag_scores(mask, sub)
    if scores is None or not len(scores):
        return []
    scores = scores.copy()
    guard = int(round(PEAK_GUARD / MASK_RESOLUTION))
    out = []
    for _ in range(n):
        j = int(np.argmax(scores))
        if scores[j] <= 0:
            break
        out.append(-(max_shift - j * MASK_RESOLUTION))
        scores[max(0, j - guard) : j + guard + 1] = -np.inf
    return out


def _line_fits(mask, t0: float, entries, diff: float):
    """Each line's share of the track's correlation at `diff`.

    A line earns credit for speech under it and for silence in the half-gaps
    either side, so the sums over any run of lines say how well that run fits
    the offset.  Prefix and suffix sums of these place a cut to the line.
    """
    import numpy as np

    n = len(mask)
    z = mask - mask.mean()
    cz = np.concatenate(([0.0], np.cumsum(z)))
    cover = sum(e["end"] - e["start"] for e in entries) / (n * MASK_RESOLUTION)

    def total(a: float, b: float) -> float:
        i = min(max(int(round((a - diff - t0) / MASK_RESOLUTION)), 0), n)
        j = min(max(int(round((b - diff - t0) / MASK_RESOLUTION)), 0), n)
        return float(cz[j] - cz[i]) if j > i else 0.0

    out = np.empty(len(entries))
    for i, e in enumerate(entries):
        lo = (entries[i - 1]["end"] + e["start"]) / 2 if i else e["start"] - 5.0
        hi = (
            (e["end"] + entries[i + 1]["start"]) / 2
            if i + 1 < len(entries)
            else e["end"] + 5.0
        )
        gaps = total(lo, e["start"]) + total(e["end"], hi)
        out[i] = total(e["start"], e["end"]) * (1 - cover) - gaps * cover
    return out


def _total_fit(mask, t0: float, entries, parts) -> float:
    """How well the parts fit the film, each cut paying its way."""
    import numpy as np

    mask = np.asarray(mask, dtype=np.float64)
    ends = [i for i, _ in parts[1:]] + [len(entries)]
    fits = np.concatenate(
        [_line_fits(mask, t0, entries, d)[i:j] for (i, d), j in zip(parts, ends)]
    )
    penalty = CUT_GAIN * float(np.clip(fits, 0, None).sum()) / 4
    return float(fits.sum()) - penalty * (len(parts) - 1)


def _smooth_alternative(
    voice, t0, entries, scaled_cache, best, alt, cut_fit, min_ratio
):
    """Does a continuous correction explain the proposed cut on either clock?"""
    if voice is None:
        return None
    candidates = [best]
    if alt[3] != best[3] and alt[1] >= TIMING_THRESHOLD and alt[2] >= min_ratio:
        candidates.append(alt)
    for candidate in candidates:
        diff, scale = candidate[0], candidate[3]
        scaled = scaled_cache[scale]
        snapped = snap_to_voice(voice, t0, scaled, diff)
        if snapped is not None:
            diff = snapped[0]
        diff, scale, warp, note = follow_film(voice, t0, scaled, diff, scale)
        if note is None:
            continue
        if warp is not None:
            smooth = apply_warp(entries, warp, scale)
        else:
            smooth = apply_parts(entries, [(0, diff)], scale)
        if _total_fit(best[6], t0, smooth, [(0, 0.0)]) >= cut_fit:
            return candidate
    return None


def _own_offset(
    mask, t0: float, entries, diff: float, max_shift: float, widen: float = 0.0
):
    """Align a run of lines on its own: (diff, score, peak_ratio) or None.

    The audio compared is where the lines land at `diff`, `widen` seconds
    wider each side: a short run searched far from where it belongs needs
    the audio it belongs on inside the window.
    """
    end = t0 + len(mask) * MASK_RESOLUTION
    a0 = max(t0, entries[0]["start"] - diff - 10.0 - widen)
    a1 = min(end, entries[-1]["end"] - diff + 10.0 + widen)
    if a1 - a0 < 60.0:
        return None
    i0 = int(round((a0 - t0) / MASK_RESOLUTION))
    i1 = int(round((a1 - t0) / MASK_RESOLUTION))
    shifted = [{"start": e["start"] - diff, "end": e["end"] - diff} for e in entries]
    got = find_offset_by_timing(
        mask[i0:i1], shifted, a0, (i1 - i0) * MASK_RESOLUTION, max_shift
    )
    if got is None:
        return None
    correction, score, ratio = got
    return diff - correction, score, ratio


def _stands_alone(found, diff: float, min_ratio: float) -> bool:
    return (
        found is not None
        and abs(found[0] - diff) <= CUT_AGREE
        and found[1] >= TIMING_THRESHOLD
        and found[2] >= min_ratio
    )


def _best_split(mask, t0, entries, diff, max_shift, min_ratio, min_lines):
    """(k, diff_before, diff_after) for the best cut in these lines, or None."""
    import numpy as np

    n = len(entries)
    if n < 2 * min_lines:
        return None
    options = [diff] + [
        d for d in _track_peaks(mask, t0, entries, max_shift) if abs(d - diff) > 2.0
    ]
    fits = {d: _line_fits(mask, t0, entries, d) for d in options}
    base = max(float(f.sum()) for f in fits.values())
    if base <= 0:
        return None
    best = None
    for a in options:
        before = np.concatenate(([0.0], np.cumsum(fits[a])))
        for b in options:
            if a == b:
                continue
            after = np.concatenate((np.cumsum(fits[b][::-1])[::-1], [0.0]))
            total = (before + after)[min_lines : n - min_lines + 1]
            k = int(np.argmax(total))
            if best is None or total[k] > best[0]:
                best = (float(total[k]), k + min_lines, a, b)
    if best is None or best[0] < base * (1 + CUT_GAIN):
        return None
    _, k, a, b = best
    first = _own_offset(mask, t0, entries[:k], a, max_shift)
    rest = _own_offset(mask, t0, entries[k:], b, max_shift)
    if _stands_alone(first, a, min_ratio) and _stands_alone(rest, b, min_ratio):
        da, db = first[0], rest[0]
        return _place_cut(mask, t0, entries, k, da, db, min_lines), da, db
    return None


def _best_segmentation(mask, t0, entries, diff, max_shift, min_ratio, min_lines):
    """Several cuts at once: [(first_line, diff), ...] with 3+ parts, or None.

    Splitting in two and then splitting again can't find two cuts: whichever
    single cut comes first leaves one side holding two offsets, and that side
    fits neither.  So place every cut together, by dynamic programming over
    the lines, each part on one of the track's strong offsets.  A part must
    pay for itself (CUT_GAIN), and each must then stand alone.
    """
    import numpy as np

    n = len(entries)
    if n < 3 * min_lines:
        return None
    options = [diff] + [
        d for d in _track_peaks(mask, t0, entries, max_shift) if abs(d - diff) > 2.0
    ]
    if len(options) < 3:
        return None
    k_opts = len(options)
    pre = np.zeros((k_opts, n + 1))
    for o, d in enumerate(options):
        pre[o, 1:] = np.cumsum(_line_fits(mask, t0, entries, d))
    base = float(pre[:, n].max())
    if base <= 0:
        return None

    tables, links = _segment_tables(pre, min_lines, CUT_MAX_PARTS)

    count, best = 0, base
    for parts in range(3, CUT_MAX_PARTS + 1):
        total = float(tables[parts - 1][:, n].max())
        if total >= base * (1 + CUT_GAIN * (parts - 1)) and total > best:
            count, best = parts, total
    if not count:
        return None

    return _settle_parts(
        mask,
        t0,
        entries,
        _segment_bounds(tables, links, options, count),
        max_shift,
        min_ratio,
        min_lines,
    )


def _segment_tables(pre, min_lines: int, max_parts: int, bonus=None):
    """Best fit of the first i lines in p parts, each part on one option.

    `pre[o]` holds prefix sums of every line's fit on option o.  Returns
    (tables, links): tables[p - 1][o, i] is the best fit of lines [0, i) in
    p parts, the last on option o; links[p - 1][o, i] is where that last part
    began, and the option of the part before it.  `bonus[j]`, if given, is
    credit for a part starting at line j.
    """
    import numpy as np

    k_opts, n = pre.shape[0], pre.shape[1] - 1
    if bonus is None:
        bonus = np.zeros(n + 1)
    neg = -np.inf
    first = np.full((k_opts, n + 1), neg)
    first[:, min_lines:] = pre[:, min_lines:]
    tables, links = [first], [None]
    for _ in range(2, max_parts + 1):
        prev = tables[-1]
        cur = np.full((k_opts, n + 1), neg)
        link = np.zeros((k_opts, n + 1, 2), dtype=np.int64)
        for o in range(k_opts):
            idx = np.delete(np.arange(k_opts), o)
            others = prev[idx]
            arg = others.argmax(axis=0)
            # option o takes over at line j
            val = others.max(axis=0) - pre[o] + bonus
            run_v, run_j = neg, 0
            for i in range(min_lines, n + 1):
                j = i - min_lines
                if val[j] > run_v:
                    run_v, run_j = val[j], j
                if run_v > neg:
                    cur[o, i] = pre[o, i] + run_v
                    link[o, i] = (run_j, idx[arg[run_j]])
        tables.append(cur)
        links.append(link)

    return tables, links


def _segment_bounds(tables, links, options, count: int):
    """Backtrack the best `count`-part split: [(first, end, diff), ...]."""
    import numpy as np

    n = tables[0].shape[1] - 1
    o, i = int(np.argmax(tables[count - 1][:, n])), n
    bounds = []
    for level in range(count - 1, 0, -1):
        j, prev_o = links[level][o, i]
        bounds.append((int(j), i, options[o]))
        o, i = int(prev_o), int(j)
    bounds.append((0, i, options[o]))
    bounds.reverse()
    return bounds


def _settle_parts(
    mask, t0, entries, bounds, max_shift, min_ratio, min_lines, pauses: bool = False
):
    """Check each part stands alone, then place each cut to the line."""
    found = []
    for a, b, d in bounds:
        own = _own_offset(mask, t0, entries[a:b], d, max_shift)
        if not _stands_alone(own, d, min_ratio):
            return None
        found.append([a, b, own[0]])
    for p in range(1, len(found)):
        a, k, da = found[p - 1]
        _, b, db = found[p]
        found[p - 1][1] = found[p][0] = a + _place_cut(
            mask, t0, entries[a:b], k - a, da, db, min_lines, pauses=pauses
        )
    return [(a, d) for a, _, d in found]


def _collisions(entries, k: int, da: float, db: float) -> int:
    """Lines that would overlap the other part with the cut before line k."""
    first_after = entries[k]["start"] - db
    last_before = entries[k - 1]["end"] - da
    return sum(e["start"] - da >= first_after for e in entries[:k]) + sum(
        e["start"] - db < last_before for e in entries[k:]
    )


def _place_cut(
    mask, t0, entries, k, da, db, min_lines, reach: int = 10, pauses: bool = False
):
    """Settle the cut to the line, with both parts' offsets now known.

    One line's evidence is weak, and a cut one line out moves that line by the
    whole jump, on top of the lines it then collides with.  So a collision
    costs as much as two typical lines of evidence.  With `pauses`, a cut in
    a long pause between lines earns credit too (see _pause_credit).
    """
    import numpy as np

    fa = _line_fits(mask, t0, entries, da)
    fb = _line_fits(mask, t0, entries, db)
    cost = 2.0 * float(np.median(np.abs(np.concatenate((fa, fb)))))
    credit = _pause_credit(entries, fa, fb) if pauses else np.zeros(len(entries) + 1)
    lo, hi = max(min_lines, k - reach), min(len(entries) - min_lines, k + reach)
    return max(
        range(lo, hi + 1),
        key=lambda c: (
            fa[:c].sum()
            + fb[c:].sum()
            + credit[c]
            - cost * _collisions(entries, c, da, db)
        ),
    )


PAUSE_CAP = 30.0  # s: a pause longer than this earns no more credit


def _pause_credit(entries, *fits):
    """Credit for a cut before each line, growing with the pause before it.

    Ad breaks and cut scenes fall between scenes, where the dialogue
    pauses.  Near a cut, a line's own evidence is weak: lines past the cut,
    put on the old offset, land on whatever replaced the scene (an advert
    full of talk, say) and can fit about as well.  A long pause is evidence
    the line-by-line fits can't see.  A 10 s pause is worth about three
    typical lines.
    """
    import numpy as np

    unit = float(np.median(np.abs(np.concatenate(fits))))
    credit = np.zeros(len(entries) + 1)
    for j in range(1, len(entries)):
        gap = entries[j]["start"] - entries[j - 1]["end"]
        credit[j] = unit * min(max(gap, 0.0), PAUSE_CAP) / 3.0
    return credit


def find_cuts(mask, t0: float, entries, diff: float, max_shift: float, min_ratio):
    """Split the track where its offset jumps.

    Returns (parts, conflict).  `parts` is [(first_line, diff), ...] in order,
    a single part when there is no cut.  `conflict` is an offset that half of
    the track clearly prefers although no cut could be placed: writing one
    shift for the whole film would leave that half wrong.
    """
    import numpy as np

    mask = np.asarray(mask, dtype=np.float64)
    min_lines = max(CUT_MIN_LINES, len(entries) // 10)
    parts = [(0, len(entries), diff)]
    while len(parts) < CUT_MAX_PARTS:
        for p, (i, j, d) in enumerate(parts):
            got = _best_split(
                mask, t0, entries[i:j], d, max_shift, min_ratio, min_lines
            )
            if got is not None:
                k, da, db = got
                parts[p : p + 1] = [(i, i + k, da), (i + k, j, db)]
                break
        else:
            break
    if len(parts) == 1:
        many = _best_segmentation(
            mask, t0, entries, diff, max_shift, min_ratio, min_lines
        )
        if many is not None:
            bounds = [i for i, _ in many[1:]] + [len(entries)]
            parts = [(i, j, d) for (i, d), j in zip(many, bounds)]
    # Splitting in two, then each side again, can leave a cut between two runs
    # on the same offset (a first split in the wrong place): no cut there.
    merged = []
    for i, j, d in parts:
        if merged and abs(merged[-1][2] - d) <= CUT_AGREE:
            pi, _, pd = merged[-1]
            merged[-1] = (pi, j, pd if merged[-1][1] - pi >= j - i else d)
        else:
            merged.append((i, j, d))
    parts = merged

    conflict = None
    if len(parts) == 1 and len(entries) >= 2 * min_lines:
        half = len(entries) // 2
        for run in (entries[:half], entries[half:]):
            own = _own_offset(mask, t0, run, diff, max_shift)
            if (
                own is not None
                and abs(own[0] - diff) > CUT_AGREE
                and own[1] >= TIMING_THRESHOLD
                and own[2] >= min_ratio
            ):
                conflict = own[0]
    return [(i, d) for i, _, d in parts], conflict


SLICE_LINES = 100  # lines per window when the film is searched in pieces
SLICE_MAX_PARTS = 10  # a TV hour has four or five ad breaks
SLICE_MIN_LINES = 20  # a part (a cold open, say) can be this short
SLICE_MIN_RATIO = 1.2  # enough for a candidate: every part is checked later
SLICE_PEAKS = 3  # candidates each window puts forward


def _consistent_offset(mask, t0, entries, diff, max_shift, min_ratio):
    """Skip the wider slice search only if every short window agrees."""
    size = SLICE_MIN_LINES
    if len(entries) < 2 * SLICE_LINES:
        return True  # too short for the slice search
    last = len(entries) - size
    for i in [*range(0, last, size // 2), last]:
        own = _own_offset(mask, t0, entries[i : i + size], diff, max_shift)
        if (
            not _stands_alone(own, diff, min_ratio)
            or abs(own[0] - diff) > CUT_AGREE / 2
        ):
            return False
    return True


def find_cuts_by_slices(mask, t0: float, entries, max_shift: float, min_ratio):
    """Many cuts, found window by window: [(first_line, diff), ...] or None.

    Subtitles timed for a broadcast with four ad breaks, or a recording with
    the breaks left in, have five offsets.  No one offset fits most of the
    film, so the whole-track search finds nothing worth splitting.  Instead,
    overlapping windows of lines each suggest an offset, searched within
    --max-shift of zero and of the outermost offsets found so far: they may
    add up past --max-shift as long as no single jump does.  The cuts
    between those offsets are then placed together, line by line, and the
    answer is kept only if every part stands alone.
    """
    import numpy as np

    mask = np.asarray(mask, dtype=np.float64)
    n = len(entries)
    size = max(SLICE_LINES, n // 12)
    if n < 2 * size:
        return None
    step = size // 2
    windows = [(a, min(a + size, n)) for a in range(0, n - step, step)]

    end = t0 + len(mask) * MASK_RESOLUTION

    def suggest(a: int, b: int, around: float):
        """This window's few best offsets within max_shift of `around`."""
        run = entries[a:b]
        a0 = max(t0, run[0]["start"] - around - 10.0 - max_shift)
        a1 = min(end, run[-1]["end"] - around + 10.0 + max_shift)
        if a1 - a0 < 60.0:
            return []
        i0 = int(round((a0 - t0) / MASK_RESOLUTION))
        i1 = int(round((a1 - t0) / MASK_RESOLUTION))
        shifted = [
            {"start": e["start"] - around, "end": e["end"] - around} for e in run
        ]
        out = []
        for d in _track_peaks(mask[i0:i1], a0, shifted, max_shift, SLICE_PEAKS):
            if any(abs(around + d - o) <= 0.1 for o in options + fresh):
                continue  # already found
            again = _own_offset(mask, t0, run, around + d, max_shift)
            if (
                again is not None
                and abs(again[0] - around - d) <= CUT_AGREE
                and again[2] >= SLICE_MIN_RATIO
            ):
                out.append(again[0])
        return out

    centres, options = [0.0], []
    for _ in range(SLICE_MAX_PARTS):
        fresh = []
        for a, b in windows:
            for c in centres:
                for got in suggest(a, b, c):
                    if all(abs(got - d) > CUT_AGREE for d in options + fresh):
                        fresh.append(got)
        if not fresh:
            break
        options += fresh
        # Only the outermost new offsets extend the search any further out.
        centres = sorted({min(fresh), max(fresh)})
    if len(options) < 2:
        return None

    k_opts = len(options)
    fits = np.array([_line_fits(mask, t0, entries, d) for d in options])
    pre = np.zeros((k_opts, n + 1))
    pre[:, 1:] = np.cumsum(fits, axis=1)
    # Each part beyond the first must pay its way: an alass-style penalty, a
    # share of the best fit any split could reach.
    penalty = CUT_GAIN * float(np.clip(fits.max(axis=0), 0, None).sum()) / 4
    parts_max = min(SLICE_MAX_PARTS, n // SLICE_MIN_LINES)
    credit = _pause_credit(entries, *fits)
    tables, links = _segment_tables(pre, SLICE_MIN_LINES, parts_max, credit)
    scores = [float(tables[p][:, n].max()) - penalty * p for p in range(len(tables))]
    best = int(np.argmax(scores)) + 1
    if best < 2 or not np.isfinite(scores[best - 1]):
        return None
    got = _settle_parts(
        mask,
        t0,
        entries,
        _segment_bounds(tables, links, options, best),
        max_shift,
        min_ratio,
        SLICE_MIN_LINES,
        pauses=True,
    )
    if got is None:
        return None
    merged = []
    for i, d in got:
        if not merged or abs(merged[-1][1] - d) > CUT_AGREE:
            merged.append((i, d))
    return merged if len(merged) > 1 else None


def best_mask(candidates, t0: float, entries, diff: float):
    """The speech mask that agrees best with an offset found some other way."""
    best = None
    for _, mask in candidates:
        got = find_offset_by_timing(
            mask,
            [{"start": e["start"] - diff, "end": e["end"] - diff} for e in entries],
            t0,
            len(mask) * MASK_RESOLUTION,
            5.0,
        )
        if got is not None and (best is None or got[1] > best[0]):
            best = (got[1], mask)
    return None if best is None else best[1]


# --------------------------------------------------------------------------- #
# Slow drift: a fraction of a second gained or lost over the film
# --------------------------------------------------------------------------- #
#
# Subtitles timed on a slightly different encode, or rounded on export, can
# start right and end most of a second out.  No frame-rate conversion
# explains it (those are 0.1% or 4%), and one offset leaves the start or the
# end wrong.  Sharpening every stretch of ~120 lines on its own shows it: the
# offsets climb in a straight line.  Only a clear, straight climb counts; the
# usual wobble of a tenth of a second between stretches is left alone.

DRIFT_PIECE_LINES = 120
DRIFT_MIN_PIECES = 6
DRIFT_MIN = 0.3  # s across the film below which a drift isn't worth fixing
DRIFT_WINDOW = 1.5  # s either side of the film's offset each stretch may sit
DRIFT_FIT = 0.12  # s: stretches must sit this close to the line, at the median


def _theil_sen(xs, ys):
    """Slope and intercept of the line through (xs, ys), outliers ignored."""
    slopes = [
        (ys[j] - ys[i]) / (xs[j] - xs[i])
        for i in range(len(xs))
        for j in range(i + 1, len(xs))
        if xs[j] != xs[i]
    ]
    b = statistics.median(slopes)
    return statistics.median(y - b * x for x, y in zip(xs, ys)), b


def piece_offsets(
    voice, t0: float, entries: list[dict], diff: float, window=DRIFT_WINDOW
):
    """Each stretch of DRIFT_PIECE_LINES lines sharpened on its own.

    Returns (xs, ys): the stretch's middle on the subtitle clock, and the
    offset that fits it best within DRIFT_WINDOW of `diff`.  `entries` are on
    the subtitle's own clock (already rescaled), `voice` starts at film time
    `t0`.
    """
    xs, ys = [], []
    if voice is None:
        return xs, ys
    n = DRIFT_PIECE_LINES
    for k in range(0, len(entries), n):
        piece = entries[k : k + n]
        if len(piece) < n // 2:
            break
        lo = max(t0, piece[0]["start"] - diff - 5.0)
        hi = piece[-1]["end"] - diff + 5.0
        i, j = int((lo - t0) / VOICE_RES), int((hi - t0) / VOICE_RES)
        if j - i < 1000 or i >= len(voice):
            continue
        got = snap_to_voice(voice[i:j], t0 + i * VOICE_RES, piece, diff, window)
        if got is not None:
            xs.append(statistics.median(e["start"] for e in piece))
            ys.append(got[0])
    return xs, ys


def fit_drift(voice, t0: float, entries: list[dict], diff: float, pieces=None):
    """(a, b) when the film's offset drifts as `diff = a + b * t`; else None."""
    xs, ys = pieces or piece_offsets(voice, t0, entries, diff)
    if len(xs) < DRIFT_MIN_PIECES:
        return None
    a, b = _theil_sen(xs, ys)
    on_line = statistics.median(abs(y - a - b * x) for x, y in zip(xs, ys))
    flat = statistics.median(abs(y - statistics.median(ys)) for y in ys)
    if (
        abs(b) * (xs[-1] - xs[0]) < DRIFT_MIN
        or on_line > DRIFT_FIT
        or flat < 2 * on_line
    ):
        return None
    return a, b


# Some files wander instead: a stretch half a second early, the next one
# right, the one after late, as if each reel had been timed by hand.  No line
# fits that, but each stretch's own offset does, and a line between two
# stretches takes an offset in between.  A stretch that sits far out from both
# its neighbours, on the same side, is the detector's mistake and takes their
# average.  The film only counts as uneven when at least WANDER_PIECES
# stretches away from its ends sit WANDER_MIN or more off the film's offset:
# the first and last stretches hold titles and credits, where the detector
# misjudges most, and one odd stretch is more likely a misjudgement than a
# reel timed differently.  Otherwise the file is left exactly as it was.
WANDER_MIN = 0.3  # s: some stretch must sit at least this far from the offset
WANDER_SPIKE = 0.8  # s: further than this from both neighbours is a misjudgement
WANDER_PIECES = 2


def follow_wander(xs, ys, diff: float):
    """(xs, offsets) to interpolate between, or None if the file doesn't wander."""
    if len(xs) < DRIFT_MIN_PIECES:
        return None
    ys = list(ys)
    for k in range(1, len(ys) - 1):
        a, b = ys[k] - ys[k - 1], ys[k] - ys[k + 1]
        if min(abs(a), abs(b)) > WANDER_SPIKE and a * b > 0:
            ys[k] = (ys[k - 1] + ys[k + 1]) / 2
    if sum(abs(y - diff) >= WANDER_MIN for y in ys[1:-1]) < WANDER_PIECES:
        return None
    return xs, ys


def follow_film(voice, t0: float, entries: list[dict], diff: float, scale: float):
    """Correct a slow drift or a wandering file, if the voice track shows one.

    Returns (diff, scale, warp, note): `warp` is None or (xs, offsets) to
    interpolate a line's offset from, on the rescaled subtitle clock.
    """
    pieces = piece_offsets(voice, t0, entries, diff)
    drift = fit_drift(voice, t0, entries, diff, pieces)
    if drift is not None:
        span = entries[-1]["start"] - entries[0]["start"]
        note = (
            f"slow drift: these subtitles gain {abs(drift[1]) * span:.2f} s over "
            "the film; stretched to fit"
        )
        return (*apply_drift(drift, diff, scale), None, note)
    warp = follow_wander(*pieces, diff)
    if warp is not None:
        # A wandering track can leave the search window at either end.
        # Instead of holding the nearest offset for a whole missing piece,
        # measure the outer half around its neighbour, allowing twice the
        # movement. Leave the existing warp alone if the peak is unclear.
        xs, ys = warp
        n = DRIFT_PIECE_LINES
        if xs[0] > entries[n - 1]["start"]:
            x, y = piece_offsets(voice, t0, entries[: n // 2], ys[0], 2 * DRIFT_WINDOW)
            xs, ys = x + xs, y + ys
        if xs[-1] < entries[-n]["start"]:
            x, y = piece_offsets(
                voice, t0, entries[-(n // 2) :], ys[-1], 2 * DRIFT_WINDOW
            )
            xs, ys = xs + x, ys + y
        warp = xs, ys
        far = max(abs(y - diff) for y in warp[1])
        note = (
            f"uneven timing: some stretches sit up to {far:.2f} s off the rest; "
            "each stretch of the film gets its own offset"
        )
        return diff, scale, warp, note
    return diff, scale, None, None


DRIFT_LABEL = "a slow drift"


def apply_drift(drift, diff: float, scale: float):
    """The (diff, scale) that fold a fitted drift into `t * scale - diff`."""
    a, b = drift
    return a, scale * (1.0 - b)


def apply_warp(entries: list[dict], warp, scale: float) -> list[dict]:
    """Each line moved by the offset interpolated at its own time."""
    import numpy as np

    xs, ys = warp
    out = []
    for e in entries:
        d = float(np.interp(e["start"] * scale, xs, ys))
        out.append(
            {
                **e,
                "start": e["start"] * scale - d,
                "end": e["end"] * scale - d,
            }
        )
    return out


def sharpen_parts(voice, t0: float, entries, parts):
    """Snap each part's offset onto the voice track on its own."""
    out = []
    bounds = [i for i, _ in parts[1:]] + [len(entries)]
    for (i, d), j in zip(parts, bounds):
        got = snap_to_voice(voice, t0, entries[i:j], d)
        out.append((i, got[0] if got is not None else d))
    return out


def describe_cuts(entries, parts, scale: float = 1.0) -> None:
    for (i, d_before), (k, d_after) in zip(parts, parts[1:]):
        at = entries[k]["start"] * scale - d_after
        print(
            f"  cut found at {fmt_time(at)}: {d_before:+.3f} s before it, "
            f"{d_after:+.3f} s after it"
        )


def seconds_to_srt_ts(s: float) -> str:
    """Convert float seconds to SRT timestamp HH:MM:SS,mmm."""
    total_ms = round(max(0.0, s) * 1000)
    sec_total, ms = divmod(total_ms, 1000)
    h, r = divmod(sec_total, 3600)
    m, sec = divmod(r, 60)
    return f"{h:02d}:{m:02d}:{sec:02d},{ms:03d}"


def seconds_to_vtt_ts(s: float) -> str:
    """Convert float seconds to VTT timestamp HH:MM:SS.mmm."""
    total_ms = round(max(0.0, s) * 1000)
    sec_total, ms = divmod(total_ms, 1000)
    h, r = divmod(sec_total, 3600)
    m, sec = divmod(r, 60)
    return f"{h:02d}:{m:02d}:{sec:02d}.{ms:03d}"


def write_subtitle(path: str, entries: list[dict]) -> None:
    """Write shifted entries to SRT or VTT, auto-detected from extension."""
    ext = Path(path).suffix.lower()
    if ext in ASS_EXTS:
        return write_ass(path, entries)
    entries = [e for e in entries if e["text"]]  # a sign or drawing, from ASS
    with open(path, "w", encoding="utf-8", errors=KEEP_BYTES) as f:
        if ext == ".vtt":
            f.write("WEBVTT\n\n")
            ts_fn = seconds_to_vtt_ts
        else:
            ts_fn = seconds_to_srt_ts

        for i, e in enumerate(entries, 1):
            if ext == ".srt":
                f.write(f"{i}\n")
            f.write(f"{ts_fn(e['start'])} --> {ts_fn(e['end'])}\n")
            f.write(f"{styled_text(e, '.vtt' if ext == '.vtt' else '.srt')}\n\n")


def fmt_time(s: float) -> str:
    """Format seconds as HH:MM:SS.mmm (with optional leading minus)."""
    sign = "-" if s < 0 else ""
    a = abs(s)
    h, r = divmod(int(a), 3600)
    m, sec = divmod(r, 60)
    ms = int((a - int(a)) * 1000)
    return f"{sign}{h:02d}:{m:02d}:{sec:02d}.{ms:03d}"


# With the modulation mask the correlation itself separates cleanly: across two
# films, correct alignments scored 0.41-0.58 and wrong ones -0.02 to 0.13.
TIMING_THRESHOLD = 0.25

TIMING_HINT = (
    "The audio and the subtitles don't line up anywhere. Usually that means "
    "they aren't the same cut of the film — a different release, or one disc "
    "of a two-disc rip."
)

# Whisper spends half a minute on its sample; the speech timing of the whole
# film takes a quarter of that, and it is read anyway.  On the 45 English cases
# of the benchmark (two films, real downloads and broken-on-purpose tracks)
# timing alone wrote what the words did, line for line: correct offsets scored
# 0.33-0.51 at 2.0-2.7x the runner-up, other films' subtitles 0.21 at most.
# Above these the words are skipped; anything closer still goes to them.
SURE_SCORE = 0.30
SURE_RATIO = 1.8


def timing_is_sure(args, found) -> bool:
    """Is this timing result clear enough to write without asking Whisper?"""
    if not _passes(args, found):
        return False
    _, score, peak_ratio, _, _, parts, _, _ = found
    if len(parts) > 1:  # every part already had to stand clear on its own
        return True
    return score >= SURE_SCORE and peak_ratio >= SURE_RATIO


def announce_offset(diff: float) -> None:
    """Print the headline offset the same way for every strategy."""
    print()
    print(f"  SYNC OFFSET: {diff:+.3f} s   ({round(diff * 1000):+d} ms)")
    if diff > 0:
        print(f"  → Subtitles are {diff:.3f}s BEHIND audio")
    elif diff < 0:
        print(f"  → Subtitles are {abs(diff):.3f}s AHEAD of audio")
    else:
        print("  → Subtitles are perfectly synced")
    print("=" * 58)


def apply_parts(entries: list[dict], parts, scale: float = 1.0) -> list[dict]:
    """Map every line onto video time: `t * scale - diff` for its part's diff.

    Where the video lost a scene, the lines for it would land on top of the
    next part; they belong to footage this file doesn't have, so drop them.
    """
    bounds = [i for i, _ in parts[1:]] + [len(entries)]
    out = []
    for p, ((i, diff), j) in enumerate(zip(parts, bounds)):
        nxt = (
            entries[bounds[p]]["start"] * scale - parts[p + 1][1]
            if p + 1 < len(parts)
            else float("inf")
        )
        for e in entries[i:j]:
            start = e["start"] * scale - diff
            if start >= nxt:
                continue
            # `**e` keeps what write_ass needs to put an .ass file's styles back.
            out.append({**e, "start": start, "end": min(e["end"] * scale - diff, nxt)})
    return out


DISC_BACK = 60.0  # s: a jump back this far is a restart, not a stray line
DISC_MIN_LINES = 30  # and the restarted run must be at least this long


def join_discs(entries: list[dict]) -> tuple[list[dict], list[int]]:
    """Undo a file made by pasting CD2's subtitles after CD1's.

    Each disc's subtitles count from its own start, so halfway through the
    times jump back to near zero.  Move each restarted run to just after the
    run before it; where the disc really split is then an ordinary cut for
    the cut search to place.  Returns (entries, indices where a run restarts).
    """
    out, joins, lift = [], [], 0.0
    for i, e in enumerate(entries):
        if out and e["start"] + lift < out[-1]["start"] - DISC_BACK:
            ahead = entries[i : i + DISC_MIN_LINES]
            if len(ahead) == DISC_MIN_LINES and all(
                x["start"] + lift < out[-1]["start"] for x in ahead
            ):
                lift = max(x["end"] for x in out) + 2.0 - e["start"]
                joins.append(i)
        out.append({**e, "start": e["start"] + lift, "end": e["end"] + lift})
    return out, joins


def write_output(
    args, entries: list[dict], diff, scale: float = 1.0, warp=None
) -> None:
    """Map every timestamp onto video time and write the file.

    A subtitle time `t` becomes `t * scale - diff`.  `scale` is 1.0 unless a
    frame-rate conversion was detected, in which case stretching has to happen
    before the shift or the two corrections fight each other.  `diff` may be a
    list of parts from find_cuts instead of one number, and `warp` an offset
    for every stretch of a wandering file (see follow_film).
    """
    if not args.output:
        return
    parts = diff if isinstance(diff, list) else [(0, diff)]
    spoken = getattr(args, "spoken", None)
    if spoken is not None:
        # The parts count spoken lines; a sound cue goes with the line before.
        parts = [(spoken[i] if i else 0, d) for i, d in parts]
        entries = args.all_entries
    if warp is not None:
        shifted = apply_warp(entries, warp, scale)
    else:
        shifted = apply_parts(entries, parts, scale)
    dropped = len(entries) - len(shifted)
    write_subtitle(args.output, shifted)
    if dropped:
        print(
            f"  ({dropped} lines belong to footage this video doesn't have: left out)"
        )
    print(f"\nFixed subtitles written to: {args.output}")


# Searched only when nothing fits within the usual window, and only if the
# user didn't set --max-shift: a TV recording that started half an hour early
# (the programme before it overran) puts the whole film that much later.
WIDE_SHIFT = 3600.0


def _passes(args, found) -> bool:
    """Would report_timing write this result?"""
    if found is None:
        return False
    _, score, peak_ratio, _, _, parts, conflict, _ = found
    threshold = args.threshold if args.threshold is not None else TIMING_THRESHOLD
    if len(parts) == 1 and (score < threshold or peak_ratio < args.min_peak_ratio):
        return False
    return conflict is None


def widen_search(args, entries: list[dict], found):
    """If `found` is a refusal, look up to an hour either way, one offset only."""
    if _passes(args, found) or not getattr(args, "may_widen", False):
        return found
    print(
        f"\nNothing fits within {args.max_shift:g} s. Searching up to "
        f"{WIDE_SHIFT / 60:.0f} minutes either way, in case the recording "
        "started early …"
    )
    wide = timing_alignment(
        args.video,
        entries,
        WIDE_SHIFT,
        try_scales=not args.no_rescale,
        refine=not args.no_refine,
        cuts=False,
        min_ratio=args.min_peak_ratio,
        film=getattr(args, "reference_film", None),
    )
    # An answer inside the usual window was already turned down above.
    if _passes(args, wide) and abs(wide[0]) > args.max_shift:
        args.max_shift = WIDE_SHIFT
        return wide
    print("  nothing further out either.")
    return found


def report_timing(args, entries: list[dict], found) -> None:
    """Print a timing result and write the output, or explain the refusal."""
    found = widen_search(args, entries, found)
    if found is None:
        print(f"\nCouldn't find an alignment. {TIMING_HINT}", file=sys.stderr)
        sys.exit(1)

    diff, score, peak_ratio, scale, scale_label, parts, conflict, warp = found
    threshold = args.threshold if args.threshold is not None else TIMING_THRESHOLD

    if score < threshold and len(parts) == 1:
        print(
            f"\nSpeech correlation ({score:.3f}) is below the threshold "
            f"({threshold}). {TIMING_HINT}",
            file=sys.stderr,
        )
        sys.exit(1)
    # A correct alignment stands clear of every other lag.  A peak that barely
    # beats its rivals is usually a coincidence, and a confidently wrong offset
    # is worse than no answer at all.  A recut has two peaks of similar height
    # by nature; there each part already had to clear the ratio on its own.
    if peak_ratio < args.min_peak_ratio and len(parts) == 1:
        print(
            f"\nAmbiguous alignment: the best offset beats the runner-up by only "
            f"{peak_ratio:.2f}x (need {args.min_peak_ratio}). {TIMING_HINT}",
            file=sys.stderr,
        )
        sys.exit(1)

    print()
    print("=" * 58)
    print(f"  Speech correlation:  {score:.3f}")
    if len(parts) == 1:  # on a recut the runner-up is just the other part
        print(f"  Peak / runner-up:    {peak_ratio:.2f}x")
    print(f"  Search window:       +/-{args.max_shift:g} s")
    if scale != 1.0:
        print(f"  Frame rate:          {scale_label}  (x{scale:.6f})")
    refuse_conflict(parts[0][1], conflict)
    announce_offset(parts[0][1])
    if len(parts) > 1:
        announce_cuts(parts)
    if scale != 1.0 and DRIFT_LABEL not in scale_label:
        print(
            "  Note: these subtitles also run at the wrong speed. The output is "
            "rescaled as well as shifted; the original could not have been "
            "fixed by any single offset."
        )
    write_output(args, entries, parts, scale, warp)


def refuse_conflict(diff: float, conflict) -> None:
    """Half the film fits another offset and no cut explains it: refuse."""
    if conflict is None:
        return
    print(
        f"\nPart of the film fits {diff:+.3f} s and part fits {conflict:+.3f} s, "
        "but no single cut between them holds up.\nOne offset would leave part "
        "of the subtitles wrong, so nothing was written. (--no-cuts writes "
        "the single offset anyway.)",
        file=sys.stderr,
    )
    sys.exit(1)


def announce_cuts(parts) -> None:
    print(
        f"  The video was cut differently from these subtitles: "
        f"{len(parts) - 1} cut{'s' if len(parts) > 2 else ''}, "
        f"each part shifted on its own (the offset above is the first part's).\n"
        f"  If that looks wrong, --no-cuts uses one offset for the whole file."
    )


VIDEO_EXTS = {".mkv", ".mp4", ".m4v", ".mov", ".webm", ".avi", ".ts", ".m2ts", ".wmv"}
SUB_EXTS = {".srt", ".vtt", *ASS_EXTS}
BACKUP_SUFFIX = ".unsynced"


def find_pairs(root: Path) -> list[tuple[Path, Path]]:
    """Pair every subtitle under root with the video whose name it starts with.

    Media servers name subtitles after their video ('Film (2016).en.srt' next to
    'Film (2016).mkv'), so the longest video stem that prefixes the subtitle's
    name wins.  Backups left by an earlier run are never treated as subtitles.
    """
    pairs = []
    for folder in sorted({p.parent for p in root.rglob("*") if p.is_file()}):
        files = sorted(p for p in folder.iterdir() if p.is_file())
        videos = [p for p in files if p.suffix.lower() in VIDEO_EXTS]
        for sub in files:
            if sub.suffix.lower() not in SUB_EXTS:
                continue
            owners = [
                v
                for v in videos
                if sub.name == v.stem + sub.suffix or sub.name.startswith(v.stem + ".")
            ]
            if owners:
                pairs.append((sub, max(owners, key=lambda v: len(v.stem))))
    return pairs


def batch(argv: list[str]) -> int:
    """`suba batch DIR [suba options]`: fix every subtitle in a library, in place.

    Each original is kept as '<name>.unsynced' and a subtitle that already has
    a backup is skipped unless it has been replaced since, so re-running over a
    library only touches new files.
    Every pair runs in its own process: one bad file can't stop the rest.
    """
    ap = argparse.ArgumentParser(
        prog="suba batch",
        description="Sync every subtitle in a folder (recursively) to the video "
        "it belongs to, in place. Originals are kept as *.unsynced. Any other "
        "option is passed through to suba.",
    )
    ap.add_argument("folder")
    ap.add_argument(
        "--lang",
        metavar="LANG[,LANG]",
        help="Only sync subtitles in these languages, read from the file name "
        "('Film.fr.srt'); files whose language can't be told are left alone",
    )
    ap.add_argument(
        "--exclude-lang",
        metavar="LANG[,LANG]",
        help="Leave subtitles in these languages alone",
    )
    ap.add_argument("--dry-run", action="store_true", help="List pairs and stop")
    ap.add_argument(
        "--every",
        type=float,
        metavar="HOURS",
        help="Keep running and look for new subtitles every HOURS hours "
        "(for a container that should stay up)",
    )
    ap.add_argument(
        "--redo", action="store_true", help="Re-sync files that already have a backup"
    )
    ap.add_argument(
        "--retry",
        action="store_true",
        help="Try again files suba couldn't fix last time, even if nothing has changed "
        "(otherwise they wait until the subtitle, the video, the options or suba change)",
    )
    args, passthrough = ap.parse_known_args(argv)

    def langs(text, what):
        out = set()
        for name in (text or "").split(","):
            if name.strip():
                code = normalize_lang(name.strip())
                if code is None:
                    print(
                        f"error: unknown language {name!r} in {what}", file=sys.stderr
                    )
                    sys.exit(1)
                out.add(code)
        return out

    only, never = langs(args.lang, "--lang"), langs(args.exclude_lang, "--exclude-lang")

    root = Path(args.folder)
    if not root.is_dir():
        print(f"error: {root} is not a folder", file=sys.stderr)
        return 1
    if args.every is not None and args.every <= 0:
        print("error: --every needs a number of hours above 0", file=sys.stderr)
        return 1
    if args.every and not args.dry_run:
        while True:
            _batch_pass(args, root, only, never, passthrough)
            print(f"\nLooking again in {args.every:g} h.", flush=True)
            time.sleep(args.every * 3600)
    return _batch_pass(args, root, only, never, passthrough)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _written_record() -> Path:
    # Not '*.json': the cache prunes those.
    return cache_dir() / "batch.written"


def _load_written() -> dict:
    """{subtitle path: digest of what batch last left there}."""
    try:
        return json.loads(_written_record().read_text())
    except (OSError, ValueError):
        return {}


def _save_written(written: dict) -> None:
    record = _written_record()
    try:
        record.parent.mkdir(parents=True, exist_ok=True)
        tmp = record.with_name(record.name + ".tmp")
        tmp.write_text(json.dumps(written))
        tmp.replace(record)
    except OSError as e:
        print(f"note: could not note what was synced ({e})", file=sys.stderr)


def _failed_record() -> Path:
    return cache_dir() / "batch.failed"


def _load_failed() -> dict:
    """{subtitle path: what the files and settings were when suba gave up}."""
    try:
        return json.loads(_failed_record().read_text())
    except (OSError, ValueError):
        return {}


def _save_failed(failed: dict) -> None:
    record = _failed_record()
    try:
        record.parent.mkdir(parents=True, exist_ok=True)
        tmp = record.with_name(record.name + ".tmp")
        tmp.write_text(json.dumps(failed))
        tmp.replace(record)
    except OSError as e:
        print(f"note: could not note which files failed ({e})", file=sys.stderr)


def _suba_version() -> str:
    try:
        from importlib.metadata import version

        return version("suba")
    except Exception:
        return "unknown"


def _attempt(sub: Path, video: Path, passthrough) -> str:
    """Everything that decides whether trying a file again could end differently:
    the subtitle, the video, the settings, and suba itself."""
    seen = video.stat()
    parts = [
        _digest(sub),
        str(seen.st_size),
        str(seen.st_mtime_ns),
        " ".join(passthrough),
        _suba_version(),
        str(HAVE_WHISPER),
    ]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def _batch_pass(args, root, only, never, passthrough):
    """One look over the library: sync what has no backup yet, or has been
    replaced since batch synced it (Bazarr fetching a better one, say)."""
    pairs = find_pairs(root)
    if not pairs:
        print("No subtitle/video pairs found.")
        return 0

    written = _load_written()
    gave_up = _load_failed()
    fixed = skipped = failed = waiting = 0
    for sub, video in pairs:
        lang = lang_from_filename(sub.name)
        if (only and lang not in only) or (lang and lang in never):
            skipped += 1
            continue
        backup = sub.with_name(sub.name + BACKUP_SUFFIX)
        key = str(sub.resolve())
        replaced = False
        if backup.exists():
            now = _digest(sub)
            if key not in written:
                # Synced before batch kept a record: take it as it is now.
                if not args.dry_run:
                    written[key] = now
                    _save_written(written)
            else:
                # Not what batch wrote, and not the original put back by hand.
                replaced = now != written[key] and now != _digest(backup)
            if not (replaced or args.redo):
                skipped += 1
                continue
        try:
            attempt = _attempt(sub, video, passthrough)
        except OSError:
            attempt = None
        if attempt and gave_up.get(key) == attempt and not args.retry:
            waiting += 1  # tried, couldn't fix, and nothing has changed since
            continue
        print(f"\n=== {sub.relative_to(root)}  ←→  {video.name}", flush=True)
        if args.dry_run:
            continue
        source = backup if backup.exists() and not replaced else sub
        tmp = sub.with_name(sub.name + ".suba-tmp" + sub.suffix)
        code = subprocess.call(
            [
                sys.executable,
                os.path.abspath(__file__),
                str(source),
                str(video),
                "-o",
                str(tmp),
                *passthrough,
            ]
        )
        if code == 0 and tmp.exists():
            if source is sub:
                sub.replace(backup)
            tmp.replace(sub)
            written[key] = _digest(sub)
            _save_written(written)
            if gave_up.pop(key, None) is not None:
                _save_failed(gave_up)
            fixed += 1
        else:
            tmp.unlink(missing_ok=True)
            failed += 1
            print(f"    left unchanged: {sub.name}", flush=True)
            if attempt:
                gave_up[key] = attempt
                _save_failed(gave_up)

    print(
        f"\n{len(pairs)} subtitle files: {fixed} synced, {failed} left unchanged, "
        f"{skipped} skipped (already done, or not in the languages asked for)."
    )
    if waiting:
        print(
            f"{waiting} not tried again: suba couldn't fix them last time and nothing "
            "has changed since. --retry tries them anyway."
        )
    return 1 if failed and not fixed else 0


def main():
    global FFMPEG_STALL, DECODE_JOBS, USE_CACHE, USE_PYAV
    if len(sys.argv) > 1 and sys.argv[1] == "batch":
        sys.exit(batch(sys.argv[2:]))
    # A line that is not UTF-8 may be quoted in the output.
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(
        description="suba — fix out-of-sync subtitles",
        epilog="To fix a whole library in place: suba batch FOLDER [options]",
    )
    ap.add_argument("subtitle", help="Path to an SRT, VTT or ASS subtitle file")
    ap.add_argument(
        "video",
        help="Path to the video file, or to a subtitle file that is already in "
        "sync, to line the first one up with instead of with the audio",
    )
    ap.add_argument(
        "--duration",
        "-d",
        type=float,
        default=None,
        help="Length of audio to extract for text/translate matching [default: 60 s]",
    )
    ap.add_argument(
        "--model", "-m", default="base", help="Whisper model to use [default: base]"
    )
    ap.add_argument(
        "--start",
        "-t",
        type=float,
        default=None,
        help="Manual start time for text/translate matching (auto-detected if omitted)",
    )
    ap.add_argument(
        "--threshold",
        type=float,
        default=None,
        help="Minimum match score to accept [default: 0.2 text, 0.12 translate]",
    )
    ap.add_argument(
        "--output",
        "-o",
        default=None,
        help="Write fixed subtitles to this file (.srt, .vtt or .ass)",
    )
    ap.add_argument(
        "--audio-lang",
        "-A",
        default=None,
        help="Language spoken in the video, e.g. 'en' or 'english' (auto-detected if omitted)",
    )
    ap.add_argument(
        "--sub-lang",
        "-S",
        default=None,
        help="Language of the subtitle file, e.g. 'it' (guessed from the filename if omitted)",
    )
    ap.add_argument(
        "--align",
        choices=("auto", "text", "translate", "timing"),
        default="auto",
        help="Alignment strategy [default: auto, chosen from the languages]",
    )
    ap.add_argument(
        "--max-shift",
        type=float,
        default=None,
        help="Largest offset to search for [default: 300 s, then up to an "
        "hour if nothing fits]",
    )
    ap.add_argument(
        "--no-refine",
        action="store_true",
        help="Skip the final sharpening of the offset against the voice track",
    )
    ap.add_argument(
        "--no-cuts",
        action="store_true",
        help="Use one offset for the whole file: don't look for scenes cut "
        "from (or added to) this release",
    )
    ap.add_argument(
        "--min-coverage",
        type=float,
        default=0.7,
        help="Reject subtitles reaching less than this fraction of the runtime "
        "[default: 0.7; use 0 to allow any]",
    )
    ap.add_argument(
        "--no-rescale",
        action="store_true",
        help="Don't test for PAL/NTSC frame-rate conversions, only a shift",
    )
    ap.add_argument(
        "--min-peak-ratio",
        type=float,
        default=1.4,
        help="How far the best timing offset must beat the runner-up [default: 1.4]",
    )
    ap.add_argument(
        "--ffmpeg-timeout",
        type=float,
        default=FFMPEG_STALL,
        metavar="SECONDS",
        help="Stop ffmpeg if it produces no audio for this long, and carry on "
        f"with what it read [default: {FFMPEG_STALL:g}; 0 waits forever]",
    )
    ap.add_argument(
        "--jobs",
        type=int,
        default=DECODE_JOBS,
        metavar="N",
        help="ffmpeg processes decoding the audio at once; on a spinning hard "
        f"disk 1 may be faster [default: {DECODE_JOBS}, your cores up to 8]",
    )
    ap.add_argument(
        "--track",
        metavar="N|LANG",
        help="When the subtitles are inside a video (.mkv, .mp4 …): which of its "
        "subtitle tracks, by number or language [default: the first, or the one "
        "in --sub-lang]",
    )
    ap.add_argument(
        "--reference-track",
        metavar="N|LANG",
        help="Line the subtitles up with this subtitle track inside the video "
        "(by number or language, 'auto' for the first) instead of with its "
        "audio. Nothing is decoded, so it takes a second or two",
    )
    ap.add_argument(
        "--no-pyav",
        action="store_true",
        help="decode the audio with the ffmpeg command line even when PyAV "
        "(pip install av) is installed",
    )
    ap.add_argument(
        "--no-cache",
        action="store_true",
        help="Neither use nor keep what suba heard in this film (kept in "
        f"{cache_dir()}, at most {CACHE_MAX_BYTES >> 20} MB)",
    )
    args = ap.parse_args()
    args.may_widen = args.max_shift is None
    if args.max_shift is None:
        args.max_shift = 300.0
    FFMPEG_STALL = args.ffmpeg_timeout
    DECODE_JOBS = max(1, args.jobs)
    USE_CACHE = not args.no_cache
    USE_PYAV = not args.no_pyav

    # 0. Subtitles inside a video, and subtitles to line up with instead of audio
    reference = None
    scratch = None

    def scratch_dir():
        nonlocal scratch
        if scratch is None:
            scratch = tempfile.mkdtemp(prefix="suba-tracks-")
            atexit.register(shutil.rmtree, scratch, ignore_errors=True)
        return scratch

    def embedded(video, which, lang, what):
        tracks = subtitle_tracks(video)
        pick = pick_track(tracks, which, lang)
        if pick is None:
            have = (
                ", ".join(f"{t['n']}={t['lang'] or '?'}" for t in tracks)
                or "no text subtitle tracks"
            )
            print(
                f"error: {Path(video).name} has no {what} to use ({have}).",
                file=sys.stderr,
            )
            sys.exit(1)
        label = f"track {pick['n']} ({pick['lang'] or 'language unknown'}"
        label += f", {pick['title']})" if pick["title"] else ")"
        print(f"Using {what}: {label} of {Path(video).name}")
        try:
            return extract_track(video, pick, scratch_dir()), pick
        except (subprocess.SubprocessError, OSError):
            print(f"error: couldn't read {label}.", file=sys.stderr)
            sys.exit(1)

    if Path(args.subtitle).suffix.lower() in VIDEO_EXTS:
        video_of_subs = args.subtitle
        args.subtitle, pick = embedded(
            video_of_subs, args.track, normalize_lang(args.sub_lang), "subtitle track"
        )
        if not args.sub_lang and pick["lang"]:
            args.sub_lang = pick["lang"]
    if Path(args.video).suffix.lower() in SUB_EXTS:
        reference = args.video
    elif args.reference_track:
        which = None if args.reference_track.lower() == "auto" else args.reference_track
        reference, _ = embedded(args.video, which, None, "reference track")

    # 1. Parse subtitles
    entries = parse_subtitle(args.subtitle)
    if not entries:
        print("error: no subtitle entries found", file=sys.stderr)
        sys.exit(1)
    print(f"Parsed {len(entries)} subtitle entries")
    entries, joins = join_discs(entries)
    for i in joins:
        print(
            f"  the times start over at line {i + 1}: two discs' subtitles in "
            "one file. Lining the second up after the first."
        )
    spoken = spoken_lines(entries)
    if len(spoken) < len(entries):
        print(
            f"  {len(entries) - len(spoken)} lines are only sounds, like "
            "[door slams]: lining up on the speech, then moving them with it"
        )
        args.all_entries, args.spoken = entries, spoken
        entries = [entries[i] for i in spoken]

    if reference:
        ref_entries = parse_subtitle(reference)
        if len(ref_entries) < 10:
            print(
                "error: the reference has too few lines to line up with",
                file=sys.stderr,
            )
            sys.exit(1)
        print(
            f"Lining up with {Path(args.video).name if reference == args.video else 'the reference track'} "
            f"({len(ref_entries)} lines): comparing when people speak, so nothing is decoded"
        )
        args.video = reference
        args.reference_film = SubtitleFilm(ref_entries)
        # Another track's lines wander from this one's by up to half a second
        # (that is how translations are timed), so following its unevenness, or
        # sharpening on its line edges, would copy that wobble into the result.
        args.no_refine = True
        found = timing_alignment(
            reference,
            entries,
            args.max_shift,
            try_scales=not args.no_rescale,
            refine=False,
            cuts=not args.no_cuts,
            min_ratio=args.min_peak_ratio,
            film=args.reference_film,
        )
        report_timing(args, entries, found)
        return

    # A track that stops a third of the way in is one disc of a multi-disc rip,
    # not a subtitle file for this film.  Aligning it would succeed on the part
    # it has and leave the rest of the movie silent, so refuse it up front,
    # before spending anything on audio.
    runtime = media_duration(args.video)
    if runtime and args.min_coverage > 0:
        covered = entries[-1]["end"] / runtime
        if covered < args.min_coverage:
            print(
                f"error: these subtitles run out at {fmt_time(entries[-1]['end'])}, "
                f"only {covered:.0%} of the {fmt_time(runtime)} film.\n"
                f"       That is usually one disc of a multi-disc rip. Syncing "
                f"cannot fill in the missing part —\n"
                f"       find a complete file, or pass --min-coverage 0 to align "
                f"the part that is there anyway.",
                file=sys.stderr,
            )
            sys.exit(1)
        if covered < 0.9:
            print(f"  (subtitles reach {covered:.0%} of the runtime)")

    # 2. Resolve languages as far as we can before touching the audio
    audio_lang = normalize_lang(args.audio_lang)
    if args.audio_lang and not audio_lang:
        print(f"error: unknown audio language {args.audio_lang!r}", file=sys.stderr)
        sys.exit(1)

    sub_lang = normalize_lang(args.sub_lang)
    if args.sub_lang and not sub_lang:
        print(f"error: unknown subtitle language {args.sub_lang!r}", file=sys.stderr)
        sys.exit(1)
    if sub_lang is None:
        sub_lang = lang_from_filename(args.subtitle)
        if sub_lang:
            print(f"Guessed subtitle language from filename: {sub_lang}")
    if sub_lang is None:
        sub_lang = detect_subtitle_language(entries)
        if sub_lang:
            print(f"Detected subtitle language from text: {sub_lang}")

    # Whisper needs a task before it transcribes, so if the subtitles are in a
    # known language and the audio is not, we have to sniff the audio first.
    need_probe = args.align == "auto" and audio_lang is None and sub_lang is not None

    duration = args.duration
    if duration is None:
        # Timing alignment correlates speech patterns, and a 60 s window rarely
        # carries enough of them to beat a coincidental match.
        provisional = (
            args.align
            if args.align != "auto"
            else choose_strategy(audio_lang, sub_lang)
        )
        duration = 300.0 if (provisional == "timing" or need_probe) else 60.0

    # 3. Timing alignment reads the whole film off the waveform, so it needs
    # neither a sample window nor Whisper.  Settle it here and skip both.
    early = early_strategy(args.align, audio_lang, sub_lang, HAVE_WHISPER)
    if early == "timing" and not HAVE_WHISPER and args.align == "auto":
        print(
            "openai-whisper is not installed, so aligning on speech timing.\n"
            "  (pip install openai-whisper adds a second check on the words.)"
        )

    if early == "timing":
        print(
            f"Languages: audio={audio_lang or 'n/a'} "
            f"subtitles={sub_lang or 'n/a'}  →  timing alignment"
        )
        print("  (comparing speech rhythm, so no transcription is needed)")
        found = timing_alignment(
            args.video,
            entries,
            args.max_shift,
            try_scales=not args.no_rescale,
            refine=not args.no_refine,
            cuts=not args.no_cuts,
            min_ratio=args.min_peak_ratio,
        )
        report_timing(args, entries, found)
        return

    # 4. Words are the slow part.  Read the speech timing of the whole film
    # first: when it settles the offset beyond doubt, write that and skip
    # Whisper.  Otherwise the words decide, and the film is already heard for
    # the checks that follow.
    reader = (
        FilmReader(args.video)
        if args.align == "auto" or not (args.no_refine or webrtcvad is None)
        else None
    )
    first, first_log = None, ""
    if args.align == "auto":
        print("Checking speech timing first …", flush=True)
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            first = timing_alignment(
                args.video,
                entries,
                args.max_shift,
                try_scales=not args.no_rescale,
                refine=not args.no_refine,
                cuts=not args.no_cuts,
                min_ratio=args.min_peak_ratio,
                film=reader.film(),
            )
        first_log = log.getvalue()
        if timing_is_sure(args, first):
            reader.stop()
            print(first_log, end="")
            print("  (the timing alone is clear, so no transcription is needed)")
            report_timing(args, entries, first)
            return
        print("  not clear enough on its own: checking the words with Whisper")

    def whole_film():
        """Speech timing across the whole film: the first pass, if it ran."""
        if args.align == "auto":
            print(first_log, end="")
            return first
        return timing_alignment(
            args.video,
            entries,
            args.max_shift,
            try_scales=not args.no_rescale,
            refine=not args.no_refine,
            cuts=not args.no_cuts,
            min_ratio=args.min_peak_ratio,
            film=reader.film() if reader is not None else None,
        )

    # Asking for more audio than the file holds leaves
    # a tail of phantom silence that drags the timing correlation flat, so clamp
    # the request to what actually exists before picking where to listen.
    total = media_duration(args.video)
    if total and duration > total:
        duration = max(30.0, total - (args.start or 0.0))
        print(f"Video is only {fmt_time(total)}; using {duration:.0f} s of audio")

    start_s = (
        args.start
        if args.start is not None
        else find_dialogue_region(entries, duration)
    )
    if total and start_s + duration > total:
        start_s = max(0.0, total - duration)
    print(f"Extracting audio @ {fmt_time(start_s)} for {duration} s")

    # 4. Extract audio
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        audio_path = tmp.name

    # The final sharpening reads the whole film, heard above or while Whisper
    # works.
    voice = None if args.no_refine or webrtcvad is None else reader

    # A film suba has seen before: the language Whisper heard in this stretch
    # and what it transcribed are kept, so another subtitle skips Whisper.
    notes = FilmNotes(args.video)
    stretch = f"{args.model}:{start_s:.2f}:{duration:.2f}"
    work = {}

    def sample() -> str:
        if "sample" not in work:
            extract_audio(args.video, start_s, duration, audio_path)
            work["sample"] = audio_path
        return audio_path

    def whisper_model():
        if "model" not in work:
            print(f"Loading Whisper model ({args.model}) …")
            work["model"] = load_whisper(args.model)
        return work["model"]

    def transcribe(task: str, language):
        name = f"whisper:{stretch}:{task}:{language or ''}"
        kept = notes.get(name)
        if kept is not None:
            print("  (transcribed this stretch before: using what suba kept)")
            return kept
        res = whisper_model().transcribe(
            sample(), verbose=False, task=task, language=language
        )
        kept = {
            "language": res.get("language"),
            "segments": [
                {"start": float(g["start"]), "end": float(g["end"]), "text": g["text"]}
                for g in res.get("segments", [])
            ],
            # ffmpeg gives whatever was there, which can be less than asked (a
            # truncated file, a stream that ends early): match on what we got.
            "duration": wav_duration(audio_path),
        }
        notes.put(name, kept)
        return kept

    try:
        # Anything still here needs Whisper: timing alignment already returned.
        segments: list[dict] = []
        result: dict = {}

        if need_probe:
            # The film's language, as Whisper heard it on an earlier run (any
            # stretch: another subtitle picks a slightly different one).
            name = f"language:{args.model}"
            if notes.get(name):
                audio_lang = notes.get(name)
                print(f"Audio language: {audio_lang} (heard on an earlier run)")
            else:
                audio_lang = detect_audio_language(whisper_model(), sample())
                if audio_lang:
                    notes.put(name, audio_lang)
                    print(f"Detected audio language: {audio_lang}")

        strategy = (
            choose_strategy(audio_lang, sub_lang)
            if args.align == "auto"
            else args.align
        )
        print(
            f"Languages: audio={audio_lang or 'auto'} "
            f"subtitles={sub_lang or 'unknown'}  →  {strategy} alignment"
        )

        # The probe may have just revealed a cross-language pair.  Timing reads
        # the waveform, so there is nothing left to transcribe.
        if strategy == "timing":
            print("  (comparing speech rhythm, so no transcription is needed)")
            report_timing(
                args,
                entries,
                whole_film(),
            )
            return

        task = "translate" if strategy == "translate" else "transcribe"
        print(f"Transcribing with Whisper (task={task}) …")
        result = transcribe(task, audio_lang)
        actual = result.get("duration")
        if actual and actual < duration - 0.5:
            print(f"Got {actual:.0f} s of audio (asked for {duration:.0f} s)")
            duration = actual
        detected = result.get("language")
        if audio_lang is None and detected:
            audio_lang = detected
            print(f"Detected audio language: {audio_lang}")

        segments = result.get("segments", [])
        print(f"Got {len(segments)} whisper segments\n")
        for seg in segments:
            print(
                f"  [{seg['start']:7.2f}s – {seg['end']:7.2f}s]  {seg['text'].strip()}"
            )

        if not segments:
            print("error: whisper produced no segments", file=sys.stderr)
            sys.exit(1)

        # Transcribing pins down the audio language, sometimes for the first
        # time.  Comparing text across two languages yields a plausible but
        # wrong offset, so re-decide rather than report nonsense.
        if args.align == "auto" and strategy != "timing" and audio_lang and sub_lang:
            revised = choose_strategy(audio_lang, sub_lang)
            if revised != strategy:
                print(
                    f"\nAudio is {audio_lang} but the subtitles are {sub_lang}"
                    f" — switching to {revised} alignment."
                )
                strategy = revised
                if strategy == "timing":
                    found = whole_film()
                    report_timing(args, entries, found)
                    return
                if strategy == "translate":
                    # Only this path needs Whisper again, to get English out.
                    print("Re-running Whisper (task=translate) …")
                    result = transcribe("translate", audio_lang)
                    segments = result.get("segments", [])
                    if not segments:
                        print(
                            "error: whisper produced no segments",
                            file=sys.stderr,
                        )
                        sys.exit(1)

        # 6. Find the offset: many lines have to agree, not just one.
        sim_fn = token_similarity if strategy == "translate" else text_similarity
        min_sim = args.threshold if args.threshold is not None else LINE_MATCH[strategy]
        matches = line_matches(
            result, entries, start_s, duration, args.max_shift, sim_fn, min_sim
        )
        found = consensus_offset(matches, try_scales=not args.no_rescale)
        if found is None:
            if not matches:
                why = "none of the subtitle lines match what is said in the audio"
            else:
                why = (
                    f"{len(matches)} subtitle lines match the audio, but they "
                    "don't clearly agree on one offset"
                )
            # Whisper can hear too little under a loud score to settle it.  The
            # timing match reads the whole film and has its own refusal gate,
            # which turns down subtitles from other films just the same.
            if args.align == "auto":
                print(f"\n{why[0].upper()}{why[1:]}.")
                print("Trying speech timing across the whole film instead …")
                found = whole_film()
                report_timing(args, entries, found)
                return
            print(
                f"\nerror: {why}.\n"
                "       These subtitles may belong to a different cut or film; "
                "nothing was written."
                + (
                    "\n       Different languages? Pass --audio-lang and --sub-lang."
                    if strategy == "text"
                    else ""
                ),
                file=sys.stderr,
            )
            sys.exit(1)

        def rescaled(scale):
            return [
                {**e, "start": e["start"] * scale, "end": e["end"] * scale}
                for e in entries
            ]

        refined, how = None, ""
        track = voice.result() if voice is not None else None
        if track is not None:
            # Five minutes of lines can't tell 25→24 fps from 25→23.976 fps
            # (0.1% apart), yet over a feature that gap grows to seconds.  The
            # whole film's voice track can: score every frame rate the lines
            # accept and keep the one that fits the film best.
            options = [found]
            if not args.no_rescale:
                options += [
                    c
                    for c in (
                        consensus_offset(matches, scales=[ls])
                        for ls in FRAME_RATE_SCALES
                        if ls[1] != found[1]
                    )
                    if c is not None
                ]
            fits = []
            for c in options:
                got = snap_to_voice(track, 0.0, rescaled(c[1]), c[0])
                if got is not None:
                    fits.append((got[1], c, got))
            if fits:
                _, found, refined = max(fits, key=lambda f: f[0])
                how = "voice activity"

        diff, scale, scale_label, n_agree, n_total, example = found
        sub_entry, wseg = example[3], example[4]
        scaled = rescaled(scale)
        if refined is None and not args.no_refine:
            refined, how = (
                refine_offset(sample(), scaled, diff, start_s, duration),
                "waveform",
            )

        print()
        print("=" * 58)
        print(f"  Lines in agreement: {n_agree} of {n_total} matched")
        if scale != 1.0:
            print(f"  frame-rate conversion detected: {scale_label}")
        print(
            f'  e.g. subtitle  [{fmt_time(sub_entry["start"])}]  "{compress_ws(sub_entry["text"])}"'
        )
        print(
            f'       heard at  [{fmt_time(start_s + wseg["start"])}]  "{wseg["text"].strip()}"'
        )
        if refined is not None:
            new_diff, rscore = refined
            print(
                f"  Refined on {how}: {diff:+.3f} s → {new_diff:+.3f} s "
                f"(correlation {rscore:.3f})"
            )
            diff = new_diff
        elif n_agree < FEW_AGREEING and not args.no_refine:
            # A handful of Whisper lines places the film to within a second or
            # so, and the voice track couldn't sharpen it: not good enough to
            # write.  The whole film's speech timing decides instead.
            print(
                f"\nOnly {n_agree} lines agree and the voice track can't sharpen "
                "them.\nTrying speech timing across the whole film instead …"
            )
            found = whole_film()
            report_timing(args, entries, found)
            return

        # The words matched one minute of the film.  Check the rest of it
        # fits the same offset, and split the file where a scene was cut.
        parts, conflict = [(0, diff)], None
        if track is not None and not args.no_cuts:
            film = voice.film()
            mask = best_mask(film.masks(0.0, film.duration)[1], 0.0, scaled, diff)
            if mask is not None:
                parts, conflict = find_cuts(
                    mask, 0.0, scaled, diff, args.max_shift, args.min_peak_ratio
                )
                whole = _own_offset(mask, 0.0, scaled, diff, args.max_shift)
                if len(parts) == 1 and (
                    conflict is not None
                    or whole is None
                    or abs(whole[0] - diff) > CUT_AGREE
                ):
                    # A sample that straddles a cut can make two offsets look
                    # like one wrong one with a frame-rate stretch.  The timing
                    # search reads the whole film and finds the cut itself.
                    print(
                        "\nThe words fit this offset, but the film as a whole "
                        "doesn't.\nTrying speech timing across the whole film "
                        "instead … (--no-cuts skips this check.)"
                    )
                    found = whole_film()
                    report_timing(args, entries, found)
                    return
                if len(parts) > 1:
                    parts = sharpen_parts(track, 0.0, scaled, parts)
                    describe_cuts(scaled, parts)
        refuse_conflict(diff, conflict)

        warp = None
        if len(parts) == 1 and track is not None and not args.no_refine:
            diff, scale, warp, note = follow_film(track, 0.0, scaled, diff, scale)
            if note is not None:
                print(f"  {note}")
                parts = [(0, diff)]

        announce_offset(parts[0][1])
        if len(parts) > 1:
            announce_cuts(parts)
        write_output(args, entries, parts, scale, warp)

    finally:
        if reader is not None:
            reader.stop()
        if os.path.exists(audio_path):
            os.unlink(audio_path)


if __name__ == "__main__":
    main()
