"""Let the user cut the footage of an outing in Shotcut.

    python scripts/riprese_shotcut.py <video folder> copie
    python scripts/riprese_shotcut.py <video folder> crea [--forza]
    python scripts/riprese_shotcut.py <video folder> leggi

copie: a working copy of every clip in copie-shotcut/, light enough for Shotcut
to play smoothly: 1280x720 H.264 at 29.97 fps, upright (the clips in
"senza_rotazione" of segmenti.json are read without their rotation flag), HDR
converted to SDR, a keyframe every half second. Each frame shows the clip's
number and its time in the clip and, when the clip's name has it, the time of
day. A copy keeps the clip's timing, so a time in the copy is the same time in
the clip. Copies already made with the same settings are kept.

crea: montaggio.mlt, a Shotcut project with segmenti.json on track V1 (a
segment sped up or slowed down gets Shotcut's speed) and every clip whole in
the Playlist, to bring back a stretch. It never overwrites a project: with
--forza it first keeps it as montaggio-<n>.mlt.

leggi: segmenti.json from the project the user saved, the previous one kept as
segmenti-<n>.json. Each piece keeps the audio, volume, and light of the
segment it comes from; that segment's caption, title, and fade-in go to its
first piece and its fade-out to its last. A transition becomes a straight cut
in its middle. It reports what the edit leaves out (gaps, other tracks,
filters, captions whose piece was removed) and refuses to read a project that
Shotcut has unsaved changes to.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parent))

from comune import UserError, fmt, main_wrapper, run  # noqa: E402
from riprese_comune import (  # noqa: E402
    FONT, HDR_TO_SDR, SEGMENTS, Clip, Segment, check_segments, escape_text, ignore_rotation,
    parse_segments, read_clips,
)

COPIES = "copie-shotcut"
PROJECT = "montaggio.mlt"
FPS = 30000 / 1001
COPY_W, COPY_H = 1280, 720
# changing how copies are made changes this, so old copies are made again
COPY_VERSION = 1
_STAMP = re.compile(r"(\d{4})-(\d{2})-(\d{2}) (\d{2})-(\d{2})-(\d{2})")


# --- working copies ---------------------------------------------------------------


def copy_name(clip: Clip) -> str:
    """The copy has the clip's name, so Shotcut shows it and its first word is the clip number."""
    return Path(clip.name).stem + ".mp4"


def clip_start(name: str) -> datetime | None:
    """The time of day a clip starts, from a name like '017 2026-12-11 17-41-55 GX013115.MP4'."""
    match = _STAMP.search(name)
    return datetime(*(int(x) for x in match.groups())) if match else None


def on_gpu(clip: Clip, unrotated: bool) -> bool:
    """Whether the frames can stay on the GPU until scaled: not for HDR, which is
    converted on the CPU, nor for a clip ffmpeg turns upright, since its rotation
    runs on the CPU. On the GPU a GoPro 4K 120 fps clip copies at about 6 times
    real time, against 2 when its frames come down to the CPU first."""
    return not clip.hdr and (clip.rotation == 0 or unrotated)


def copy_filter(clip: Clip, gpu: bool, font: str = FONT) -> str:
    steps = []
    if clip.hdr:
        steps += [f"zscale=tin={clip.transfer}:min=bt2020nc:pin=bt2020:" + HDR_TO_SDR[0].split("=", 1)[1]]
        steps += HDR_TO_SDR[1:]
    steps.append("fps=30000/1001")
    if gpu:
        steps += [f"scale_cuda={COPY_W}:{COPY_H}:force_original_aspect_ratio=decrease", "hwdownload", "format=nv12"]
    else:
        steps.append(f"scale={COPY_W}:{COPY_H}:force_original_aspect_ratio=decrease")
    steps.append(f"pad={COPY_W}:{COPY_H}:(ow-iw)/2:(oh-ih)/2")
    style = f"fontfile='{font}':fontsize=28:fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=6:y=14"
    steps.append(f"drawtext={style}:x=14:text='{escape_text(clip.number)}   %{{pts\\:hms}}'")
    start = clip_start(clip.name)
    if start:
        # the clock of the name, read as UTC so gmtime gives it back unchanged
        epoch = int(start.replace(tzinfo=timezone.utc).timestamp())
        steps.append(f"drawtext={style}:x=w-text_w-14"
                     f":text='{start:%d/%m}  %{{pts\\:gmtime\\:{epoch}\\:%H\\\\\\:%M\\\\\\:%S}}'")
    steps.append("format=yuv420p")
    return ",".join(steps)


