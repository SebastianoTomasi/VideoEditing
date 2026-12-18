"""The audio of an outing's edit, for riprese_monta.py.

It is built whole, on one timeline: every segment's audio and every sound laid
over it goes to the sample where its frame falls, so nothing can drift from the
picture however many segments there are. Each clip is first brought toward a
common loudness, within limits, so a quiet clip rises without its hiss taking
over; the whole edit is then lightly compressed and brought to -14 LUFS.

The timeline is a file of raw 32-bit float stereo at 48 kHz. Only the standard
library is used: ffmpeg decodes and filters, Python adds where sounds overlap.
"""

from __future__ import annotations

import re
import subprocess
from array import array
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from comune import UserError, run
from riprese_comune import OUTPUT_FPS, Clip, Segment, Sound, atempo, frames

HZ = 48000
SAMPLE_BYTES = 8  # two channels of 32-bit float
RAW_FORMAT = ["-f", "f32le", "-ar", str(HZ), "-ac", "2"]
STEREO = "aformat=sample_fmts=flt:channel_layouts=stereo"

CLIP_LUFS = -20.0  # where each clip is brought, before the whole edit goes to EDIT_LUFS
GAIN_MIN, GAIN_MAX = -8.0, 13.0  # dB
SILENT_LUFS = -70.0  # what ebur128 says of a stretch too quiet or too short to measure

CROSS = HZ // 20  # 0.05 s past a cut on each side: longer brings back pieces of the words cut
CLICK = HZ // 100  # 0.01 s, so a sound that starts or stops at once does not click
LONG = HZ * 8 // 10  # 0.8 s, as long as the picture's fade

EDIT_LUFS = -14.0
GAIN_LAST = 6.0  # dB, the most the whole edit is raised or lowered before its limiter
COMPRESSOR = "acompressor=threshold=-22dB:ratio=2.5:attack=15:release=300:knee=6"
LIMITER = "alimiter=limit=-2.5dB:level=false:attack=5:release=60:latency=1"
# With its shortcuts on (noise in place of sound, intensity stereo, noise shaping) ffmpeg's AAC
# brings back, here and there, peaks past 0 dBFS that the limiter had stopped.
AAC = ["-c:a", "aac", "-b:a", "256k", "-aac_pns", "0", "-aac_is", "0", "-aac_tns", "0", "-ar", "48000"]
WORKERS = 6
MOST_INPUTS = 60  # stretches of a clip measured at once: Windows limits a command line to 32,767 characters


def sample_at(frame: int) -> int:
    """The audio sample where a frame of the edit starts (1601.6 samples a frame)."""
    return round(frame * HZ * 1001 / 30000)


# --- where everything goes -----------------------------------------------------


@dataclass(frozen=True)
class Stretch:
    """A segment's audio on the timeline, in samples."""
    at: int
    samples: int
    start: float  # seconds of the clip
    fade_in: int = CLICK  # 0 where the clip simply goes on from the segment before
    fade_out: int = CLICK
    sound: int = 0  # samples with sound, silence after them; fewer than samples only before something muted


def goes_on(a: Segment, b: Segment) -> bool:
    """Whether b continues a, as when a piece is split in Shotcut: then nothing must be heard there."""
    return (a.clip == b.clip and a.speed == b.speed == 1 and frames(a.end) == frames(b.start)
            and a.audio == b.audio and a.volume == b.volume and not a.fades_out and not b.fades_in)


def _muted(segments: list[Segment]) -> dict[str, list[tuple[float, float]]]:
    """The stretches of each clip that are muted in the edit, in seconds of the clip."""
    out: dict[str, list[tuple[float, float]]] = {}
    for s in segments:
        if s.audio == "muto":
            out.setdefault(s.clip, []).append((s.first_moment, s.last_moment))
    return out


def _first_muted(muted: list[tuple[float, float]], start: float, end: float) -> float | None:
    """Where the first muted stretch met between two times of a clip begins, None if there is none."""
    met = [max(a, start) for a, b in muted if a < end - 1e-6 and b > start + 1e-6]
    return min(met) if met else None


