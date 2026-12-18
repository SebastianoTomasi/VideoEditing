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
segment sped up or slowed down gets Shotcut's speed, a muted one its Mute
filter), the sounds laid over it on audio tracks with their volume, and every
clip whole in the Playlist, to bring back a stretch. It never overwrites a project: with
--forza it first keeps it as montaggio-<n>.mlt.

leggi: segmenti.json from the project the user saved, the previous one kept as
segmenti-<n>.json. A piece is as many frames long as in Shotcut, and muted if
its audio is off there. The sounds on the audio tracks pass with their place
and their Gain / Volume filter; one taken from a working copy is read from its
clip. Each piece keeps the kind of audio, volume, and light of the segment it
comes from; that segment's caption, title, and fade-in go to its first piece
and its fade-out to its last. A transition becomes a straight cut in its
middle. It reports what the edit leaves out (gaps, other video tracks, other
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
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parent))

from comune import UserError, fmt, main_wrapper, run  # noqa: E402
from riprese_comune import (  # noqa: E402
    CAPTION_SEC, FADE_SEC, FONT, OUTPUT_FPS as FPS, SEGMENTS, Clip, Segment, Sound, check_segments,
    escape_text, frames, hdr_to_sdr, ignore_rotation, parse_segments, read_clips,
)

COPIES = "copie-shotcut"
PROJECT = "montaggio.mlt"
COPY_W, COPY_H = 1280, 720
# changing how copies are made changes this, so old copies are made again
# (2: HLG clips keep their curve)
COPY_VERSION = 2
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
        steps += hdr_to_sdr(clip.transfer)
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


def _properties(values: dict, indent: str = "    ") -> str:
    return "".join(f'{indent}<property name="{k}">{escape(str(v))}</property>\n' for k, v in values.items())


def _volume_filter(name: str, ident: str, last: int, values: dict) -> str:
    """Shotcut's Mute (muteVolume) or Gain / Volume (audioGain) filter, as Shotcut saves it."""
    return f'    <filter id="{ident}" out="{last}">\n' + _properties({
        "window": 75, "max_gain": "20dB", "channel_mask": -1, "mlt_service": "volume",
        "shotcut:filter": name, **values}, "      ") + "    </filter>\n"


def _media(ident: str, path: Path, length: int, caption: str, speed: float = 1, extra: dict | None = None,
           filters: str = "") -> str:
    """A producer of the project: a whole file, at its speed."""
    values = {"length": length, "eof": "pause"}
    if speed == 1:
        tag = "chain"
        values.update({"resource": path, "mlt_service": "avformat-novalidate"})
    else:
        tag, caption = "producer", f"{caption} ({speed:g}x)"
        values.update({"resource": f"{speed:g}:{path}", "mlt_service": "timewarp", "warp_speed": f"{speed:g}",
                       "warp_resource": path, "warp_pitch": 0})
    values.update({"seekable": 1, "shotcut:caption": caption, **(extra or {})})
    start = ' in="0"' if tag == "producer" else ""
    return f'  <{tag} id="{ident}"{start} out="{length - 1}">\n' + _properties(values) + filters + f"  </{tag}>\n"


def _audio_tracks(sounds: list[tuple[int, int, str]]) -> list[str]:
    """The entries of the audio tracks: sounds in order, as many tracks as overlaps ask for.

    Each sound is (first frame in the edit, frames, its entry).
    """
    tracks: list[tuple[int, list[str]]] = []
    for at, length, entry in sorted(sounds):
        k = next((k for k, (end, _) in enumerate(tracks) if end <= at), len(tracks))
        if k == len(tracks):
            tracks.append((0, []))
        end, lines = tracks[k]
        if at > end:
            lines.append(f'    <blank length="{at - end}"/>\n')
        lines.append(entry)
        tracks[k] = (at + length, lines)
    return ["".join(lines) for _, lines in tracks]


