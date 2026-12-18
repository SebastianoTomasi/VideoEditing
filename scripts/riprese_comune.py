"""Shared helpers for the footage scripts (GoPro and phone clips of an outing).

The clips stay in the folder where the user put them; the video's folder holds
clip.json (what each clip is and where its audio sits in the joined audio),
segmenti.json (the edit, segment by segment), and what the scripts write.
Only the standard library is used.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from comune import UserError, run

CLIPS = "clip.json"
SEGMENTS = "segmenti.json"
JOINED_AUDIO = "audio-tutte-le-clip.wav"
CLIP_TRANSCRIPT = "trascrizione-per-clip.md"
PREVIEW = "montaggio-anteprima.mp4"
EDIT = "montaggio.mp4"
EDIT_MAP = "montaggio.json"
EXTENSIONS = (".mp4", ".mov")
HLG = "arib-std-b67"
PQ = "smpte2084"
END_TOLERANCE_SEC = 0.05
OUTPUT_FPS = 30000 / 1001
CAPTION_SEC = 5.0
FADE_SEC = 0.8
AUDIO_MODES = ("originale", "ambiente", "muto")
FONT = "C\\:/Windows/Fonts/segoeuib.ttf"  # escaped for an ffmpeg filter


@dataclass(frozen=True)
class Clip:
    number: str  # the first word of the file name, e.g. "023"
    name: str
    duration: float
    width: int
    height: int
    fps: float
    transfer: str  # color transfer as ffprobe gives it, e.g. "bt709", "arib-std-b67"
    rotation: int  # degrees from the display matrix, 0 if none
    audio_start: float = 0.0  # where the clip's audio starts in the joined audio

    @property
    def hdr(self) -> bool:
        return self.transfer in (HLG, PQ)


def frames(seconds: float) -> int:
    """The frame of the edit, or of a working copy, at a time. Shotcut's project
    and the edit both count with it, so a piece has the same frames in the two."""
    return round(seconds * OUTPUT_FPS)


def clip_number(path: Path) -> str:
    return path.stem.split()[0]


def list_clips(folder: Path) -> list[Path]:
    if not folder.is_dir():
        raise UserError(f"la cartella delle clip {folder} non esiste")
    clips = sorted(p for p in folder.iterdir() if p.suffix.lower() in EXTENSIONS)
    if not clips:
        raise UserError(f"in {folder} non ci sono clip .mp4 o .mov")
    numbers = [clip_number(p) for p in clips]
    doubles = sorted({n for n in numbers if numbers.count(n) > 1})
    if doubles:
        raise UserError(
            "più clip cominciano con lo stesso numero: " + ", ".join(doubles)
            + ". Dai a ogni clip un numero suo all'inizio del nome, nell'ordine del montaggio."
        )
    return clips


def parse_rate(rate: str) -> float:
    num, _, den = rate.partition("/")
    return float(num) / float(den or 1) if float(den or 1) else 0.0


def parse_probe(path: Path, data: dict) -> Clip:
    """Build a Clip from ffprobe's JSON (format, streams with side data)."""
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise UserError(f"{path.name} non ha una traccia video")
    if not any(s.get("codec_type") == "audio" for s in streams):
        raise UserError(f"{path.name} non ha una traccia audio")
    rotation = 0
    for side in video.get("side_data_list", []):
        if "rotation" in side:
            rotation = int(round(float(side["rotation"])))
    return Clip(
        number=clip_number(path),
        name=path.name,
        duration=float(data["format"]["duration"]),
        width=int(video["width"]),
        height=int(video["height"]),
        fps=round(parse_rate(str(video.get("r_frame_rate", "0/1"))), 3),
        transfer=str(video.get("color_transfer", "")),
        rotation=rotation,
    )


def probe_clip(path: Path) -> Clip:
    result = run([
        "ffprobe", "-v", "error",
        "-show_entries",
        "format=duration:stream=codec_type,width,height,r_frame_rate,color_transfer:stream_side_data=rotation",
        "-of", "json", str(path),
    ])
    if result.returncode != 0:
        raise UserError(f"ffprobe non legge {path}: {result.stderr.strip()}")
    return parse_probe(path, json.loads(result.stdout))


