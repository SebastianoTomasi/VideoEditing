"""Shared helpers for the footage scripts (GoPro and phone clips of an outing).

The clips stay in the folder where the user put them; the video's folder holds
clip.json (what each clip is and where its audio sits in the joined audio),
segmenti.json (the edit, segment by segment), and what the scripts write.
Only the standard library is used.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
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

    @property
    def out_duration(self) -> float:
        return (self.end - self.start) / self.speed


_KEYS = {"clip": "clip", "da": "start", "a": "end", "velocita": "speed", "audio": "audio",
         "volume": "volume", "scritta": "caption", "titolo": "title", "luce": "light",
         "dissolvenza": "fade"}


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
        values.setdefault("audio", "originale" if float(values.get("speed", 1)) == 1 else "ambiente")
        segments.append(Segment(**values))
    return segments, unrotated


def check_segments(segments: list[Segment], clips: dict[str, Clip]) -> list[str]:
    """Every problem that would make a segment render wrong, one message each."""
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
        elif s.speed < 1 and clip.fps * s.speed < OUTPUT_FPS - 0.5:
            problems.append(
                f"{where}: a {clip.fps:g} fps si può rallentare al massimo a "
                f"{OUTPUT_FPS / clip.fps:.2f}, non a {s.speed}"
            )
        if s.audio not in ("originale", "ambiente", "muto"):
            problems.append(f"{where}: audio deve essere originale, ambiente o muto")
        if s.audio == "ambiente" and s.start + s.out_duration > clip.duration + END_TOLERANCE_SEC:
            problems.append(f"{where}: l'audio ambiente supera la fine della clip; usa muto o accorcia")
        if s.fade not in ("", "entrata", "uscita", "entrambe"):
            problems.append(f"{where}: dissolvenza deve essere entrata, uscita o entrambe")
        if not 0 <= s.light <= 0.5:
            problems.append(f"{where}: luce va da 0 a 0.5")
    return problems


# --- filters --------------------------------------------------------------------

HDR_TO_SDR = [
    "zscale=t=linear:npl=203", "format=gbrpf32le", "zscale=p=bt709",
    "tonemap=hable:desat=0", "zscale=t=bt709:m=bt709:r=tv", "format=yuv420p",
]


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
        steps += [f"zscale=tin={clip.transfer}:min=bt2020nc:pin=bt2020:" + HDR_TO_SDR[0].split("=", 1)[1]]
        steps += HDR_TO_SDR[1:]
    steps += [
        f"setpts=(PTS-STARTPTS)/{s.speed}",
        "fps=30000/1001",
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos",
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
    ]
    if s.light:
        steps.append(f"eq=gamma={1 + s.light:.2f}:saturation={1 + s.light / 3:.2f}")
    k = height / 1080
    if s.caption:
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
    if s.fade in ("entrata", "entrambe"):
        steps.append("fade=t=in:st=0:d=0.8")
    if s.fade in ("uscita", "entrambe"):
        steps.append(f"fade=t=out:st={max(0.0, duration - 0.8):.2f}:d=0.8")
    steps.append("format=yuv420p")
    return ",".join(steps)


def audio_filter(s: Segment) -> str:
    """The audio chain ending in [a]. Input [0:a] is the segment, [1:a] the ambient stretch."""
    duration = s.out_duration
    long_in = s.fade in ("entrata", "entrambe")
    long_out = s.fade in ("uscita", "entrambe")
    if s.audio == "originale":
        volume = 1.0 if s.volume is None else s.volume
        chain = "[0:a]asetpts=PTS-STARTPTS," + (atempo(s.speed) + "," if s.speed != 1 else "") + f"volume={volume}"
    elif s.audio == "ambiente":
        volume = 0.6 if s.volume is None else s.volume
        chain = f"[1:a]asetpts=PTS-STARTPTS,volume={volume},apad"
    else:
        chain = "anullsrc=r=48000:cl=stereo"
    fade_in = "afade=t=in:d=0.8" if long_in else "afade=t=in:d=0.05"
    fade_out = (f"afade=t=out:st={max(0.0, duration - 0.8):.3f}:d=0.8" if long_out
                else f"afade=t=out:st={max(0.0, duration - 0.05):.3f}:d=0.05")
    return (chain + f",aresample=48000,aformat=channel_layouts=stereo,atrim=0:{duration:.3f},"
            + f"{fade_in},{fade_out}[a]")


def ignore_rotation(unrotated: bool) -> list[str]:
    """Input options that make ffmpeg ignore a clip's wrong rotation flag.

    -display_rotation 0 rather than -noautorotate: with -noautorotate the output
    keeps the flag, and a player would turn the frames, captions included.
    """
    return ["-display_rotation", "0"] if unrotated else []


def segment_command(s: Segment, clip: Clip, source: Path, unrotated: bool, quality: dict,
                    font: str, title_font: str, output: Path) -> list[str]:
    rotation = ignore_rotation(unrotated)
    cmd = ["ffmpeg", "-v", "error", "-y", *rotation,
           "-ss", f"{s.start:.3f}", "-t", f"{s.end - s.start:.3f}", "-i", str(source)]
    if s.audio == "ambiente":
        cmd += ["-ss", f"{s.start:.3f}", "-t", f"{s.out_duration:.3f}", "-i", str(source)]
    graph = f"[0:v]{video_filter(s, clip, quality['w'], quality['h'], font, title_font)}[v];{audio_filter(s)}"
    return cmd + [
        "-filter_complex", graph, "-map", "[v]", "-map", "[a]", "-t", f"{s.out_duration:.3f}",
        "-c:v", quality["codec"], "-preset", "p5", "-rc", "vbr", "-cq", str(quality["cq"]), "-b:v", "0",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", str(output),
    ]


def edit_map(segments: list[Segment]) -> list[dict]:
    """Each segment with its start and end in the edit, for corrections."""
    out, t = [], 0.0
    for s in segments:
        out.append({"inizio": round(t, 2), "fine": round(t + s.out_duration, 2),
                    "clip": s.clip, "da": s.start, "a": s.end, "velocita": s.speed})
        t += s.out_duration
    return out
