"""Render the edit of an outing from segmenti.json.

    python scripts/riprese_monta.py <video folder> [--qualita anteprima|finale]
        [--stima] [--solo 3,7]

segmenti.json is a list of segments, or an object with "segmenti" and
"senza_rotazione" (clip numbers whose rotation metadata is wrong). A segment:

    {"clip": "026", "da": 12.0, "a": 40.0, "velocita": 1,
     "audio": "originale" | "ambiente" | "muto", "volume": 1.0,
     "scritta": "small text, bottom left, first 5 s",
     "titolo": "LARGE TITLE\\nsecond line", "luce": 0.2,
     "dissolvenza": "entrata" | "uscita" | "entrambe",
     "suoni": [{"file": "Suoni/risata.wav", "inizio": 0.5, "da": 0, "a": 1.2,
                "guadagno": -4}]}

velocita > 1 speeds up, < 1 slows down (only as far as the clip's frame rate
allows). Audio "originale" follows the speed; "ambiente" takes the clip's
audio at normal speed from "da"; "muto" is silence. luce lifts dark clips
(0-0.5). HDR clips are converted to SDR.

suoni are sounds laid over the edit: a file (absolute, or relative to the
video folder) or, with "clip" in place of "file", the audio of a clip. The
stretch da-a of the file, in seconds, starts "inizio" seconds after its segment
does and may run over the next ones; guadagno is in dB. To cover a word, give
it a segment of its own with "audio": "muto" and the sound.

--stima checks every segment against clip.json and prints the length.
anteprima writes montaggio-anteprima.mp4 (1080p H.264), finale montaggio.mp4
(2160p HEVC); both on the GPU (NVENC), in TV range bt709. The audio is built
anew each time, with every clip brought toward the same loudness and the whole
at -14 LUFS. A segment whose frames were already rendered is reused, wherever
it is in the list, also after a render stopped halfway; --solo renders only the
ones given, again if they were done, and joins nothing while others are
missing. montaggio.json maps each segment to its time in the edit.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from comune import UserError, fmt, main_wrapper, run  # noqa: E402
from riprese_audio import AAC, RAW_FORMAT, build, level  # noqa: E402
from riprese_comune import (  # noqa: E402
    EDIT, EDIT_MAP, FONT, OUTPUT_FPS, PREVIEW, SEGMENTS, Clip, Segment, check_segments, edit_map,
    parse_segments, read_clips, segment_command,
)

TITLE_FONT_FILE = Path(__file__).resolve().parents[1] / "canale" / "font" / "Anton-Regular.ttf"
QUALITY = {
    "anteprima": {"w": 1920, "h": 1080, "cq": 26, "codec": "h264_nvenc", "out": PREVIEW},
    "finale": {"w": 3840, "h": 2160, "cq": 19, "codec": "hevc_nvenc", "out": EDIT},
}
RENDERED = re.compile(r".+-[0-9a-f]{16}(\.parziale)?\.mp4")  # the names segment_file gives


def ffmpeg_path(path: Path) -> str:
    return path.as_posix().replace(":", "\\:")


def segment_file(s: Segment, clip: Clip, unrotated: bool, quality: dict, title_font: str) -> str:
    """The name of a segment's rendered file, made from the command that renders it.

    The same frames have the same name wherever the segment is in the list, and a
    change in how segments are rendered changes every name. Folders are left out,
    so moving the clips renders nothing again.
    """
    cmd = segment_command(s, clip, Path(clip.name), unrotated, quality, FONT,
                          title_font.rsplit("/", 1)[-1], Path("segmento.mp4"))
    return f"{s.clip}-{hashlib.sha256(json.dumps(cmd).encode()).hexdigest()[:16]}.mp4"


def render_plan(names: list[str], done: set[str], only: set[int] | None) -> list[int]:
    """Which segments to render: those without a file or, with --solo, the ones given.

    Two segments with the same frames share a file, rendered once.
    """
    first: dict[str, int] = {}
    for i, name in enumerate(names):
        if i in only if only is not None else name not in done:
            first.setdefault(name, i)
    return list(first.values())


def clean(work: Path, used: set[str]) -> None:
    """Delete the rendered segments the edit no longer uses, and nothing this script did not name."""
    for path in work.glob("*.mp4"):
        if path.name not in used and RENDERED.fullmatch(path.name):
            try:
                path.unlink()
            except PermissionError:  # open in a player: it goes the next time
                pass


def check_frames(path: Path, expected: int, what: str) -> None:
    """A segment a frame short or long would move everything after it away from its audio."""
    result = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=nb_frames",
                  "-of", "default=nw=1:nk=1", str(path)])
    if result.stdout.strip() != str(expected):
        raise UserError(f"{what}: {result.stdout.strip() or 'nessuno'} fotogrammi invece di {expected}. "
                        "Il video della clip finisce forse prima del suo audio: accorcia il segmento.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Monta le riprese di un'uscita da segmenti.json.")
    parser.add_argument("video", type=Path, help="cartella del video in videos/")
    parser.add_argument("--qualita", default="anteprima", choices=QUALITY)
    parser.add_argument("--stima", action="store_true", help="controlla i segmenti e stampa la durata")
    parser.add_argument("--solo", help="indici dei segmenti da rifare, per esempio 3,7")
    args = parser.parse_args()

    folder = args.video
    clip_folder, clips = read_clips(folder)
    path = folder / SEGMENTS
    if not path.exists():
        raise UserError(f"manca {path}")
    segments, unrotated = parse_segments(json.loads(path.read_text(encoding="utf-8")))
    problems = check_segments(segments, clips, folder)
    if problems:
        raise UserError("segmenti da correggere:\n" + "\n".join(problems))
    total = sum(s.frames for s in segments) / OUTPUT_FPS
    print(f"{len(segments)} segmenti, {fmt(total)}")
    if args.stima:
        return

    quality = QUALITY[args.qualita]
    title_font = ffmpeg_path(TITLE_FONT_FILE) if TITLE_FONT_FILE.exists() else FONT
    work = folder / "segmenti_tmp" / args.qualita
    work.mkdir(parents=True, exist_ok=True)
    only = {int(x) for x in args.solo.split(",")} if args.solo else None
    outputs = [work / segment_file(s, clips[s.clip], s.clip in unrotated, quality, title_font) for s in segments]
    redo = render_plan([o.name for o in outputs], {p.name for p in work.glob("*.mp4")}, only)
    print(f"  segmenti da fare: {len(redo)}", flush=True)
    for i in redo:
        s, output = segments[i], outputs[i]
        clip = clips[s.clip]
        print(f"  segmento {i}: clip {s.clip} {s.start}–{s.end}", flush=True)
        # a file with its final name is a finished segment, so one stopped halfway has another
        partial = output.with_name(output.stem + ".parziale.mp4")
        cmd = segment_command(s, clip, clip_folder / clip.name, s.clip in unrotated, quality,
                              FONT, title_font, partial)
        result = run(cmd)
        if result.returncode != 0:
            raise UserError(f"segmento {i} non riuscito: {result.stderr.strip()[-800:]}")
        check_frames(partial, s.frames, f"segmento {i} (clip {s.clip})")
        partial.replace(output)
    missing = [str(i) for i, o in enumerate(outputs) if not o.exists()]
    if missing:
        print(f"segmenti ancora da fare: {', '.join(missing)}. Rilancia senza --solo per unire il montaggio")
        return
    # absolute: the concat demuxer reads a relative path from the list's own folder
    listing = [f"file '{o.resolve().as_posix()}'" for o in outputs]
    (work / "lista.txt").write_text("\n".join(listing), encoding="utf-8")

    print("  audio", flush=True)
    timeline, audio = work / "audio.f32", work / "audio-livellato.f32"
    build(segments, clips, clip_folder, folder, timeline)
    last_filters = level(timeline, audio)
    target = folder / quality["out"]
    temporary = target.with_suffix(".tmp.mp4")
    result = run([
        "ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(work / "lista.txt"),
        *RAW_FORMAT, "-i", str(audio), "-map", "0:v", "-map", "1:a",
        "-c:v", "copy", "-af", last_filters, *AAC, "-movflags", "+faststart", str(temporary),
    ])
    if result.returncode != 0:
        raise UserError(f"unione dei segmenti non riuscita: {result.stderr.strip()[-800:]}")
    for raw in (timeline, audio):  # a gigabyte each for 45 minutes
        raw.unlink()
    try:
        temporary.replace(target)
    except PermissionError:
        raise UserError(f"non riesco a sostituire {target.name}: è aperto in un player? Il nuovo è in {temporary.name}")
    (folder / EDIT_MAP).write_text(json.dumps(edit_map(segments), ensure_ascii=False, indent=1), encoding="utf-8")
    clean(work, {o.name for o in outputs})
    print(f"fatto: {target.name}, {fmt(total)}")


if __name__ == "__main__":
    main_wrapper(main)