def clip_line(clip: Clip) -> str:
    """One line per clip for the agent: number, length, format, and what to watch."""
    notes = []
    if clip.hdr:
        notes.append("HDR, convertita in SDR")
    if clip.rotation:
        notes.append(f"ruotata di {clip.rotation}°: verifica a occhio")
    minutes, seconds = divmod(int(round(clip.duration)), 60)
    return (f"{clip.number}  {minutes}:{seconds:02d}  {clip.width}x{clip.height} {clip.fps:g} fps"
            + (f"  ({'; '.join(notes)})" if notes else ""))


# --- clip.json ----------------------------------------------------------------


def write_clips(video_folder: Path, clip_folder: Path, clips: list[Clip]) -> None:
    data = {"cartella": clip_folder.as_posix(), "clip": [asdict(c) for c in clips]}
    (video_folder / CLIPS).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def read_clips(video_folder: Path) -> tuple[Path, dict[str, Clip]]:
    path = video_folder / CLIPS
    if not path.exists():
        raise UserError(f"manca {path}: lancia prima riprese_prepara.py")
    data = json.loads(path.read_text(encoding="utf-8"))
    clips = {c["number"]: Clip(**c) for c in data["clip"]}
    return Path(data["cartella"]), clips


# --- transcript per clip ------------------------------------------------------


@dataclass(frozen=True)
class Sentence:
    clip: str
    start: float  # seconds in the clip
    end: float
    speaker: str
    text: str
    continues: str = ""  # number of the next clip when the sentence runs into it


def sentences_by_clip(turns: list[dict], clips: list[Clip]) -> list[Sentence]:
    """Place each transcriber sentence of the joined audio in its clip.

    A sentence that starts in one clip and runs into the next is clamped to the
    end of its clip and marked, so no segment taken from it can pass the end of
    the clip.
    """
    ordered = sorted(clips, key=lambda c: c.audio_start)
    out: list[Sentence] = []
    for turn in turns:
        for seg in turn.get("segments", []):
            start, end = float(seg["start_sec"]), float(seg["end_sec"])
            index = 0
            for i, clip in enumerate(ordered):
                if clip.audio_start <= start + 1e-6:
                    index = i
            clip = ordered[index]
            clip_end = clip.audio_start + clip.duration
            follows = ""
            if end > clip_end + END_TOLERANCE_SEC and index + 1 < len(ordered):
                follows = ordered[index + 1].number
            out.append(Sentence(
                clip=clip.number,
                start=round(start - clip.audio_start, 1),
                end=round(min(end, clip_end) - clip.audio_start, 1),
                speaker=str(turn.get("speaker", "")),
                text=str(seg.get("text", "")).strip(),
                continues=follows,
            ))
    return out


def short_speaker(label: str) -> str:
    """'Sebastiano Tomasi' -> 'Sebastiano'; 'Persona 1' and 'Voce non attribuita' stay whole."""
    words = label.split()
    if not words:
        return "?"
    if words[0] in ("Persona", "Voce"):
        return label
    return words[0]


def compact_transcript(sentences: list[Sentence], clips: list[Clip]) -> str:
    """Markdown with one heading per clip and one line per sentence."""
    speakers = {s.speaker: short_speaker(s.speaker) for s in sentences}
    lines = ["# Trascrizione per clip", "",
             "Tempi in secondi della clip. ↦ NNN: la frase continua nella clip NNN.", ""]
    by_clip: dict[str, list[Sentence]] = {}
    for s in sentences:
        by_clip.setdefault(s.clip, []).append(s)
    for clip in sorted(clips, key=lambda c: c.audio_start):
        lines.append(f"## {clip_line(clip)}")
        for s in by_clip.get(clip.number, []):
            tail = f"  ↦ {s.continues}" if s.continues else ""
            lines.append(f"- {s.start:.1f}–{s.end:.1f} {speakers[s.speaker]}: {s.text}{tail}")
        lines.append("")
    return "\n".join(lines)


# --- segmenti.json ------------------------------------------------------------


