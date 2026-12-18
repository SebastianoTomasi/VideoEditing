# Edit a video — script mechanics

**Status:** accepted

## Scope

How the `edit-video` scripts work inside, with the starting values the user
delegated, to be calibrated on the first videos. What each script is
responsible for and guarantees is in the feature's
[components](../architecture/edit-pipeline.md).

## Dependencies

- [Components](../architecture/edit-pipeline.md#components) and
  [Invariants and failures](../architecture/edit-pipeline.md#invariants-and-failures)
  — the mechanics below satisfy them.
- [Transcriber](../../../architecture/architecture-foundation.md#transcriber)
  — the scripts find transcripts where it writes them.

## Runtime

Python 3 standard library only, run with the system `python`, with no virtual
environment. External tools are called with argument lists, never through a
shell, so paths with spaces work.

## Transcripts

- A file's `<nome>` is its name without extension written as the transcriber
  writes names: without accents, lowercase, each run of characters other than
  a–z and 0–9 replaced by one hyphen.
- A file's JSON transcript is `<nome>/<nome>-trascrizione.json` beside it, or
  `<nome>-trascrizione.json` beside a file the transcriber moved into that
  folder, or `<file name without extension> - trascrizione.json` beside it in
  older folders. When several exist, the scripts read the newest. Files whose
  names differ only in case, accents or punctuation share the `<nome>`
  places, so a transcript there counts only if its `file` names this file.
- The scripts run the transcriber with `--out-dir` set to the video's folder
  and read the transcript at the path its summary gives.

## importa.py

- A recording's transcripts are the `.json` and `.txt` files named as in
  [Transcripts](#transcripts), in any of those places; they move with it,
  keeping their names and their `<nome>` folder. That folder, in the OBS
  folder, is removed once the move leaves it empty.
- A recording already under `videos/` is left where it is. Before the first
  move, every source must exist and no target may exist.
- A new cut list names the recordings in the order given, as absolute paths
  with forward slashes, and has no changes.
- Every JSON file directly in the folder (the cut lists, `montaggio.json`,
  `controllo.json`, `silenzi.json`) and every moved transcript has each key or
  string that names a moved recording, compared as a Windows path, replaced
  with the new path, keeping its slashes and the file's layout. A move on the same drive keeps the size and
  modification time, so the cached silences stay valid.

## originali.py

- A folder's recordings are the entries of its `tagli.json` that sit in the
  folder and exist. Its edit counts as final when `descrizione.txt` exists,
  since the agent writes it when the user says the edit is final.
- The list gives each folder's recordings, their total size, whether the edit
  is final, and the other folders whose `tagli.json` names them.
- `--cestina` sends each recording to the Recycle Bin with `SHFileOperationW`
  and `FOF_ALLOWUNDO`, without asking but with `FOF_WANTNUKEWARNING`, so that
  Windows asks before deleting for good a file too large for the Recycle Bin.
  It then checks that the file is gone.

## prepara.py

- Silences come from `ffmpeg … -af silencedetect`, starting at −35 dB and
  0.3 s, cached in the video's folder.
- Each line of the compact transcript is one transcriber segment,
  `[start–end] (+pause) text`, in the recording's seconds.
- A possible retake is a segment followed, among the next three that start
  within 30 s of it, by one that repeats it: the earlier is a prefix of the
  later, their first ten words share a run of at least four, or their texts
  are at least 80 % similar (`difflib`). The window counts from the start of
  the attempt because the transcriber may stretch its last word over the pause
  that follows.
- Audio without text is a gap between segments with at least 1.5 s of sound
  outside measured silences: speech the transcriber may have dropped. Shorter
  sounds are mostly fillers and breaths.
- A wait is a measured silence longer than 5 s.
- OBS markers come from `ffprobe -show_chapters` and are printed where they
  fall.

## monta.py

- One ffmpeg run renders the whole edit: one input per recording, one
  `trim`/`atrim` chain per kept stretch, joined with `concat`. The filter graph
  goes in a file passed with `-/filter_complex`, because Windows limits a
  command line to 32,767 characters.
- Each cut edge moves to the nearest point inside a measured silence, leaving
  30–200 ms of silence beside the speech, and every join gets a 30 ms audio
  fade-out and fade-in.
- A wait keeps 1 s at normal speed at each end; the middle plays at the speed
  that makes the whole wait last 4 s, with the video through `setpts` and the
  audio replaced with silence.
- Loudness: a first `loudnorm` pass measures, and the render applies it in
  linear mode to −14 LUFS and −1.5 dBTP, at 48 kHz.
- Video is encoded with `h264_nvenc` at high quality, keeping the first
  recording's resolution and frame rate; other recordings are scaled and
  converted to match, with a warning. Audio is AAC.

- `--stima` stops after building the timeline: it prints the length of the
  edit and refuses cuts with no silence, for the proposal.
- `montaggio.json` records every piece with its times in the edit and in its
  recording, so that controlla.py and the agent can map edit times back.

## fotogrammi.py

- One frame every `--ogni` seconds (20 by default), optionally cropped, scaled
  to 480 px wide, labelled with its time by `drawtext`, and tiled 4×3 into
  `foglio_NN.png`.

## controlla.py

- After the transcriber transcribes the edit, the words around each join are
  compared with the words the cut list keeps there. A missing or repeated
  sentence, or a word that does not match, becomes a potential problem with
  its time in the edit.
- Word times are estimated by spreading a segment's words over its spoken
  parts, skipping the measured silences inside it. Extra words heard near a
  join that belong to a sentence the cut edge goes through are not reported,
  because which of its words stay cannot be told; missing or different words
  still are.
- `ffprobe` checks the edit's duration against the one the cut list predicts.
- `montaggio.srt` is written from the segments of the edit's transcript, only
  when the whole edit is checked.
- Every check saves the edit map it checked in `controllo.json`. With
  `--cambiate`, a join has changed when what the edit plays within 15 s of it,
  as stretches of the recordings matched by path, matches no join of the saved
  map; a join that only moved in the edit is unchanged. Without
  `controllo.json`, `--cambiate` checks the whole edit.
- Each changed join gets its own stretch of the edit, 15 s on each side, so it
  sits in the middle of one of the transcriber's 30 s windows. The stretches
  go into one 16 kHz mono `giunzioni.wav`, 30 s of silence apart so that no
  window holds two of them, and the transcriber runs once. The heard words get
  back their time in the edit. Each stretch is compared on its own with the
  words the cut list keeps there, at the changed joins at least 5 s from its
  cut edges, and a problem two stretches find is reported once.

Most of these choices come from the research in
[video-editing-repos-research.md](../../../sources/video-editing-repos-research.md).

## The footage scripts

- **`riprese_prepara.py`:** clips are the `.mp4` and `.mov` files of the
  folder, in name order; the first word of the name is the clip's number and
  must be unique. `ffprobe` gives each clip's length, frame rate, color
  transfer (`arib-std-b67` or `smpte2084` is HDR), and rotation from the
  display matrix. Each clip's audio becomes 16 kHz mono WAV, joined with the
  concat demuxer; a clip's start in the joined audio is the sum of the WAV
  lengths before it, which can differ from the video's length. Frames: one
  every 10 s, at least 3 and at most 24 a clip, 384×216, 25 to a sheet.
- **`riprese_trascrizione.py`:** a sentence belongs to the clip where it
  starts; one that runs past the end of its clip is clamped there and marked
  with the next clip's number, because the joined audio lets a sentence cross
  two clips.
- **`riprese_monta.py`, the picture:** each segment is its own ffmpeg run
  without audio (seek, then `setpts` for the speed, `fps=30000/1001`, scale and
  pad to 16:9), so a correction renders again only the segments whose picture
  changed. A segment's length is the difference between the frames of its two
  ends, the same count as in the Shotcut project, so pieces of a split add up
  to the whole; `-frames:v` takes exactly that many, the last one repeated when
  the clip ends a few frames early, and `ffprobe` counts them before the
  segment is kept. The seek goes half a source frame early, so the first frame
  is the nearest one. A clip listed in `senza_rotazione` is read with
  `-display_rotation 0`, for a clip whose rotation flag is wrong: with
  `-noautorotate` the output kept the flag, and a player turned the frames,
  captions included. A rendered segment is named after the clip and a hash of
  the ffmpeg command that makes it, without the folders, so the same frames are
  found again wherever the segment is in the list, two equal segments share a
  file, and a change in how segments are rendered renders them all again. It is
  written to a `.parziale.mp4` file first: a file with its final name is a
  finished segment, and a render stopped halfway goes on from the first one
  missing. `--solo` renders only the ones given, and nothing is joined while
  others are missing. Once the edit is joined, the segments it no longer uses
  are deleted, by that form of name, so nothing else in the folder is
  touched. Video is encoded on the
  GPU: H.264 NVENC at CQ 26 for the 1080p preview, HEVC NVENC at CQ 19 for the
  2160p edit, and the segments are joined with the concat demuxer.
- **Color:** GoPro clips are full range and phone clips TV range, and one
  stream can only be one of them, so `scale` brings every segment to TV range
  and the bt709 matrix, and the frames and the encoder are tagged the same. An
  HLG clip keeps its curve, which is made to be watched as it is on an SDR
  screen, and only its colors are converted from bt2020 with `zscale`: with
  `tonemap=hable` faces came out red
  ([compared](../sources/footage-audio-and-color-checks.md#hlg-to-sdr)). A PQ
  clip still goes through `tonemap=hable`. The HDR side data is dropped.
- **`riprese_audio.py`, used by `riprese_monta.py`:** the whole audio is built
  on one file of raw 32-bit float stereo at 48 kHz, where frame n starts at
  sample 1601.6 n, rounded. ffmpeg gives each segment's audio as exactly as
  many samples as its frames take, and Python adds them where they overlap: at
  a cut, each side goes 0.05 s past it and the two cross-fade (longer brought
  back pieces of the words cut); where a segment goes on from the one before,
  nothing is faded; beside a muted segment, and where the clip has nothing
  more or what follows in it is muted elsewhere in the edit, a 0.01 s fade
  stops the click. Original audio follows the speed through
  chained `atempo`; ambient audio is the clip's own sound at normal speed from
  the segment's start: for a slowed segment it runs past the segment's end, and
  falls silent where it meets a muted stretch.
- **Loudness:** each clip is measured on the stretches that are heard
  (`ebur128`) and brought toward −20 LUFS, by at most +13 or −8 dB so a quiet
  clip does not become hiss; a sound laid over the edit follows the gain of the
  clip under its middle, or of the nearest heard one if that clip never is,
  because the user set its level against what is heard there. The
  whole goes through `acompressor` (2.5:1 above −22 dB), one-pass `loudnorm` to
  −14 LUFS, and `alimiter` at −2.5 dBFS and 192 kHz, since loudnorm alone lets
  peaks past 0 dBFS. The limiter takes some loudness away: the gain before it
  is raised, measuring up to three times. The AAC is at 256 kb/s without
  ffmpeg's noise substitution, intensity stereo, and temporal noise shaping,
  which brought single peaks back past 0 dBFS
  ([measured](../sources/footage-audio-and-color-checks.md#loudness-and-peaks)).
- **`riprese_shotcut.py`:** the working copies are 1280×720 H.264 (NVENC,
  CQ 26) at 29.97 fps with AAC audio, a keyframe every 15 frames and no
  B-frames so Shotcut seeks to any frame quickly, padded to 16:9. A clip
  needing neither HDR conversion nor rotation is decoded and scaled on the
  GPU (`scale_cuda`), at about 6 times real time for a GoPro 4K 120 fps clip
  against about 2 when the frames come down to the CPU. Every frame shows the
  clip's number and `%{pts:hms}`, and the time of day when the clip's name
  holds it, both with `drawtext`. A copy is made again when the clip, its
  `senza_rotazione`, or the way copies are made changes (`firme.json` in the
  copies' folder). The project is MLT XML as Shotcut 26.11.15 saves it: one
  `avformat-novalidate` chain per copy, a `main_bin` playlist with every clip
  whole, a black background track, track V1, as many audio tracks as
  overlapping sounds need, and a tractor with Shotcut's `mix` and `cairoblend`
  transitions; times are written as frames, and a changed speed is a
  `timewarp` producer (`<speed>:<path>`). Every piece and every sound has its
  own producer, apart from the Playlist's. A muted segment has Shotcut's Mute
  filter (`volume` with `shotcut:filter` `muteVolume`), and a sound's level is
  its Gain / Volume filter (`audioGain`, `level` in dB). Reading accepts
  frames, clock time, and SMPTE timecode, a clock time taken to the nearest
  frame as MLT does (Shotcut writes it to the millisecond), takes V1 as the first video track of
  the tractor marked `shotcut`, multiplies a timewarp piece's times by its
  speed, and turns a transition (a tractor with two tracks) into a cut in its
  middle, so the length does not change. A piece is muted by a Mute filter that
  is switched on, over the frames it covers, or when its producer's audio is
  off (`audio_index` or `astream` at −1, as after Detach Audio). A sound goes
  to the piece it starts on, with its offset from that piece's start and the
  sum of the Gain / Volume filters of its clip and its track; a gain with
  keyframes or on part of the sound, a changed speed, and a transition on an
  audio track are reported, like a muted sound, one that passes the end of the
  edit, a muted segment heard again, a piece slowed in Shotcut, and a caption,
  title, or fade left on a piece too short for it. Each piece takes its settings from
  the old segment of its clip it overlaps most (then the one at the same
  speed, then the one with the closer edges), and an edge on the same frame as
  the old one keeps the old time. Shotcut's unsaved changes are its autosave
  file, named after the MD5 of the project's path, and an open project shows
  in its window title, read with `tasklist /V`
  ([observed](../sources/free-video-editors-research.md#checked-on-the-first-outing-17-december-2026)).