def _edge(segment: Segment, neighbor: Segment | None, continues: bool, long_fade: bool,
          has_room: bool) -> tuple[int, int]:
    """How far a segment's audio goes past one of its cuts, and its fade there, in samples."""
    if long_fade:
        return 0, LONG
    # nothing goes past the edge of a muted segment: what was muted starts right there
    if neighbor is None or neighbor.audio == "muto":
        return 0, CLICK
    if continues:
        return 0, 0
    if segment.speed == 1 and has_room:
        return CROSS, 2 * CROSS
    return 0, CLICK


def lay_out(segments: list[Segment], clips: dict[str, Clip]) -> list[Stretch | None]:
    """Where each segment's audio goes, None for a muted one. Cuts between two heard segments cross-fade.

    Audio taken from past a segment's end, by a cross-fade or by the ambient
    sound of a slowed segment, never enters a stretch muted anywhere in the edit.
    """
    out: list[Stretch | None] = []
    muted = _muted(segments)
    frame = 0
    for i, s in enumerate(segments):
        first, last = sample_at(frame), sample_at(frame + s.frames)
        frame += s.frames
        if s.audio == "muto":
            out.append(None)
            continue
        before = segments[i - 1] if i else None
        after = segments[i + 1] if i + 1 < len(segments) else None
        start, past, beyond = s.first_moment, CROSS / HZ, muted.get(s.clip, [])
        early, fade_in = _edge(s, before, before is not None and goes_on(before, s), s.fades_in,
                               start >= past and _first_muted(beyond, start - past, start) is None)
        late, fade_out = _edge(s, after, after is not None and goes_on(s, after), s.fades_out,
                               s.last_moment + past <= clips[s.clip].duration
                               and _first_muted(beyond, s.last_moment, s.last_moment + past) is None)
        samples = sound = early + last - first + late
        if s.audio == "ambiente" and s.speed < 1:
            stop = _first_muted(beyond, s.last_moment, start + samples / HZ)
            if stop is not None:
                sound, fade_out = round((stop - start) * HZ) + early, CLICK
        out.append(Stretch(at=first - early, samples=samples, start=start - early / HZ,
                           fade_in=min(fade_in, sound), fade_out=min(fade_out, sound), sound=sound))
    return out


def placed_sounds(segments: list[Segment]) -> list[tuple[int, Sound, int]]:
    """Every sound with the frame of the edit where it starts, and the index of the segment under its middle."""
    ends, total = [], 0
    for s in segments:
        total += s.frames
        ends.append(total)
    out = []
    for s, end in zip(segments, ends):
        for sound in s.sounds:
            at = end - s.frames + frames(sound.at)
            middle = at + sound.frames / 2
            under = next((i for i, e in enumerate(ends) if middle < e), len(segments) - 1)
            out.append((at, sound, under))
    return out


# --- loudness -------------------------------------------------------------------


def heard(segments: list[Segment]) -> dict[str, list[tuple[float, float]]]:
    """The stretches of each clip that are heard in the edit: start and length in seconds."""
    out: dict[str, list[tuple[float, float]]] = {}
    for s in segments:
        if s.audio != "muto":
            length = s.end - s.start if s.audio == "originale" else s.out_duration
            out.setdefault(s.clip, []).append((s.start, length))
        for sound in s.sounds:
            if sound.clip:
                out.setdefault(sound.clip, []).append((sound.start, sound.end - sound.start))
    return out


def clip_gain(lufs: float) -> float:
    """The dB that bring a clip toward CLIP_LUFS, within the limits; none for a clip with nothing to measure."""
    if lufs <= SILENT_LUFS:
        return 0.0
    return round(min(GAIN_MAX, max(GAIN_MIN, CLIP_LUFS - lufs)), 1)


def gain_under(index: int, segments: list[Segment], gains: dict[str, float]) -> float:
    """The gain a sound follows: that of the clip under it, or of the nearest one heard if that never is.

    The user set the sound's volume in Shotcut against what is heard around it.
    """
    nearest = sorted(range(len(segments)), key=lambda i: abs(i - index))
    return next((gains[segments[i].clip] for i in nearest if segments[i].clip in gains), 0.0)


