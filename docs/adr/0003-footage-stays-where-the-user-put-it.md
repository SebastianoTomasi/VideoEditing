# The clips of an outing stay where the user put them

The footage of an outing (GoPro and phone clips) is not moved into the video's
folder, unlike OBS recordings
([ADR 0001](0001-recordings-move-into-the-video-folder.md)). The clips stay in
the folder the user prepared, where they are already numbered in the order of
the outing, often with a note beside them; the video's folder records that
folder in `clip.json`. The scripts read the clips and never write to that
folder.

## Considered options

- **Moving the clips into `videos/`, as for OBS:** rejected. An outing is tens
  of gigabytes (the first one, 30 GB in 80 clips) that the user has already
  copied off the cards and sorted by hand; moving them again gains nothing, and
  the user's own folder is where they look for them.

## Consequences

- If the user moves or renames the clip folder, `clip.json` must be written
  again with `riprese_prepara.py`.
- `originali.py` does not delete clips: the user deletes them by hand.