def project_xml(segments: list[Segment], copies: dict[str, Path], lengths: dict[str, int],
                files: dict[str, tuple[Path, int]] | None = None) -> str:
    """A Shotcut project: every clip whole in the Playlist, the segments in order on V1, their sounds below.

    copies maps each clip number to its working copy, in the order of the
    clips; lengths gives each copy's length in frames; files gives the path and
    length of each file the sounds name. Every piece has a producer of its own:
    when two share one, removing a piece in Shotcut removes the wrong one.
    """
    ids = {number: f"c{i:03d}" for i, number in enumerate(copies)}
    blocks = [_media(ids[number], path, lengths[number], path.stem) for number, path in copies.items()]
    entries, sounds, total = [], [], 0
    for i, s in enumerate(segments):
        length = lengths[s.clip] if s.speed == 1 else int(lengths[s.clip] / s.speed)
        first = frames(s.start / s.speed)
        last = min(frames(s.end / s.speed), length) - 1
        if last < first:
            continue
        mute = _volume_filter("muteVolume", f"mute{i}", length - 1, {"gain": 0}) if s.audio == "muto" else ""
        blocks.append(_media(f"p{i:03d}", copies[s.clip], length, copies[s.clip].stem, s.speed, filters=mute))
        entries.append(f'    <entry producer="p{i:03d}" in="{first}" out="{last}"/>\n')
        for sound in s.sounds:
            ident = f"s{len(sounds):03d}"
            path, size = (copies[sound.clip], lengths[sound.clip]) if sound.clip else (files or {})[sound.file]
            begin = frames(sound.start)
            size = max(size, begin + sound.frames)
            gain = _volume_filter("audioGain", f"gain{len(sounds)}", size - 1,
                                  {"level": f"{sound.gain:g}"}) if sound.gain else ""
            blocks.append(_media(ident, path, size, path.stem, extra={"video_index": -1}, filters=gain))
            sounds.append((total + frames(sound.at), sound.frames,
                           f'    <entry producer="{ident}" in="{begin}" out="{begin + sound.frames - 1}"/>\n'))
        total += last - first + 1
    audio = _audio_tracks(sounds)
    bin_entries = "".join(f'    <entry producer="{ids[n]}" in="0" out="{lengths[n] - 1}"/>\n' for n in copies)
    end = max(total - 1, 0)

    def mix(ident: str, track: int) -> str:
        return f'    <transition id="{ident}">\n' + _properties({
            "a_track": 0, "b_track": track, "mlt_service": "mix", "always_active": 1, "sum": 1,
        }, "      ") + "    </transition>\n"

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
        + "".join(f'  <playlist id="playlist{k}">\n' + _properties({"shotcut:audio": 1, "shotcut:name": f"A{k}"})
                  + track + "  </playlist>\n" for k, track in enumerate(audio, 1))
        + f'  <tractor id="tractor0" title="Shotcut version 26.11.15" in="0" out="{end}">\n'
        + _properties({"shotcut": 1, "shotcut:projectAudioChannels": 2, "shotcut:projectFolder": 1})
        + '    <track producer="background"/>\n    <track producer="playlist0"/>\n'
        + "".join(f'    <track producer="playlist{k}" hide="video"/>\n' for k in range(1, len(audio) + 1))
        + mix("transition0", 1)
        + '    <transition id="transition1">\n' + _properties({
            "a_track": 0, "b_track": 1, "version": 0.1, "mlt_service": "frei0r.cairoblend", "threads": 0,
            "disable": 1}, "      ")
        + "    </transition>\n"
        + "".join(mix(f"transition{k + 1}", k + 1) for k in range(1, len(audio) + 1))
        + "  </tractor>\n</mlt>\n"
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


def mlt_frames(value: str | None) -> int:
    return round(mlt_seconds(value or "0") * FPS)


def _props(element: ET.Element) -> dict[str, str]:
    return {p.get("name"): (p.text or "") for p in element.findall("property")}