@dataclass(frozen=True)
class Sound:
    """A sound laid over the edit, from a file or from a clip of the outing."""
    file: str = ""  # absolute, or relative to the video's folder
    clip: str = ""  # a clip's number, when the sound is that clip's audio
    at: float = 0.0  # seconds after the start of its segment, in the edit
    start: float = 0.0  # the stretch of the file that is heard
    end: float = 0.0
    gain: float = 0.0  # dB

    @property
    def frames(self) -> int:
        return frames(self.end) - frames(self.start)

    @property
    def label(self) -> str:
        return f"clip {self.clip}" if self.clip else Path(self.file).name


@dataclass(frozen=True)
class Segment:
    clip: str
    start: float
    end: float
    speed: float = 1.0
    audio: str = "originale"  # originale | ambiente | muto
    volume: float | None = None
    caption: str = ""  # small text, bottom left, first 5 seconds
    title: str = ""  # large centered text, lines separated by \n
    light: float = 0.0  # gamma lift for dark clips, 0-0.5
    fade: str = ""  # entrata | uscita | entrambe
    sounds: tuple[Sound, ...] = ()

    @property
    def out_duration(self) -> float:
        return (self.end - self.start) / self.speed

    @property
    def frames(self) -> int:
        """Its exact length in the edit, the same as its piece in Shotcut."""
        return frames(self.end / self.speed) - frames(self.start / self.speed)

    @property
    def first_moment(self) -> float:
        """The time of the clip its first frame shows: start, on the frame grid."""
        return frames(self.start / self.speed) * self.speed / OUTPUT_FPS

    @property
    def last_moment(self) -> float:
        """The time of the clip where its last frame ends: end, on the frame grid."""
        return frames(self.end / self.speed) * self.speed / OUTPUT_FPS

    @property
    def fades_in(self) -> bool:
        return self.fade in ("entrata", "entrambe")

    @property
    def fades_out(self) -> bool:
        return self.fade in ("uscita", "entrambe")


_KEYS = {"clip": "clip", "da": "start", "a": "end", "velocita": "speed", "audio": "audio",
         "volume": "volume", "scritta": "caption", "titolo": "title", "luce": "light",
         "dissolvenza": "fade", "suoni": "sounds"}
_SOUND_KEYS = {"file": "file", "clip": "clip", "inizio": "at", "da": "start", "a": "end",
               "guadagno": "gain"}


def _parse_sound(item: dict, where: str) -> Sound:
    unknown = set(item) - set(_SOUND_KEYS)
    if unknown:
        raise UserError(f"{where}: chiavi sconosciute in un suono {sorted(unknown)}")
    if bool(item.get("file")) == bool(item.get("clip")):
        raise UserError(f"{where}: un suono ha un file oppure una clip")
    values = {_SOUND_KEYS[k]: v for k, v in item.items()}
    if "clip" in values:
        values["clip"] = str(values["clip"])
    return Sound(**values)


def parse_segments(data) -> tuple[list[Segment], set[str]]:
    """segmenti.json: a list of segments, or {"senza_rotazione": [...], "segmenti": [...]}."""
    if isinstance(data, dict):
        raw, unrotated = data.get("segmenti", []), {str(n) for n in data.get("senza_rotazione", [])}
    else:
        raw, unrotated = data, set()
    segments = []
    for i, item in enumerate(raw):
        unknown = set(item) - set(_KEYS)
        if unknown:
            raise UserError(f"segmento {i}: chiavi sconosciute {sorted(unknown)}")
        values = {_KEYS[k]: v for k, v in item.items()}
        values["clip"] = str(values["clip"])
        values["sounds"] = tuple(_parse_sound(x, f"segmento {i}") for x in item.get("suoni", []))
        values.setdefault("audio", "originale" if float(values.get("speed", 1)) == 1 else "ambiente")
        segments.append(Segment(**values))
    return segments, unrotated


def _check_sound(sound: Sound, segment: Segment, clips: dict[str, Clip], folder: Path | None) -> list[str]:
    problems = []
    if sound.clip and sound.clip not in clips:
        problems.append(f"la clip {sound.clip} non è in {CLIPS}")
    if sound.file and folder is not None and not (folder / sound.file).is_file():
        problems.append(f"non trovo {sound.file}")
    if sound.start < 0 or sound.frames < 1:
        problems.append("l'inizio deve venire prima della fine")
    if not 0 <= frames(sound.at) < max(segment.frames, 1):
        problems.append("deve cominciare dentro il suo segmento")
    return [f"suono {sound.label}: {p}" for p in problems]


