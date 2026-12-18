# Edit the footage of an outing

GoPro and phone clips of an outing (a caving trip, a hike), several people
speaking, become one video that tells the outing in order. The spec is
[Footage of an outing](../../../docs/features/edit-video/product/edit-a-video.md#footage-of-an-outing).
The OBS steps of `SKILL.md` do not apply here (no `importa.py`, `prepara.py`,
`monta.py`, `tagli.json`, silences); its rules on what you may do, on
`note.md`, and on corrections and done do, as adapted below.

## Rules

- **Never** move, rename, or write anything in the clip folder: the clips stay
  where the user put them
  ([ADR 0003](../../../docs/adr/0003-footage-stays-where-the-user-put-it.md)).
  Every file you write goes in the video's folder, `videos/<date>-<name>/`.
- The clips' names must start with their number in the outing's order
  (`017 2026-12-11 17-41-55 GX013115.MP4`). If they do not, ask the user to
  number them; do not rename them yourself.
- Render the preview only after the user approves the segment list, and the
  final edit only when the user says the preview is final.
- Never write `montaggio.mlt` yourself: `riprese_shotcut.py` writes it, then
  it is the user's, in Shotcut.

## Steps

1. **Prepare.** Run in the background
   `python scripts/riprese_prepara.py "<clip folder>" <video folder>`. It
   writes `clip.json`, `audio-tutte-le-clip.wav`, and `fotogrammi/`, and prints
   one line per clip. A note beside the clips (how their times were fixed,
   what each part is) is material: read it.
2. **Transcribe**, in the background, right after:
   `python scripts/riprese_trascrizione.py <video folder> [--persone N]`, with
   `--persone` only if the user said how many people speak. It opens Docker
   Desktop if it is closed. It writes `trascrizione-per-clip.md`.
3. **Ask the user**, in one question each, while the transcription runs:
   - the kind of video: a story of 10–15 minutes (recommended), a highlight of
     4–6 minutes, or a vertical short;
   - music: the scripts use only the original audio; music the user supplies
     is not supported yet, so say so;
   - where it will be published. When it is public, the user confirms the
     consent of the people recognizable in it.
4. **Look.** Read every sheet in `fotogrammi/` and the transcript per clip.
   - A clip flagged "ruotata": compare a frame read as usual with one read
     with `-display_rotation 0`, which ignores the flag; if the second is
     upright, list the clip in `senza_rotazione`.
   - Find the story: the goal said at the start, the turning points, the
     payoff, the way back.
   - Flag for cutting: strangers' faces when the video is not just for
     friends, number plates, private conversations (disputes, people named
     who are not there), blasphemy. The transcriber hides some swear words
     with asterisks (`c***o`), so search for `*` as well as the words.
   - Note dark, shaky, or black stretches: a clip filmed from a pocket may
     still have useful audio.
5. **Segment list.** Write `segmenti.json`; a script that builds it is fine
   for long lists. Each segment has `clip`, `da`, `a` (seconds of the clip),
   and optionally `velocita`, `audio` (`originale`, `ambiente`, `muto`),
   `volume`, `scritta`, `titolo`, `luce`, `dissolvenza`, `suoni`; the format is
   in the docstring of `scripts/riprese_monta.py`. For wrong rotations use
   `{"senza_rotazione": ["023"], "segmenti": [...]}`.
   - Start and end each spoken segment on the sentence times of the
     transcript per clip. A sentence marked `↦ NNN` continues in clip NNN:
     take its end from the start of that clip.
   - Open on the strongest shot with the title, slowed down if the clip is at
     120 fps (`velocita` 0.25, `audio` `ambiente`); close on a quiet shot with
     the title and `dissolvenza` `uscita`.
   - A `scritta` with place and time where the story moves on: the times come
     from the clip names plus the time in the clip.
   - Speed up silent walks (`velocita` 4, `audio` `ambiente`); lift dark cave
     clips with `luce` 0.2–0.35.
   - A swear word in a sentence worth keeping can be covered instead of cut, if
     the user agrees: the word becomes a segment of its own with `audio`
     `muto`, and its `suoni` lay a phrase or a noise over it. Leave `volume` at
     its default unless the user asks: each clip is already brought toward the
     same loudness.
   - Run `python scripts/riprese_monta.py <video folder> --stima`: it refuses
     segments that pass the end of a clip or slow it too much, and gives the
     length. Trim until the length fits the kind of video.
6. **Proposal.** Show the user the scenes in order, each with its time span
   and what happens, what you left out and why, the length, and what the
   frame check found. Keep in `note.md` the decisions, the leftovers, and
   what was removed for privacy.
7. **Cut in Shotcut.** The user refines the proposal by hand in Shotcut
   ([ADR 0004](../../../docs/adr/0004-footage-is-cut-in-shotcut.md)). Right
   after step 5, run in the background
   `python scripts/riprese_shotcut.py <video folder> copie`: a light working
   copy of each clip in `copie-shotcut/`, upright, in SDR, with the clip's
   number, its time, and the time of day on every frame (GoPro clips take
   about a sixth of their length). Then run
   `python scripts/riprese_shotcut.py <video folder> crea`, which writes
   `montaggio.mlt`, and tell the user, with its full path:
   - open it in Shotcut: the proposal is on track V1, and every clip whole is
     in the Playlist, to bring back a stretch;
   - trim, move, split, or remove pieces on V1, change a speed in
     Properties, then save with Ctrl+S and say so;
   - to cover a word, split the piece around it, give the middle one the Mute
     filter, and put the sound on an audio track; its level is the Gain /
     Volume filter;
   - only V1 and the audio tracks count: other video tracks, other filters,
     text, and gaps are left out of the edit, and a transition becomes a
     straight cut in its middle.

   When the user has saved, run
   `python scripts/riprese_shotcut.py <video folder> leggi`. It writes
   `segmenti.json` from the project, keeping the previous one as
   `segmenti-<n>.json`, gives each piece the caption, title, and kind of audio
   of the segment it came from, and takes from the project the speeds, the
   muted pieces, and the sounds laid over them. Report every `ATTENZIONE` line: a
   caption or title whose piece was removed must be placed again if the user
   wants it. If it says Shotcut has unsaved changes, ask the user to save.
   The user saving and saying so approves the list; one who approves it
   without opening Shotcut goes straight to step 8.
8. **Preview.** Run in the background
   `python scripts/riprese_monta.py <video folder>` (1080p, about a third of
   the edit's length on this PC). Then check it:
   - one frame from the middle of each segment of `montaggio.json` on a sheet,
     to catch wrong rotation and black or upside-down shots;
   - the transcript of the preview (`transcribe` from the `trascrittore`
     skill, with `--out-dir` the video folder), matched with `montaggio.json`,
     for sentences cut at a join and swearing left in.

   Report the length and every problem with its time in the preview. Send the
   preview with its path; past 500 MB it shows only in the desktop app.
9. **Corrections.** The user corrects either in Shotcut, saving and asking
   you to read it (`leggi`, then step 8), or by quoting times of the preview.
   For those, map the times with `montaggio.json`; run `leggi` first, so
   nothing the user did in Shotcut is lost, then copy `segmenti.json` to
   `segmenti-<n>.json` with the next free n and change it. A sound belongs to
   the segment it starts on and moves with it; `inizio` counts from that
   segment's start, so change it too when you move the start. Ask the user to
   save and close the project in Shotcut, and run `crea --forza`: it keeps
   the old project as `montaggio-<n>.mlt` and refuses while Shotcut has it
   open. Then step 8 again: only the segments whose picture changed are rendered,
   so splitting a piece costs its new parts alone, and a render stopped halfway
   goes on from there when you run it again (`--solo 3,7` renders only those,
   again if they were done).
10. **Final.** When the user says the preview is final:
   `python scripts/riprese_monta.py <video folder> --qualita finale` (4K
   HEVC, in the background). Then write `descrizione.txt` and `tag.txt` as in
   step 3 and 4 of [Done](SKILL.md#done), with the chapters at the captions,
   and offer thumbnails. The working copies can then go to the Recycle Bin,
   with the user's agreement: `copie` makes them again.