def _filters(element: ET.Element) -> list[tuple[str, dict[str, str], ET.Element]]:
    """The filters the user put there and left on: name, properties, element."""
    out = []
    for f in element.findall("filter"):
        props = _props(f)
        if props.get("shotcut:hidden") != "1" and props.get("disable") != "1":
            out.append((props.get("shotcut:filter") or props.get("mlt_service", "?"), props, f))
    return out


def _resource(producer: ET.Element) -> tuple[str, float]:
    """The file and the speed of a producer of the project."""
    props = _props(producer)
    resource, speed = props.get("resource", ""), 1.0
    if props.get("mlt_service") == "timewarp":
        speed = float(props.get("warp_speed") or resource.split(":", 1)[0])
        resource = props.get("warp_resource") or resource.split(":", 1)[1]
    return resource, speed


def _file_name(resource: str) -> str:
    return re.split(r"[\\/]", resource)[-1]


def _source(producer: ET.Element) -> tuple[str, float]:
    """The clip number and the speed of a producer of the project."""
    resource, speed = _resource(producer)
    name = _file_name(resource)
    return (name.split() or [name])[0], speed


def _silent(producer: ET.Element) -> bool:
    """Whether the producer's own audio is off, as Shotcut leaves a clip after Detach Audio."""
    props = _props(producer)
    return "-1" in (props.get("audio_index"), props.get("astream"))


def _span(f: ET.Element, end: int) -> tuple[int, int]:
    """The frames of its producer a filter covers; one without an end covers it all."""
    last = mlt_frames(f.get("out"))
    return mlt_frames(f.get("in")), last + 1 if last > 0 else end


def _mute_spans(first: int, end: int, *elements: ET.Element) -> list[tuple[int, int, bool]]:
    """The stretch first-end of a producer split where a Mute filter starts or stops: (from, to, muted)."""
    spans = []
    for element in elements:
        for name, _, f in _filters(element):
            if name == "muteVolume":
                spans.append(_span(f, end))
    marks = sorted({first, end, *(m for span in spans for m in span if first < m < end)})
    return [(a, b, any(x <= a and b <= y for x, y in spans)) for a, b in zip(marks, marks[1:])]


@dataclass
class _Piece:
    """A piece of V1, in frames of its producer, as it comes out in the edit."""
    clip: str
    speed: float
    first: int
    end: int
    muted: bool
    sounds: list[dict] = field(default_factory=list)


def _read_sounds(playlist: ET.Element, producers: dict[str, ET.Element], name: str,
                 warnings: list[str]) -> list[tuple[int, dict]]:
    """The sounds of an audio track, each with the frame of the timeline where it starts."""
    sounds, position = [], 0
    for el in playlist:
        if el.tag == "blank":
            position += mlt_frames(el.get("length"))
        if el.tag != "entry":
            continue
        first, end = mlt_frames(el.get("in")), mlt_frames(el.get("out")) + 1
        at, position = position, position + end - first
        producer = producers.get(el.get("producer"))
        where = f"{fmt(at / FPS)}: traccia {name}"
        if producer is None:
            raise UserError(f"il progetto usa {el.get('producer')!r}, che non trovo")
        if producer.tag == "tractor":
            warnings.append(f"{where}: la transizione fra due suoni non passa al montaggio")
            continue
        resource, speed = _resource(producer)
        if speed != 1:
            warnings.append(f"{where}: {_file_name(resource)} ha la velocità cambiata, non passa al montaggio")
            continue
        gain = 0.0
        muted = _silent(producer) or any(f[0] == "muteVolume" for f in _filters(playlist))
        own = _filters(el) + _filters(producer)
        for filter_name, props, f in own + _filters(playlist):
            if filter_name == "muteVolume":
                continue
            if filter_name == "audioGain" and re.fullmatch(r"-?\d+(\.\d+)?", props.get("level", "0").strip()):
                gain += float(props.get("level", "0"))
                start, stop = _span(f, end)
                if f in [x[2] for x in own] and (start > first or stop < end):
                    warnings.append(f"{where}: il volume di {_file_name(resource)} cambia solo su una parte, "
                                    "nel montaggio vale per tutto il suono")
            elif filter_name == "audioGain":
                warnings.append(f"{where}: il volume di {_file_name(resource)} cambia nel tempo, "
                                "nel montaggio resta quello del file")
            else:
                warnings.append(f"{where}: il filtro {filter_name} non passa al montaggio")
        spans = [(a, b) for a, b, off in _mute_spans(first, end, el, producer) if not off and not muted]
        if not spans:
            warnings.append(f"{where}: {_file_name(resource)} è muto in Shotcut, non passa al montaggio")
        for a, b in spans:
            sound = {"file": resource, "da": round(a / FPS, 3), "a": round(b / FPS, 3)}
            if gain:
                sound["guadagno"] = round(gain, 2)
            sounds.append((at + a - first, sound))
    return sounds