def check_segments(segments: list[Segment], clips: dict[str, Clip], folder: Path | None = None) -> list[str]:
    """Every problem that would make a segment render wrong, one message each.

    With the video's folder it also looks for the files of the sounds.
    """
    problems = []
    for i, s in enumerate(segments):
        where = f"segmento {i} (clip {s.clip} {s.start}–{s.end})"
        clip = clips.get(s.clip)
        if clip is None:
            problems.append(f"{where}: la clip {s.clip} non è in {CLIPS}")
            continue
        if not 0 <= s.start < s.end:
            problems.append(f"{where}: l'inizio deve venire prima della fine")
        if s.end > clip.duration + END_TOLERANCE_SEC:
            problems.append(f"{where}: la clip dura {clip.duration:.2f} s, il segmento va oltre")
        if s.speed <= 0:
            problems.append(f"{where}: la velocità deve essere positiva")
            continue
        if s.start < s.end and s.frames < 1:
            problems.append(f"{where}: dura meno di un fotogramma")
        if s.speed < 1 and clip.fps * s.speed < OUTPUT_FPS - 0.5:
            problems.append(
                f"{where}: a {clip.fps:g} fps si può rallentare al massimo a "
                f"{OUTPUT_FPS / clip.fps:.2f}, non a {s.speed}"
            )
        if s.audio not in AUDIO_MODES:
            problems.append(f"{where}: audio deve essere originale, ambiente o muto")
        if s.audio == "ambiente" and s.start + s.out_duration > clip.duration + END_TOLERANCE_SEC:
            problems.append(f"{where}: l'audio ambiente supera la fine della clip; usa muto o accorcia")
        if s.fade not in ("", "entrata", "uscita", "entrambe"):
            problems.append(f"{where}: dissolvenza deve essere entrata, uscita o entrambe")
        if not 0 <= s.light <= 0.5:
            problems.append(f"{where}: luce va da 0 a 0.5")
        for sound in s.sounds:
            problems += [f"{where}: {p}" for p in _check_sound(sound, s, clips, folder)]
    return problems


# --- filters --------------------------------------------------------------------

# What every rendered frame is, and is tagged as: GoPro clips are full range and
# phone clips TV range, and one stream of the edit can only be one of them.
BT709_TV = "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"


def hdr_to_sdr(transfer: str) -> list[str]:
    """The filters that bring an HDR clip to bt709.

    HLG is made to be watched as it is on an SDR screen, so its curve is kept and
    only the wider colors are converted: a tonemap (hable) turned faces red. PQ
    has no such reading and needs the tonemap.
    """
    source = "min=bt2020nc:pin=bt2020:t=linear"
    if transfer == HLG:
        steps = [f"zscale=tin=bt709:{source}:npl=100", "format=gbrpf32le", "zscale=p=bt709"]
    else:
        steps = [f"zscale=tin={transfer}:{source}:npl=203", "format=gbrpf32le", "zscale=p=bt709",
                 "tonemap=hable:desat=0"]
    # the phone's HDR side data would stay on frames that are no longer HDR
    return steps + ["zscale=t=bt709:m=bt709:r=tv", "format=yuv420p", "sidedata=mode=delete"]


def escape_text(text: str) -> str:
    return (text.replace("\\", "\\\\").replace("'", "’").replace(":", "\\:")
            .replace("%", "\\%"))


def atempo(speed: float) -> str:
    """atempo filters for any speed: each one accepts 0.5–2."""
    parts = []
    while speed > 2.0:
        parts.append("atempo=2.0")
        speed /= 2.0
    while speed < 0.5:
        parts.append("atempo=0.5")
        speed /= 0.5
    parts.append(f"atempo={speed:.4f}")
    return ",".join(parts)