def copy_command(clip: Clip, source: Path, output: Path, unrotated: bool, font: str = FONT) -> list[str]:
    gpu = on_gpu(clip, unrotated)
    decode = ["-hwaccel", "cuda"] + (["-hwaccel_output_format", "cuda"] if gpu else [])
    return [
        "ffmpeg", "-v", "error", "-y", *decode, *ignore_rotation(unrotated), "-i", str(source),
        "-map", "0:v:0", "-map", "0:a:0", "-vf", copy_filter(clip, gpu, font),
        "-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "26", "-b:v", "0",
        "-g", "15", "-bf", "0", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-movflags", "+faststart", str(output),
    ]


def make_copies(video: Path) -> None:
    clip_folder, clips = read_clips(video)
    unrotated = set()
    if (video / SEGMENTS).exists():
        unrotated = parse_segments(json.loads((video / SEGMENTS).read_text(encoding="utf-8")))[1]
    else:
        print(f"manca {SEGMENTS}: le copie tengono la rotazione di ogni clip")
    folder = video / COPIES
    folder.mkdir(exist_ok=True)
    signatures_path = folder / "firme.json"
    old = json.loads(signatures_path.read_text(encoding="utf-8")) if signatures_path.exists() else {}
    new, made = {}, 0
    for number, clip in clips.items():
        output = folder / copy_name(clip)
        signature = [COPY_VERSION, clip.name, number in unrotated]
        if output.exists() and old.get(output.name) == signature:
            new[output.name] = signature
            continue
        partial = output.with_name(output.stem + ".parziale.mp4")
        result = run(copy_command(clip, clip_folder / clip.name, partial, number in unrotated))
        if result.returncode != 0:
            raise UserError(f"copia di {clip.name} non riuscita: {result.stderr.strip()[-800:]}")
        partial.replace(output)
        new[output.name] = signature
        # written after every copy: a run stopped halfway keeps the ones done
        signatures_path.write_text(json.dumps({**old, **new}, ensure_ascii=False, indent=0), encoding="utf-8")
        made += 1
        print(f"  {output.name} ({fmt(clip.duration)})", flush=True)
    signatures_path.write_text(json.dumps(new, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"{made} copie fatte, {len(clips) - made} già pronte, in {folder}")


# --- the project --------------------------------------------------------------------


def frames(seconds: float) -> int:
    return round(seconds * FPS)


def _properties(values: dict, indent: str = "    ") -> str:
    return "".join(f'{indent}<property name="{k}">{escape(str(v))}</property>\n' for k, v in values.items())


def project_xml(segments: list[Segment], copies: dict[str, Path], lengths: dict[str, int]) -> str:
    """A Shotcut project: every clip whole in the Playlist, the segments in order on V1.

    copies maps each clip number to its working copy, in the order of the
    clips; lengths gives each copy's length in frames.
    """
    ids = {number: f"c{i:03d}" for i, number in enumerate(copies)}
    blocks = []
    for number, path in copies.items():
        blocks.append(f'  <chain id="{ids[number]}" out="{lengths[number] - 1}">\n' + _properties({
            "length": lengths[number], "eof": "pause", "resource": path, "mlt_service": "avformat-novalidate",
            "seekable": 1, "shotcut:caption": path.stem,
        }) + "  </chain>\n")
    warped: dict[tuple[str, float], str] = {}
    entries, total = [], 0
    for s in segments:
        length, producer = lengths[s.clip], ids[s.clip]
        if s.speed != 1:
            key = (s.clip, s.speed)
            length = int(lengths[s.clip] / s.speed)
            if key not in warped:
                warped[key] = f"w{len(warped):03d}"
                path = copies[s.clip]
                blocks.append(f'  <producer id="{warped[key]}" in="0" out="{length - 1}">\n' + _properties({
                    "length": length, "eof": "pause", "resource": f"{s.speed:g}:{path}",
                    "mlt_service": "timewarp", "warp_speed": f"{s.speed:g}", "warp_resource": path,
                    "warp_pitch": 0, "seekable": 1, "shotcut:caption": f"{path.stem} ({s.speed:g}x)",
                }) + "  </producer>\n")
            producer = warped[key]
        first = frames(s.start / s.speed)
        last = min(frames(s.end / s.speed), length) - 1
        if last >= first:
            entries.append(f'    <entry producer="{producer}" in="{first}" out="{last}"/>\n')
            total += last - first + 1
    bin_entries = "".join(f'    <entry producer="{ids[n]}" in="0" out="{lengths[n] - 1}"/>\n' for n in copies)
    end = max(total - 1, 0)
    return (
        '<?xml version="1.0" standalone="no"?>\n'
        '<mlt LC_NUMERIC="C" version="7.43.0" title="Shotcut version 26.11.15" producer="main_bin">\n'
        '  <profile description="HD 720p 29.97 fps" width="1280" height="720" progressive="1"'
        ' sample_aspect_num="1" sample_aspect_den="1" display_aspect_num="16" display_aspect_den="9"'
        ' frame_rate_num="30000" frame_rate_den="1001" colorspace="709"/>\n'
        + "".join(blocks)
        + '  <playlist id="main_bin">\n' + _properties({"xml_retain": 1}) + bin_entries + "  </playlist>\n"
        + f'  <producer id="black" in="0" out="{end}">\n' + _properties({
            "length": total, "eof": "pause", "resource": 0, "aspect_ratio": 1, "mlt_service": "color",
            "mlt_image_format": "rgba", "set.test_audio": 0,
        }) + "  </producer>\n"
        + '  <playlist id="background">\n'
        + f'    <entry producer="black" in="0" out="{end}"/>\n  </playlist>\n'
        + '  <playlist id="playlist0">\n' + _properties({"shotcut:video": 1, "shotcut:name": "V1"})
        + "".join(entries) + "  </playlist>\n"
        + f'  <tractor id="tractor0" title="Shotcut version 26.11.15" in="0" out="{end}">\n'
        + _properties({"shotcut": 1, "shotcut:projectAudioChannels": 2, "shotcut:projectFolder": 1})
        + '    <track producer="background"/>\n    <track producer="playlist0"/>\n'
        + '    <transition id="transition0">\n' + _properties({
            "a_track": 0, "b_track": 1, "mlt_service": "mix", "always_active": 1, "sum": 1}, "      ")
        + "    </transition>\n"
        + '    <transition id="transition1">\n' + _properties({
            "a_track": 0, "b_track": 1, "version": 0.1, "mlt_service": "frei0r.cairoblend", "threads": 0,
            "disable": 1}, "      ")
        + "    </transition>\n  </tractor>\n</mlt>\n"
    )


def mlt_seconds(value: str) -> float:
    """An MLT time in seconds: frames ('123'), clock ('00:01:02.345'), or SMPTE ('00:01:02:10').

    A clock time is rounded to the millisecond; MLT takes the nearest frame, and so does this.
    """
    v = value.strip()
    if re.fullmatch(r"-?\d+", v):
        return int(v) / FPS
    match = re.fullmatch(r"(\d+):(\d+):(\d+)[:;](\d+)", v)
    if match:
        h, m, s, f = (int(x) for x in match.groups())
        return h * 3600 + m * 60 + s + f / FPS
    match = re.fullmatch(r"(?:(\d+):)?(\d+):(\d+(?:[.,]\d+)?)", v)
    if match:
        h, m, s = match.groups()
        return round((int(h or 0) * 3600 + int(m) * 60 + float(s.replace(",", "."))) * FPS) / FPS
    raise UserError(f"tempo MLT non capito: {value!r}")


def _props(element: ET.Element) -> dict[str, str]:
    return {p.get("name"): (p.text or "") for p in element.findall("property")}


def _visible_filters(element: ET.Element) -> list[str]:
    names = []
    for f in element.findall("filter"):
        props = _props(f)
        if props.get("shotcut:hidden") != "1":
            names.append(props.get("shotcut:filter") or props.get("mlt_service", "?"))
    return names


def _source(producer: ET.Element) -> tuple[str, float]:
    """The clip number and the speed of a producer of the project."""
    props = _props(producer)
    resource, speed = props.get("resource", ""), 1.0
    if props.get("mlt_service") == "timewarp":
        speed = float(props.get("warp_speed") or resource.split(":", 1)[0])
        resource = props.get("warp_resource") or resource.split(":", 1)[1]
    name = re.split(r"[\\/]", resource)[-1]
    return (name.split() or [name])[0], speed


def read_project(text: str) -> tuple[list[dict], list[str]]:
    """The pieces on V1 of a saved project, in order, in seconds of their clip, and warnings.

    Each piece is {"clip", "da", "a", "velocita"}.
    """
    root = ET.fromstring(text)
    producers = {el.get("id"): el for el in root if el.tag in ("producer", "chain", "tractor")}
    playlists = {el.get("id"): el for el in root.findall("playlist")}
    tractors = root.findall("tractor")
    if not tractors:
        raise UserError("il progetto non ha una timeline")
    main = next((t for t in reversed(tractors) if _props(t).get("shotcut") == "1"), tractors[-1])
    warnings: list[str] = []
    video = []
    for track in main.findall("track"):
        playlist = playlists.get(track.get("producer"))
        if playlist is None or track.get("producer") == "background":
            continue
        props = _props(playlist)
        name = props.get("shotcut:name", playlist.get("id"))
        used = any(el.tag == "entry" for el in playlist)
        if props.get("shotcut:audio") == "1":
            if used:
                warnings.append(f"la traccia audio {name} non passa al montaggio")
            continue
        if video and used:
            warnings.append(f"la traccia {name} non passa al montaggio: leggo solo {video[0][0]}")
        video.append((name, track, playlist))
    if not video:
        raise UserError("il progetto non ha tracce video")
    name, track, playlist = video[0]
    if track.get("hide") in ("video", "both"):
        warnings.append(f"la traccia {name} è nascosta in Shotcut, ma nel montaggio c'è")
    if track.get("hide") in ("audio", "both"):
        warnings.append(f"l'audio della traccia {name} è spento in Shotcut, ma nel montaggio c'è")
    for where in (playlist, main):
        if _visible_filters(where):
            warnings.append(f"filtri sulla timeline ({', '.join(_visible_filters(where))}): "
                            "non passano al montaggio")

    pieces: list[dict] = []
    position = 0.0
    incoming: tuple[str, float] | None = None  # the clip and start a transition leaves to the next piece
    for el in playlist:
        if el.tag == "blank":
            gap = mlt_seconds(el.get("length", "0"))
            warnings.append(f"{fmt(position)}: spazio vuoto di {gap:.1f} s, nel montaggio sparisce")
            position += gap
            continue
        if el.tag != "entry":
            continue
        producer = producers.get(el.get("producer"))
        if producer is None:
            raise UserError(f"il progetto usa {el.get('producer')!r}, che non trovo")
        first, last = mlt_seconds(el.get("in", "0")), mlt_seconds(el.get("out", "0")) + 1 / FPS
        if producer.tag == "tractor":
            # a transition: the two clips overlap; the edit cuts straight in its middle
            half = (last - first) / 2
            sides = []
            for side in producer.findall("track")[:2]:
                if side.get("producer") in producers:
                    clip, speed = _source(producers[side.get("producer")])
                    sides.append((clip, mlt_seconds(side.get("in", "0")) * speed + half * speed))
            if len(sides) == 2:
                if pieces and pieces[-1]["clip"] == sides[0][0]:
                    pieces[-1]["a"] = round(sides[0][1], 3)
                incoming = sides[1]
            warnings.append(f"{fmt(position)}: transizione, nel montaggio è un taglio netto a metà")
            position += last - first
            continue
        clip, speed = _source(producer)
        if speed <= 0:
            raise UserError(f"{fmt(position)}: la clip {clip} va all'indietro, il montaggio non lo fa")
        start, end = first * speed, last * speed
        if incoming and incoming[0] == clip:
            start = incoming[1]
        incoming = None
        # links are MLT's in-clip effects, such as Shotcut's time remap
        filters = (_visible_filters(el) + _visible_filters(producer)
                   + [_props(link).get("mlt_service", "?") for link in producer.findall("link")])
        if filters:
            warnings.append(f"{fmt(position)}: filtri sulla clip {clip} ({', '.join(filters)}): "
                            "non passano al montaggio")
        pieces.append({"clip": clip, "da": round(start, 3), "a": round(end, 3), "velocita": speed})
        position += last - first
    return pieces, warnings


def carry(pieces: list[dict], old: list[Segment]) -> tuple[list[dict], list[str]]:
    """The new segment list: each piece with the settings of the segment it comes from.

    A piece comes from the old segment of its clip that it overlaps most. The
    audio and volume pass only if the speed did not change. An edge within a
    frame of the old one keeps the old time: Shotcut moves it only to its
    frame grid.
    """
    origin = []
    for p in pieces:
        best, score = None, None
        for i, s in enumerate(old):
            shared = min(s.end, p["a"]) - max(s.start, p["da"])
            if s.clip != p["clip"] or shared <= 0:
                continue
            # two segments of a clip can overlap: then the same speed, then the closer edges
            candidate = (round(shared, 2), s.speed == p["velocita"], -abs(s.start - p["da"]) - abs(s.end - p["a"]))
            if score is None or candidate > score:
                best, score = i, candidate
        origin.append(best)
    first: dict[int, int] = {}
    last: dict[int, int] = {}
    for k, i in enumerate(origin):
        if i is not None:
            first.setdefault(i, k)
            last[i] = k
    out = []
    for k, (p, i) in enumerate(zip(pieces, origin)):
        speed = p["velocita"]
        segment = {"clip": p["clip"], "da": p["da"], "a": p["a"]}
        if speed != 1:
            segment["velocita"] = int(speed) if speed == int(speed) else speed
        if i is not None:
            s = old[i]
            frame = abs(speed) / FPS + 0.001
            if abs(p["da"] - s.start) <= frame:
                segment["da"] = s.start
            if abs(p["a"] - s.end) <= frame:
                segment["a"] = s.end
            if s.speed == p["velocita"]:
                if s.audio != ("originale" if s.speed == 1 else "ambiente"):
                    segment["audio"] = s.audio
                if s.volume is not None:
                    segment["volume"] = s.volume
            if s.light:
                segment["luce"] = s.light
            if first[i] == k and s.caption:
                segment["scritta"] = s.caption
            if first[i] == k and s.title:
                segment["titolo"] = s.title
            fades = [f for f, on in (("entrata", first[i] == k and s.fade in ("entrata", "entrambe")),
                                     ("uscita", last[i] == k and s.fade in ("uscita", "entrambe"))) if on]
            if fades:
                segment["dissolvenza"] = "entrambe" if len(fades) == 2 else fades[0]
        out.append(segment)
    lost = []
    for i, s in enumerate(old):
        if i not in first:
            for what, text in (("la scritta", s.caption), ("il titolo", s.title)):
                if text:
                    lost.append(f"{what} «{text}» (clip {s.clip} {s.start}–{s.end}) non c'è più: "
                                "il suo pezzo è stato tolto")
    return out, lost


def autosave(project: Path) -> Path | None:
    """Where Shotcut keeps the unsaved changes to a project (the MD5 of its path)."""
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        return None
    digest = hashlib.md5(project.resolve().as_posix().encode("utf-8")).hexdigest()
    return Path(base) / "Meltytech" / "Shotcut" / "autosave" / f"{digest}.mlt"


def open_in_shotcut(project: Path, video: Path) -> bool:
    """Whether a Shotcut window shows this project: its title is the path's tail,
    like '.Editing/videos/2026-12-11-gita/montaggio.mlt* - 1280x720 ... - Shotcut'."""
    result = run(["tasklist", "/V", "/FO", "CSV", "/NH", "/FI", "IMAGENAME eq shotcut.exe"])
    return result.returncode == 0 and f"{video.resolve().name}/{project.name}" in result.stdout.replace("\\", "/")


def next_free(folder: Path, pattern: str) -> Path:
    n = 1
    while (folder / pattern.format(n=n)).exists():
        n += 1
    return folder / pattern.format(n=n)


def probe_length(path: Path) -> int:
    result = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)])
    if result.returncode != 0:
        raise UserError(f"ffprobe non legge {path}: {result.stderr.strip()}")
    return frames(float(result.stdout))