def _attach(sounds: list[tuple[int, dict]], pieces: list[_Piece], gaps: list[tuple[int, int]],
            warnings: list[str]) -> None:
    """Give each sound to the piece it starts on, once the gaps of V1 are gone."""
    total = sum(p.end - p.first for p in pieces)
    for at, sound in sorted(sounds, key=lambda x: x[0]):
        length = frames(sound["a"]) - frames(sound["da"])
        name = _file_name(sound["file"])
        if any(at < start + size and start < at + length for start, size in gaps):
            warnings.append(f"{fmt(at / FPS)}: il suono {name} passa su uno spazio vuoto, che nel montaggio "
                            "sparisce: ascolta se è ancora al suo posto")
        place = at - sum(min(size, at - start) for start, size in gaps if start < at)
        if place >= total:
            warnings.append(f"{fmt(at / FPS)}: il suono {name} comincia dopo la fine del video, non passa")
            continue
        if place + length > total:
            warnings.append(f"{fmt(at / FPS)}: il suono {name} continua oltre la fine del video, "
                            "nel montaggio si ferma lì")
        for piece in pieces:
            if place < piece.end - piece.first:
                piece.sounds.append({"file": sound["file"], "inizio": round(place / FPS, 3),
                                     **{k: v for k, v in sound.items() if k != "file"}})
                break
            place -= piece.end - piece.first


