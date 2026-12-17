"""Render the edit of an outing from segmenti.json.

    python scripts/riprese_monta.py <video folder> [--qualita anteprima|finale]
        [--stima] [--solo 3,7]

segmenti.json is a list of segments, or an object with "segmenti" and
"senza_rotazione" (clip numbers whose rotation metadata is wrong). A segment:

    {"clip": "026", "da": 12.0, "a": 40.0, "velocita": 1,
     "audio": "originale" | "ambiente" | "muto", "volume": 1.0,
     "scritta": "small text, bottom left, first 5 s",
     "titolo": "LARGE TITLE\\nsecond line", "luce": 0.2,
     "dissolvenza": "entrata" | "uscita" | "entrambe"}

velocita > 1 speeds up, < 1 slows down (only as far as the clip's frame rate
allows). Audio "originale" follows the speed; "ambiente" takes the clip's
audio at normal speed from "da"; "muto" is silence. luce lifts dark clips
(0-0.5). HDR clips are converted to SDR.

--stima checks every segment against clip.json and prints the length.
anteprima writes montaggio-anteprima.mp4 (1080p H.264), finale montaggio.mp4
(2160p HEVC); both on the GPU (NVENC), with the audio at -14 LUFS. Segments
already rendered with the same settings are reused; --solo renders again only
the ones given. montaggio.json maps each segment to its time in the edit.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from comune import UserError, fmt, main_wrapper, run  # noqa: E402
from riprese_comune import (  # noqa: E402
    EDIT, EDIT_MAP, FONT, PREVIEW, SEGMENTS, check_segments, edit_map, parse_segments, read_clips,
    segment_command,
)

TITLE_FONT_FILE = Path(__file__).resolve().parents[1] / "canale" / "font" / "Anton-Regular.ttf"
QUALITY = {
    "anteprima": {"w": 1920, "h": 1080, "cq": 26, "codec": "h264_nvenc", "out": PREVIEW},
    "finale": {"w": 3840, "h": 2160, "cq": 19, "codec": "hevc_nvenc", "out": EDIT},
}
# changing how a segment is rendered changes this, so segments rendered before are made again
# (2: a wrong rotation flag no longer stays in the output)
RENDER_VERSION = 2


def ffmpeg_path(path: Path) -> str:
    return path.as_posix().replace(":", "\\:")


def render_plan(names: list[str], signatures: list[str], old: dict, exists: list[bool],
                only: set[int] | None) -> tuple[list[int], dict]:
    """Which segments to render, and the signatures to keep for next time.

    A segment is rendered when its file is missing, when it is in --solo, or,
    without --solo, when its settings changed. One left out by --solo keeps its
    old signature, so a later run still renders it if it changed.
    """
    redo, kept = [], {}
    for i, (name, signature) in enumerate(zip(names, signatures)):
        changed = old.get(name) != signature
        if not exists[i] or (i in only if only is not None else changed):
            redo.append(i)
            kept[name] = signature
        elif name in old:
            kept[name] = old[name]
    return redo, kept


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
    problems = check_segments(segments, clips)
    if problems:
        raise UserError("segmenti da correggere:\n" + "\n".join(problems))
    total = sum(s.out_duration for s in segments)
    print(f"{len(segments)} segmenti, {fmt(total)}")
    if args.stima:
        return

    quality = QUALITY[args.qualita]
    title_font = ffmpeg_path(TITLE_FONT_FILE) if TITLE_FONT_FILE.exists() else FONT
    work = folder / "segmenti_tmp" / args.qualita
    work.mkdir(parents=True, exist_ok=True)
    only = {int(x) for x in args.solo.split(",")} if args.solo else None
    signatures_path = work / "firme.json"
    old = json.loads(signatures_path.read_text(encoding="utf-8")) if signatures_path.exists() else {}
    outputs = [work / f"{i:03d}.mp4" for i in range(len(segments))]
    signatures = [json.dumps([RENDER_VERSION, repr(s), s.clip in unrotated], ensure_ascii=False)
                  for s in segments]
    redo, new = render_plan([o.name for o in outputs], signatures, old, [o.exists() for o in outputs], only)
    for i in redo:
        s, output = segments[i], outputs[i]
        clip = clips[s.clip]
        print(f"  segmento {i}: clip {s.clip} {s.start}–{s.end}", flush=True)
        # a segment stopped halfway must not take the place of the good one
        partial = output.with_name(output.stem + ".parziale.mp4")
        cmd = segment_command(s, clip, clip_folder / clip.name, s.clip in unrotated, quality,
                              FONT, title_font, partial)
        result = run(cmd)
        if result.returncode != 0:
            raise UserError(f"segmento {i} non riuscito: {result.stderr.strip()[-800:]}")
        partial.replace(output)
    # absolute: the concat demuxer reads a relative path from the list's own folder
    listing = [f"file '{o.resolve().as_posix()}'" for o in outputs]
    signatures_path.write_text(json.dumps(new, ensure_ascii=False, indent=0), encoding="utf-8")
    (work / "lista.txt").write_text("\n".join(listing), encoding="utf-8")

    target = folder / quality["out"]
    temporary = target.with_suffix(".tmp.mp4")
    result = run([
        "ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(work / "lista.txt"),
        "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "192k",
        "-ar", "48000", "-movflags", "+faststart", str(temporary),
    ])
    if result.returncode != 0:
        raise UserError(f"unione dei segmenti non riuscita: {result.stderr.strip()[-800:]}")
    try:
        temporary.replace(target)
    except PermissionError:
        raise UserError(f"non riesco a sostituire {target.name}: è aperto in un player? Il nuovo è in {temporary.name}")
    (folder / EDIT_MAP).write_text(json.dumps(edit_map(segments), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"fatto: {target.name}, {fmt(total)}")


if __name__ == "__main__":
    main_wrapper(main)
