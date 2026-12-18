"""Prepare the clips of an outing (GoPro, phone) for the agent.

    python scripts/riprese_prepara.py <clip folder> <video folder> [--ogni 10]

Reads every .mp4 and .mov in the clip folder, in the order of their names,
without moving or changing them, and writes into the video folder:
- clip.json: length, format, HDR, rotation, and where each clip's audio
  starts in the joined audio;
- audio-tutte-le-clip.wav: the audio of every clip in a row, to transcribe
  once instead of once per clip;
- fotogrammi/foglio_NN.jpg: one frame every --ogni seconds (at least three a
  clip), labelled with clip number and time, 25 to a sheet.
It prints one line per clip. Frames already extracted are kept.
"""

from __future__ import annotations

import argparse
import math
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from comune import UserError, main_wrapper, run  # noqa: E402
from riprese_comune import (  # noqa: E402
    JOINED_AUDIO, clip_line, list_clips, probe_clip, write_clips,
)

FONT = "C\\:/Windows/Fonts/arial.ttf"
FRAME_W, FRAME_H = 384, 216
PER_SHEET = 25
MAX_FRAMES_PER_CLIP = 24


def frame_times(duration: float, every: float) -> list[float]:
    count = min(MAX_FRAMES_PER_CLIP, max(3, math.ceil(duration / every)))
    return [duration * (i + 0.5) / count for i in range(count)]


def sheet_layout(count: int) -> str:
    return "|".join(f"{(i % 5) * FRAME_W}_{(i // 5) * FRAME_H}" for i in range(count))


def check(result, what: str) -> None:
    if result.returncode != 0:
        raise UserError(f"{what}: {result.stderr.strip()[-500:]}")


def wav_duration(path: Path) -> float:
    result = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)])
    check(result, f"ffprobe su {path.name}")
    return float(result.stdout.strip())


def join_audio(paths: list[Path], output: Path, work: Path) -> list[float]:
    """Write the joined mono 16 kHz audio; return where each clip starts in it."""
    starts, t, lines = [], 0.0, []
    for i, path in enumerate(paths):
        wav = work / f"{i:04d}.wav"
        check(run(["ffmpeg", "-v", "error", "-y", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", str(wav)]),
              f"audio di {path.name}")
        starts.append(round(t, 3))
        t += wav_duration(wav)
        lines.append(f"file '{wav.as_posix()}'")
    listing = work / "lista.txt"
    listing.write_text("\n".join(lines), encoding="utf-8")
    check(run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
               "-c", "copy", str(output)]), "unione dell'audio")
    return starts


def contact_sheets(paths: list[Path], durations: list[float], every: float, folder: Path) -> int:
    frames_dir = folder / "fotogrammi"
    single = frames_dir / "singoli"
    single.mkdir(parents=True, exist_ok=True)
    frames = []
    for path, duration in zip(paths, durations):
        number = path.stem.split()[0]
        for t in frame_times(duration, every):
            frame = single / f"{number}_{int(t):05d}.jpg"
            if not frame.exists():
                label = f"{number}  {int(t) // 60}\\:{int(t) % 60:02d}"
                check(run([
                    "ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1",
                    "-vf", f"scale={FRAME_W}:{FRAME_H},drawtext=fontfile='{FONT}':text='{label}'"
                    ":x=4:y=4:fontsize=20:fontcolor=yellow:box=1:boxcolor=black@0.7",
                    "-q:v", "4", str(frame),
                ]), f"fotogramma di {path.name} a {t:.0f} s")
            frames.append(frame)
    sheets = 0
    for first in range(0, len(frames), PER_SHEET):
        chunk = frames[first:first + PER_SHEET]
        cmd = ["ffmpeg", "-v", "error", "-y"]
        for frame in chunk:
            cmd += ["-i", str(frame)]
        if len(chunk) == 1:
            graph = "[0:v]null[o]"
        else:
            inputs = "".join(f"[{i}:v]" for i in range(len(chunk)))
            graph = f"{inputs}xstack=inputs={len(chunk)}:layout={sheet_layout(len(chunk))}:fill=gray[o]"
        cmd += ["-filter_complex", graph, "-map", "[o]", "-q:v", "3",
                str(frames_dir / f"foglio_{first // PER_SHEET:02d}.jpg")]
        check(run(cmd), "foglio di fotogrammi")
        sheets += 1
    return sheets


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepara le clip di un'uscita per il montaggio.")
    parser.add_argument("clip", type=Path, help="cartella delle clip, che restano lì")
    parser.add_argument("video", type=Path, help="cartella del video in videos/")
    parser.add_argument("--ogni", type=float, default=10.0, help="secondi tra due fotogrammi")
    args = parser.parse_args()

    paths = list_clips(args.clip)
    clips = [probe_clip(p) for p in paths]
    args.video.mkdir(parents=True, exist_ok=True)
    audio = args.video / JOINED_AUDIO
    with tempfile.TemporaryDirectory() as work:
        starts = join_audio(paths, audio, Path(work))
    clips = [replace(c, audio_start=s) for c, s in zip(clips, starts)]
    write_clips(args.video, args.clip.resolve(), clips)
    sheets = contact_sheets(paths, [c.duration for c in clips], args.ogni, args.video)

    for clip in clips:
        print(clip_line(clip))
    total = sum(c.duration for c in clips)
    print(f"\n{len(clips)} clip, {int(total // 60)} min; {sheets} fogli in fotogrammi/; audio in {audio.name}")


if __name__ == "__main__":
    main_wrapper(main)