def read_project(text: str) -> tuple[list[dict], list[str]]:
    """The pieces on V1 of a saved project, in order, in seconds of their clip, and warnings.

    Each piece is {"clip", "da", "a", "velocita", "muto", "suoni"}; its sounds
    are those of the audio tracks that start on it, with their files as the
    project names them.
    """
    root = ET.fromstring(text)
    producers = {el.get("id"): el for el in root if el.tag in ("producer", "chain", "tractor")}
    playlists = {el.get("id"): el for el in root.findall("playlist")}
    tractors = root.findall("tractor")
    if not tractors:
        raise UserError("il progetto non ha una timeline")
    main = next((t for t in reversed(tractors) if _props(t).get("shotcut") == "1"), tractors[-1])
    warnings: list[str] = []
    video, sounds = [], []
    for track in main.findall("track"):
        playlist = playlists.get(track.get("producer"))
        if playlist is None or track.get("producer") == "background":
            continue
        props = _props(playlist)
        name = props.get("shotcut:name", playlist.get("id"))
        used = any(el.tag == "entry" for el in playlist)
        if props.get("shotcut:audio") == "1":
            if used and track.get("hide") in ("audio", "both"):
                warnings.append(f"la traccia audio {name} è spenta in Shotcut: i suoi suoni non passano al montaggio")
            elif used:
                sounds += _read_sounds(playlist, producers, name, warnings)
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
        if _filters(where):
            warnings.append(f"filtri sulla timeline ({', '.join(f[0] for f in _filters(where))}): "
                            "non passano al montaggio")

    pieces: list[_Piece] = []
    gaps: list[tuple[int, int]] = []  # frame of the timeline, frames
    position = 0
    after_transition = False

    def add(producer: ET.Element, entry: ET.Element, first: int, end: int, joins: bool) -> None:
        """Add a stretch of a producer; with joins, as more of the piece before when it goes on from it."""
        clip, speed = _source(producer)
        if speed <= 0:
            raise UserError(f"{fmt(position / FPS)}: la clip {clip} va all'indietro, il montaggio non lo fa")
        for a, b, muted in _mute_spans(first, end, entry, producer):
            muted = muted or _silent(producer)
            last = pieces[-1] if pieces else None
            if joins and last and (last.clip, last.speed, last.end, last.muted) == (clip, speed, a, muted):
                last.end = b
            else:
                pieces.append(_Piece(clip, speed, a, b, muted))

    for el in playlist:
        if el.tag == "blank":
            gap = mlt_frames(el.get("length"))
            warnings.append(f"{fmt(position / FPS)}: spazio vuoto di {gap / FPS:.1f} s, nel montaggio sparisce")
            gaps.append((position, gap))
            position += gap
            continue
        if el.tag != "entry":
            continue
        producer = producers.get(el.get("producer"))
        if producer is None:
            raise UserError(f"il progetto usa {el.get('producer')!r}, che non trovo")
        first, end = mlt_frames(el.get("in")), mlt_frames(el.get("out")) + 1
        if producer.tag == "tractor":
            # a transition: the two clips overlap; the edit cuts straight in its middle
            sides = [side for side in producer.findall("track")[:2] if side.get("producer") in producers]
            if len(sides) != 2:
                raise UserError(f"{fmt(position / FPS)}: transizione che non so leggere. Toglila, salva e rilancia")
            middle = first + (end - first) // 2
            for side, a, b in ((sides[0], first, middle), (sides[1], middle, end)):
                start = mlt_frames(side.get("in"))
                add(producers[side.get("producer")], side, start + a, start + b, joins=side is sides[0])
            warnings.append(f"{fmt(position / FPS)}: transizione, nel montaggio è un taglio netto a metà")
            after_transition = True
        else:
            # links are MLT's in-clip effects, such as Shotcut's time remap
            others = ([f[0] for f in _filters(el) + _filters(producer) if f[0] != "muteVolume"]
                      + [_props(link).get("mlt_service", "?") for link in producer.findall("link")])
            if others:
                warnings.append(f"{fmt(position / FPS)}: filtri sulla clip {_source(producer)[0]} "
                                f"({', '.join(others)}): non passano al montaggio")
            add(producer, el, first, end, joins=after_transition)
            after_transition = False
        position += end - first
    _attach(sounds, pieces, gaps, warnings)
    return [{"clip": p.clip, "da": round(p.first * p.speed / FPS, 3), "a": round(p.end * p.speed / FPS, 3),
             "velocita": p.speed, "muto": p.muted, "suoni": p.sounds} for p in pieces], warnings


def sound_source(resource: str, video: Path, clips: dict[str, Clip]) -> dict[str, str]:
    """How segmenti.json names a sound's file: a working copy as its clip, the rest by path,
    relative inside the video's folder."""
    path = Path(resource)
    path = (path if path.is_absolute() else video / path).resolve()
    number = (path.stem.split() or [""])[0]
    if path.parent == (video / COPIES).resolve() and number in clips:
        return {"clip": number}
    folder = video.resolve()
    return {"file": (path.relative_to(folder) if path.is_relative_to(folder) else path).as_posix()}