def create(video: Path, force: bool) -> None:
    _, clips = read_clips(video)
    path = video / SEGMENTS
    if not path.exists():
        raise UserError(f"manca {path}: scrivi prima i segmenti")
    segments, _ = parse_segments(json.loads(path.read_text(encoding="utf-8")))
    problems = check_segments(segments, clips)
    if problems:
        raise UserError("segmenti da correggere:\n" + "\n".join(problems))
    copies = {n: (video / COPIES / copy_name(c)).resolve() for n, c in clips.items()}
    missing = [n for n, p in copies.items() if not p.exists()]
    if missing:
        raise UserError(f"mancano le copie di lavoro di {', '.join(missing)}: lancia prima copie")
    project = video / PROJECT
    if project.exists():
        if not force:
            raise UserError(f"{PROJECT} c'è già e può avere i tagli fatti in Shotcut: leggilo con leggi. "
                            f"Con --forza lo tengo come montaggio-<n>.mlt e ne scrivo uno nuovo.")
        if open_in_shotcut(project, video):
            # Shotcut keeps its copy in memory and would save it over the new one
            raise UserError(f"{PROJECT} è aperto in Shotcut: va salvato e chiuso prima di rifarlo")
        kept = next_free(video, "montaggio-{n}.mlt")
        project.replace(kept)
        print(f"il progetto di prima è in {kept.name}")
    lengths = {n: probe_length(p) for n, p in copies.items()}
    project.write_text(project_xml(segments, copies, lengths), encoding="utf-8")
    total = sum(s.out_duration for s in segments)
    print(f"scritto {project}: {len(segments)} segmenti, {fmt(total)}. Si apre in Shotcut.")


