# The footage of an outing is cut in Shotcut

For the footage of an outing the user refines the agent's segment list by
hand in Shotcut, a free video editor. The agent writes the proposal as a
Shotcut project, on light working copies of the clips, and reads back the
project the user saved; the edit is still rendered by `riprese_monta.py` from
the clips. Screencasts keep the cut list in the conversation: their cuts come
from the transcript, while an outing's choices are about what the clips show,
which the user judges by watching them.

The research that compared the editors is in
[free-video-editors-research.md](../features/edit-video/sources/free-video-editors-research.md).

## Considered options

- **Times quoted in the conversation, as for screencasts:** rejected for
  footage. Choosing among 80 clips is watching, not reading a table.
- **A review page written for the first outing,** a browser page with marks
  over one long video of every clip: rejected. It worked, but it was code to
  keep for one task that editors do, its marks lived in the browser's storage,
  and every change in the order of the clips had to move them.
- **Kdenlive:** its maintainers say the project file is not a defined interface
  and may change; through OpenTimelineIO rotation and text do not travel.
- **DaVinci Resolve, free edition:** its project is a database, not a file the
  agent can write, and since 21.1 scripting is in the paid edition only; the
  free edition also does not decode HEVC on the GPU.
- **OpenShot, Olive, LosslessCut:** OpenShot's project format and rendering a
  saved project are not documented, Olive is unmaintained alpha software, and
  LosslessCut keeps segments per file rather than a timeline.
- **Rendering the edit with Shotcut or its `melt`:** rejected. The captions,
  titles, HDR conversion, loudness, and 4K encoding stay in `riprese_monta.py`,
  so the same segment list keeps yielding the same edit; `melt` serves only to
  check a project the agent wrote.

## Consequences

- Shotcut documents its additions to MLT XML as subject to change. The agent
  writes a minimal project, reads only the clips' track and the audio tracks,
  and each Shotcut upgrade is tested before it is relied on; the project was checked with
  Shotcut 26.11.15.
- Sounds on the audio tracks and muted pieces reach the edit, because covering
  a word is part of cutting an outing. What else the user does in Shotcut that
  the edit cannot render (other video tracks, other filters, text, gaps,
  transitions) is reported when the project is read, not rendered.
- The working copies take about 3 GB per hour of footage, in the video's
  folder; they are made again when needed.
- The user needs Shotcut installed (`winget install Meltytech.Shotcut`).