def carry(pieces: list[dict], old: list[Segment]) -> tuple[list[dict], list[str]]:
    """The new segment list: each piece with the settings of the segment it comes from.

    A piece comes from the old segment of its clip that it overlaps most. The
    kind of audio and the volume pass only if the speed did not change; whether
    it is muted, and the sounds over it, are the project's. An edge on the same
    frame as the old one keeps the old time: Shotcut only put it on its grid.
    Also returns what the user must hear about: texts lost or cut short, and
    audio that will be heard where it was not.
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
            if frames(p["da"] / speed) == frames(s.start / speed):
                segment["da"] = s.start
            if frames(p["a"] / speed) == frames(s.end / speed):
                segment["a"] = s.end
            if s.speed == p["velocita"]:
                if s.audio not in ("muto", "originale" if s.speed == 1 else "ambiente"):
                    segment["audio"] = s.audio
                if s.volume is not None:
                    segment["volume"] = s.volume
            if s.light:
                segment["luce"] = s.light
            if first[i] == k and s.caption:
                segment["scritta"] = s.caption
            if first[i] == k and s.title:
                segment["titolo"] = s.title
            fades = [f for f, on in (("entrata", first[i] == k and s.fades_in),
                                     ("uscita", last[i] == k and s.fades_out)) if on]
            if fades:
                segment["dissolvenza"] = "entrambe" if len(fades) == 2 else fades[0]
        if p["muto"]:
            segment["audio"] = "muto"
        if p["suoni"]:
            segment["suoni"] = p["suoni"]
        out.append(segment)
    lost = []
    for p, i in zip(pieces, origin):
        where = f"clip {p['clip']} {p['da']}–{p['a']}"
        if i is not None and old[i].audio == "muto" and not p["muto"]:
            lost.append(f"{where}: era muta, in Shotcut l'audio è acceso e nel montaggio si sente")
        if p["velocita"] < 1 and not p["muto"] and (i is None or old[i].speed != p["velocita"]):
            until = p["da"] + (p["a"] - p["da"]) / p["velocita"]
            lost.append(f"{where}: rallentata, si sente la clip a velocità normale fino a {until:.1f}, oltre il "
                        "pezzo: se lì c'è qualcosa che hai tagliato, il pezzo va reso muto")
    for i, s in enumerate(old):
        if i in first and first[i] != last[i]:
            # a split, as when a word is covered: text and fades stay on one piece
            begin, finish = ((pieces[k]["a"] - pieces[k]["da"]) / pieces[k]["velocita"] for k in (first[i], last[i]))
            short = [what for what, on in ((f"la scritta «{s.caption}»", s.caption and begin < CAPTION_SEC),
                                           (f"il titolo «{s.title}»", s.title and begin < CAPTION_SEC),
                                           ("la dissolvenza in entrata", s.fades_in and begin < FADE_SEC),
                                           ("la dissolvenza in uscita", s.fades_out and finish < FADE_SEC)) if on]
            lost += [f"clip {s.clip} {s.start}–{s.end}: {what} sta su un pezzo solo, troppo corto, e si interrompe"
                     for what in short]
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


def summary(segments: list[Segment]) -> str:
    muted = sum(s.audio == "muto" for s in segments)
    sounds = sum(len(s.sounds) for s in segments)
    return (f"{len(segments)} segmenti" + (f" ({muted} muti)" if muted else "")
            + (f", {sounds} suoni sopra" if sounds else "") + f", {fmt(sum(s.frames for s in segments) / FPS)}")


def create(video: Path, force: bool) -> None:
    _, clips = read_clips(video)
    path = video / SEGMENTS
    if not path.exists():
        raise UserError(f"manca {path}: scrivi prima i segmenti")
    segments, _ = parse_segments(json.loads(path.read_text(encoding="utf-8")))
    problems = check_segments(segments, clips, video)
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
    names = sorted({sound.file for s in segments for sound in s.sounds if sound.file})
    files = {name: ((video / name).resolve(), probe_length(video / name)) for name in names}
    project.write_text(project_xml(segments, copies, lengths, files), encoding="utf-8")
    print(f"scritto {project}: {summary(segments)}. Si apre in Shotcut.")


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
    for piece in pieces:
        piece["suoni"] = [{**sound_source(sound["file"], video, clips),
                           **{k: v for k, v in sound.items() if k != "file"}} for sound in piece["suoni"]]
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
    print(f"{SEGMENTS}: {summary(parsed)}")
    for line in warnings + lost + check_segments(parsed, clips, video):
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