def read(video: Path) -> None:
    project = video / PROJECT
    if not project.exists():
        raise UserError(f"manca {project}: lancia prima crea")
    unsaved = autosave(project)
    if unsaved and unsaved.exists() and unsaved.stat().st_mtime > project.stat().st_mtime + 2:
        when = datetime.fromtimestamp(unsaved.stat().st_mtime).strftime("%H:%M")
        raise UserError(f"Shotcut ha modifiche a {PROJECT} non ancora salvate (salvataggio automatico delle "
                        f"{when}): salva il progetto in Shotcut (Ctrl+S) e rilancia")
    _, clips = read_clips(video)
    pieces, warnings = read_project(project.read_text(encoding="utf-8"))
    unknown = sorted({p["clip"] for p in pieces} - set(clips))
    if unknown:
        raise UserError(f"nel progetto ci sono file che non sono clip di {video.name}: {', '.join(unknown)}. "
                        "Toglili dalla timeline, salva e rilancia")
    path = video / SEGMENTS
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    old, unrotated = parse_segments(data)
    segments, lost = carry(pieces, old)
    if segments == (data.get("segmenti", []) if isinstance(data, dict) else data):
        print(f"{SEGMENTS} è già uguale al progetto")
    else:
        if path.exists():
            kept = next_free(video, "segmenti-{n}.json")
            shutil.copyfile(path, kept)
            print(f"la lista di prima è in {kept.name}")
        out = {"senza_rotazione": sorted(unrotated), "segmenti": segments} if unrotated else segments
        path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    parsed, _ = parse_segments(segments)
    print(f"{SEGMENTS}: {len(parsed)} segmenti, {fmt(sum(s.out_duration for s in parsed))}")
    for line in warnings + lost + check_segments(parsed, clips):
        print("ATTENZIONE:", line)


def main() -> None:
    parser = argparse.ArgumentParser(description="Taglia le riprese di un'uscita in Shotcut.")
    parser.add_argument("video", type=Path, help="cartella del video in videos/")
    parser.add_argument("comando", choices=["copie", "crea", "leggi"])
    parser.add_argument("--forza", action="store_true", help="con crea: tiene il progetto di prima e lo rifà")
    args = parser.parse_args()
    if args.comando == "copie":
        make_copies(args.video)
    elif args.comando == "crea":
        create(args.video, args.forza)
    else:
        read(args.video)


if __name__ == "__main__":
    main_wrapper(main)