def video_filter(s: Segment, clip: Clip, width: int, height: int, font: str, title_font: str) -> str:
    duration = s.out_duration
    steps = []
    if clip.hdr:
        steps += hdr_to_sdr(clip.transfer)
    steps += [
        f"setpts=(PTS-STARTPTS)/{s.speed}",
        "fps=30000/1001",
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos"
        ":out_range=tv:out_color_matrix=bt709",
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
    ]
    if s.light:
        steps.append(f"eq=gamma={1 + s.light:.2f}:saturation={1 + s.light / 3:.2f}")
    k = height / 1080
    if s.caption:  # lasts CAPTION_SEC
        steps.append(
            f"drawtext=fontfile='{font}':text='{escape_text(s.caption)}':x={int(60 * k)}:y=h-{int(110 * k)}"
            f":fontsize={int(40 * k)}:fontcolor=white:shadowcolor=black@0.8:shadowx={int(2 * k)}:shadowy={int(2 * k)}"
            ":alpha='if(lt(t,0.4),t/0.4,if(lt(t,4.6),1,if(lt(t,5),(5-t)/0.4,0)))'"
        )
    for i, line in enumerate(s.title.split("\n") if s.title else []):
        size = int((110 if i == 0 else 50) * k)
        y = f"(h/2)-{int(70 * k)}" if i == 0 else f"(h/2)+{int((60 + 60 * (i - 1)) * k)}"
        steps.append(
            f"drawtext=fontfile='{title_font if i == 0 else font}':text='{escape_text(line)}'"
            f":x=(w-text_w)/2:y={y}:fontsize={size}:fontcolor=white:shadowcolor=black@0.8"
            f":shadowx={int(3 * k)}:shadowy={int(3 * k)}"
            f":alpha='if(lt(t,0.6),t/0.6,if(lt(t,{duration - 0.8:.2f}),1,max(0,({duration:.2f}-t)/0.8)))'"
        )
    if s.fades_in:
        steps.append("fade=t=in:st=0:d=0.8")
    if s.fades_out:
        steps.append(f"fade=t=out:st={max(0.0, duration - 0.8):.2f}:d=0.8")
    # the last frame is repeated when the clip ends a few frames early: the command
    # takes exactly the segment's frames
    steps += ["format=yuv420p", BT709_TV, "tpad=stop_mode=clone:stop_duration=1"]
    return ",".join(steps)


def ignore_rotation(unrotated: bool) -> list[str]:
    """Input options that make ffmpeg ignore a clip's wrong rotation flag.

    -display_rotation 0 rather than -noautorotate: with -noautorotate the output
    keeps the flag, and a player would turn the frames, captions included.
    """
    return ["-display_rotation", "0"] if unrotated else []


def segment_command(s: Segment, clip: Clip, source: Path, unrotated: bool, quality: dict,
                    font: str, title_font: str, output: Path) -> list[str]:
    """Render a segment's frames, without audio: riprese_audio.py builds the edit's audio whole."""
    # half a frame of the clip early, so the first frame is the nearest one and not the next
    seek = max(0.0, s.first_moment - 0.5 / clip.fps)
    length = s.frames * s.speed / OUTPUT_FPS + 0.2 * s.speed
    return [
        "ffmpeg", "-v", "error", "-y", *ignore_rotation(unrotated),
        "-ss", f"{seek:.4f}", "-t", f"{length:.4f}", "-i", str(source),
        "-filter_complex", f"[0:v]{video_filter(s, clip, quality['w'], quality['h'], font, title_font)}[v]",
        "-map", "[v]", "-an", "-frames:v", str(s.frames),
        "-c:v", quality["codec"], "-preset", "p5", "-rc", "vbr", "-cq", str(quality["cq"]), "-b:v", "0",
        "-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709",
        "-color_trc", "bt709", str(output),
    ]


def picture(s: Segment) -> Segment:
    """The segment without what only its audio depends on: what its rendered frames depend on."""
    return replace(s, audio="originale", volume=None, sounds=())


def edit_map(segments: list[Segment]) -> list[dict]:
    """Each segment with its start and end in the edit, for corrections."""
    out, at = [], 0
    for s in segments:
        out.append({"inizio": round(at / OUTPUT_FPS, 2), "fine": round((at + s.frames) / OUTPUT_FPS, 2),
                    "clip": s.clip, "da": s.start, "a": s.end, "velocita": s.speed})
        at += s.frames
    return out