def measure(args: list[str], what: str) -> float:
    """The integrated loudness (LUFS) of what an ffmpeg command, ending in an ebur128 filter, plays."""
    result = run(["ffmpeg", "-hide_banner", "-nostats", *args, "-f", "null", "-"])
    found = re.findall(r"I:\s+(-?[\d.]+|-inf|nan) LUFS", result.stderr)
    if result.returncode != 0 or not found:
        raise UserError(f"volume di {what} non misurato: {result.stderr.strip()[-500:]}")
    return float(found[-1]) if found[-1] not in ("-inf", "nan") else SILENT_LUFS


def clip_gains(segments: list[Segment], sources: dict[str, Path]) -> dict[str, float]:
    def gain(item: tuple[str, list[tuple[float, float]]]) -> tuple[str, float]:
        number, stretches = item
        stretches = sorted(stretches, key=lambda x: x[1])[-MOST_INPUTS:]  # the longest say enough
        args, graph = [], ""
        for i, (start, length) in enumerate(stretches):
            args += ["-vn", "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(sources[number])]
            graph += f"[{i}:a:0]aresample={HZ},{STEREO}[x{i}];"
        graph += "".join(f"[x{i}]" for i in range(len(stretches)))
        graph += f"concat=n={len(stretches)}:v=0:a=1,ebur128=framelog=quiet[o]"
        return number, clip_gain(measure([*args, "-filter_complex", graph, "-map", "[o]"], f"clip {number}"))

    with ThreadPoolExecutor(WORKERS) as pool:
        return dict(pool.map(gain, heard(segments).items()))


# --- building the timeline --------------------------------------------------------


def _fades(samples: int, fade_in: int, fade_out: int) -> list[str]:
    out = []
    if fade_in:
        out.append(f"afade=t=in:ss=0:ns={fade_in}:curve=qsin")
    if fade_out:
        out.append(f"afade=t=out:ss={samples - fade_out}:ns={fade_out}:curve=qsin")
    return out


def stretch_command(s: Segment, stretch: Stretch, source: Path, gain: float) -> list[str]:
    """Print a segment's audio as raw samples, exactly as many as its stretch has."""
    follows = s.speed if s.audio == "originale" else 1.0  # ambient audio stays at normal speed
    volume = s.volume if s.volume is not None else (1.0 if s.audio == "originale" else 0.6)
    filters = [f"aresample={HZ}:first_pts=0", STEREO]
    if follows != 1:
        filters.append(atempo(follows))
    filters += [f"volume={gain}dB", f"volume={volume}", "apad", f"atrim=end_sample={stretch.sound}",
                *_fades(stretch.sound, stretch.fade_in, stretch.fade_out)]
    if stretch.sound < stretch.samples:
        filters += ["apad", f"atrim=end_sample={stretch.samples}"]
    return _raw(source, stretch.start, stretch.samples / HZ * follows + 0.2, filters)


def sound_command(sound: Sound, source: Path, samples: int, gain: float) -> list[str]:
    filters = [f"aresample={HZ}:first_pts=0", STEREO, f"volume={gain}dB", "apad",
               f"atrim=end_sample={samples}", *_fades(samples, min(CLICK, samples), min(CLICK, samples))]
    return _raw(source, frames(sound.start) / OUTPUT_FPS, samples / HZ + 0.2, filters)


def _raw(source: Path, start: float, length: float, filters: list[str]) -> list[str]:
    return ["ffmpeg", "-v", "error", "-vn", "-ss", f"{start:.6f}", "-t", f"{length:.4f}", "-i", str(source),
            "-map", "0:a:0", "-af", ",".join(filters), "-f", "f32le", "-"]


def _samples(command: list[str], samples: int, what: str) -> bytes:
    result = subprocess.run(command, capture_output=True)
    if result.returncode != 0:
        raise UserError(f"audio di {what} non riuscito: {result.stderr.decode('utf-8', 'replace').strip()[-500:]}")
    if len(result.stdout) != samples * SAMPLE_BYTES:
        raise UserError(f"audio di {what}: {len(result.stdout) // SAMPLE_BYTES} campioni invece di {samples}")
    return result.stdout


def add_at(timeline: BinaryIO, at: int, data: bytes) -> None:
    """Add samples to those already on the timeline, dropping what falls outside it."""
    if at < 0:
        data, at = data[-at * SAMPLE_BYTES:], 0
    timeline.seek(at * SAMPLE_BYTES)
    under = array("f", timeline.read(len(data)))
    over = array("f", data[:len(under) * under.itemsize])
    timeline.seek(at * SAMPLE_BYTES)
    timeline.write(array("f", map(float.__add__, under, over)).tobytes())


def build(segments: list[Segment], clips: dict[str, Clip], clip_folder: Path, video: Path, output: Path) -> None:
    """Write the whole edit's audio, as long as its frames to the sample."""
    sources = {number: clip_folder / clip.name for number, clip in clips.items()}
    gains = clip_gains(segments, sources)
    stretches = lay_out(segments, clips)
    total = sample_at(sum(s.frames for s in segments))

    def piece(i: int) -> bytes:
        s, stretch = segments[i], stretches[i]
        return _samples(stretch_command(s, stretch, sources[s.clip], gains[s.clip]), stretch.samples,
                        f"segmento {i} (clip {s.clip})")

    audible = [i for i, stretch in enumerate(stretches) if stretch is not None]
    with output.open("w+b") as timeline, ThreadPoolExecutor(WORKERS) as pool:
        timeline.truncate(total * SAMPLE_BYTES)
        # a few at a time: an hour of samples would not fit in memory
        for k in range(0, len(audible), WORKERS):
            batch = audible[k:k + WORKERS]
            for i, data in zip(batch, pool.map(piece, batch)):
                # only its first samples can fall on what the segments before wrote
                edge = min(2 * CROSS * SAMPLE_BYTES, len(data))
                add_at(timeline, stretches[i].at, data[:edge])
                timeline.seek(stretches[i].at * SAMPLE_BYTES + edge)
                timeline.write(data[edge:])
        for at, sound, under in placed_sounds(segments):
            gain = round(sound.gain + gain_under(under, segments, gains), 2)
            samples = min(sample_at(at + sound.frames), total) - sample_at(at)
            source = sources[sound.clip] if sound.clip else video / sound.file
            add_at(timeline, sample_at(at), _samples(sound_command(sound, source, samples, gain), samples,
                                                     f"suono {sound.label}"))
        timeline.truncate(total * SAMPLE_BYTES)


def finish(gain: float) -> str:
    """The last filters of the edit's audio: what is missing to EDIT_LUFS, then the limiter.

    At 192 kHz the limiter also catches the peaks between samples.
    """
    return f"aresample=192000,volume={gain:.1f}dB,{LIMITER}"


def next_gain(gain: float, lufs: float) -> float | None:
    """The gain to try after one that gave lufs, None when it is close enough or there is nothing to raise."""
    if lufs <= SILENT_LUFS or abs(EDIT_LUFS - lufs) < 0.3:
        return None
    return round(max(-GAIN_LAST, min(GAIN_LAST, gain + EDIT_LUFS - lufs)), 1)


def level(timeline: Path, leveled: Path) -> str:
    """Compress and normalize the whole edit into another raw file; return the filters that finish it.

    loudnorm alone lets peaks past 0 dBFS, and the limiter that stops them takes
    some loudness away: the gain that gives it back is found by measuring, which
    is quick, while loudnorm, the slow filter, runs once.
    """
    result = run(["ffmpeg", "-v", "error", "-y", *RAW_FORMAT, "-i", str(timeline), "-af",
                  f"{COMPRESSOR},loudnorm=I={EDIT_LUFS:g}:TP=-2:LRA=9", *RAW_FORMAT, str(leveled)])
    if result.returncode != 0:
        raise UserError(f"volume del montaggio non riuscito: {result.stderr.strip()[-500:]}")
    gain = 0.0
    for _ in range(3):
        lufs = measure([*RAW_FORMAT, "-i", str(leveled), "-af", finish(gain) + ",ebur128=framelog=quiet"],
                       "montaggio")
        better = next_gain(gain, lufs)
        if better is None:
            break
        gain = better
    return finish(gain)
