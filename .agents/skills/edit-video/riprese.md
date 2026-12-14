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
   - A clip flagged "ruotata": compare a frame read with and without
     `-noautorotate`; if the one without is upright, list the clip in
     `senza_rotazione`.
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
   `volume`, `scritta`, `titolo`, `luce`, `dissolvenza`; the format is in the
   docstring of `scripts/riprese_monta.py`. For wrong rotations use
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
   - Run `python scripts/riprese_monta.py <video folder> --stima`: it refuses
     segments that pass the end of a clip or slow it too much, and gives the
     length. Trim until the length fits the kind of video.
6. **Proposal.** Show the user the scenes in order, each with its time span
   and what happens, what you left out and why, the length, and what the
   frame check found. Keep in `note.md` the decisions, the leftovers, and
   what was removed for privacy. Wait for approval.
7. **Preview.** Run in the background
   `python scripts/riprese_monta.py <video folder>` (1080p, about a third of
   the edit's length on this PC). Then check it:
   - one frame from the middle of each segment of `montaggio.json` on a sheet,
     to catch wrong rotation and black or upside-down shots;
   - the transcript of the preview (`transcribe` from the `trascrittore`
     skill, with `--out-dir` the video folder), matched with `montaggio.json`,
     for sentences cut at a join and swearing left in.

   Report the length and every problem with its time in the preview. Send the
   preview with its path; past 500 MB it shows only in the desktop app.
8. **Corrections.** Copy `segmenti.json` to `segmenti-<n>.json` with the next
   free n, change it, run step 7 again: only the segments that changed are
   rendered again (`--solo 3,7` forces some).
9. **Final.** When the user says the preview is final:
   `python scripts/riprese_monta.py <video folder> --qualita finale` (4K
   HEVC, in the background). Then write `descrizione.txt` and `tag.txt` as in
   step 3 and 4 of [Done](SKILL.md#done), with the chapters at the captions,
   and offer thumbnails.
