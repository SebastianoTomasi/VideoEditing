"""Transcribe the joined audio of an outing and split the transcript by clip.

    python scripts/riprese_trascrizione.py <video folder> [--persone N]

Transcribes audio-tutte-le-clip.wav once, if it has no transcript yet, then
writes trascrizione-per-clip.md: one heading per clip and one line per
sentence, with times in seconds of the clip. A sentence that runs into the
next clip ends at the end of its own clip and is marked "↦ NNN". Pass
--persone only when the number of people who speak is known.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from comune import NoSegments, main_wrapper, transcribe, transcript_path  # noqa: E402
from riprese_comune import (  # noqa: E402
    CLIP_TRANSCRIPT, JOINED_AUDIO, compact_transcript, read_clips, sentences_by_clip,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Trascrive l'audio delle clip e lo divide per clip.")
    parser.add_argument("video", type=Path, help="cartella del video in videos/")
    parser.add_argument("--persone", type=int, default=None, help="quante persone parlano, se lo sai")
    args = parser.parse_args()

    _, clips = read_clips(args.video)
    audio = args.video / JOINED_AUDIO
    path = transcript_path(audio)
    if not path.is_file():
        path = transcribe(audio, args.video, speakers=args.persone)
    data = json.loads(path.read_text(encoding="utf-8"))
    turns = data.get("turns", [])
    if not any("segments" in turn for turn in turns):
        raise NoSegments(path)
    sentences = sentences_by_clip(turns, list(clips.values()))
    out = args.video / CLIP_TRANSCRIPT
    out.write_text(compact_transcript(sentences, list(clips.values())), encoding="utf-8")
    speakers = sorted({s.speaker for s in sentences})
    print(f"{len(sentences)} frasi in {out.name}; voci: {', '.join(speakers)}")


if __name__ == "__main__":
    main_wrapper(main)
