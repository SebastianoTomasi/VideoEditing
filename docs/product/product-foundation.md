# Product foundation

**Status:** accepted

## Scope

The project-wide Product decisions for VideoEditing: what the system is for,
who uses it, which recordings it handles, what it delivers, how the user keeps
control of the cuts, how the data is protected, and what is never broken. How
one video is edited step by step belongs to the feature artifacts under
`docs/features/`; how the system is built, including how it uses the
transcriber, belongs to Architecture and Implementation.

## Purpose

VideoEditing turns the user's raw OBS recordings, or the footage of an outing,
into a video ready to publish. A coding agent reads the transcript, proposes
what to cut (retakes, misspoken sentences, digressions) and which waits to
speed up, and joins the recordings in order; scripts render the edit and check
it. The user decides; the agent does the work. A screencast is edited without
opening a video editor; the footage of an outing the user may also cut by hand
in Shotcut, on a project the agent prepares
([ADR 0004](../adr/0004-footage-is-cut-in-shotcut.md)).

Without it, every video costs the user hours of manual editing, or never comes
out.

## Capabilities

- **Edit a video:** the cut list is proposed and approved, the edit is rendered
  and checked, and corrections follow on request
  ([edit-video](../features/edit-video/product/edit-a-video.md)); for the
  footage of an outing, the same with a segment list
  ([Footage of an outing](../features/edit-video/product/edit-a-video.md#footage-of-an-outing)).
- **Feedback on the spoken text:** with each cut proposal, or alone on
  request, the agent judges what the user says against the playbook
  ([edit-video](../features/edit-video/product/edit-a-video.md)).
- **Thumbnail:** when the edit is final, the agent proposes a thumbnail for the
  video ([thumbnail](../features/thumbnail/product/propose-a-thumbnail.md)).
- **Video script:** on request, before recording, the agent writes the video
  script (copione) following the playbook
  ([video-script](../features/video-script/product/write-a-video-script.md)).

## Playbook

The playbook is the written guidance on making a decent YouTube video, spoken
text included. The agent applies it to its feedback on the text, to its cut
proposals, to its thumbnails, and to the video scripts it writes. It starts
from research in `docs/sources/`, and the user can change it at any time.

## Primary user

The user records Italian screencasts with OBS and asks a coding agent (Claude
Code or Codex) opened in this repository to edit them, on their own Windows PC.
The project's author is the first user; anyone with the same setup may use the
repository as it is, without support
([ADR 0002](../adr/0002-other-people-may-use-the-repository.md)). The system
may assume that ffmpeg, Docker with GPU access, the local transcriber, Edge,
and Codex are installed, Shotcut too for the footage of an outing, and that
the user can read a table of timestamps. It
has no graphical interface and no installer. Throughout the documentation,
"this PC" is the PC of the user running the system.

## Recordings handled

Two kinds:

- **OBS screencasts:** the screen with the webcam in a corner, one speaker
  (the user), in Italian. A video can be made of several recordings, typically
  one per scene, joined in order.
- **Footage of an outing:** clips from a GoPro and a phone, such as a caving
  trip, with several people speaking Italian, in a folder the user prepared
  with each clip's number at the start of its name. The edit tells the outing
  in the order of the clips, with its original audio, and may speed up or slow
  down stretches.

## Destination

The user publishes the edits on YouTube as landscape (16:9) long-form videos of
about 5–15 minutes; the same file may also go to LinkedIn.

## What the user gets

For each video, a finished MP4, the edit, with its cut list kept beside it, so
the user can ask for changes and have it rendered again.

## The user decides the cuts

The agent never cuts on its own. Before rendering, it proposes the cut list:
what each stretch contains and whether to keep it, cut it, or speed it up,
with the estimated length of the edit. It renders only after the user
approves. Afterwards the user can ask for corrections by quoting timestamps of
the edit ("put back the sentence at 3:20"), and the agent renders again. For
the footage of an outing the proposal also opens in Shotcut, where the user can
change it by hand; the edit then follows the project the user saved.

## Data and privacy

The system handles the recordings, which show the user's face, voice, and
screen, and the screen can show other people's data, secrets, and unrelated
projects. It also handles the transcripts, the cut lists and notes, the edits
and their subtitles, frames sampled from the recordings, thumbnails, video
scripts, and a reference photo of the user. The footage of an outing also
shows the faces and voices of the people who were there, and of strangers met
along the way.

- Everything about a video (recordings, transcripts, cut lists, notes, edits,
  subtitles, thumbnails, video scripts) and the reference photo stay on this
  PC, and none of it goes into git or to GitHub. The agent reads transcripts
  and sampled frames, so those pass through its model provider (Anthropic or
  OpenAI) like any file it opens. The user publishes by hand.
- The only other external service is OpenAI's image generation, used for
  thumbnails alone. It may receive a text description of the image, the
  reference photo, the user's face taken from the recordings, and frames that
  passed the frame check; nothing else is sent to an external service.
- Before proposing the cut list, the agent samples frames and flags what should
  not be visible, such as the sidebar with other sessions, email addresses,
  keys, or client data. The check is a sample, not a guarantee. The system does
  not blur: a flagged stretch is cut or recorded again.
- The user is the only actor, and the agent acts only on the user's requests.
  People whose data may appear on screen are subjects: their data is what the
  user is not free to publish, and the flags exist for it.
- People filmed in the footage of an outing are subjects too. Before the
  proposal the agent asks where the video will be published; when it is
  public, the user confirms having the consent of the people recognizable in
  it, and the agent flags strangers, number plates, and private conversations
  so they can be cut.

## Compatibility baseline

The system promises the user that:

- an original recording or clip is never modified. A clip of an outing never
  moves either: it stays in the folder where the user put it
  ([ADR 0003](../adr/0003-footage-stays-where-the-user-put-it.md)). A recording
  moves only into its video's folder, once the user confirms which recordings make up the video, and it is
  deleted only when the user asks to delete the originals of videos whose edit
  is final, into the Recycle Bin
  ([ADR 0001](../adr/0001-recordings-move-into-the-video-folder.md));
- while its recordings exist, the same cut list, or the same segment list for
  footage, always yields the same edit: the same stretches, in the same order,
  at the same speeds.

## Non-goals

These are outside the product for now; each would need a new decision:

- a graphical interface, an installer, support for other users, or setups
  other than the one in [Primary user](#primary-user);
- recordings with several voices (meetings, interviews) other than the
  footage of an outing, and languages other than Italian;
- music, voice-over, and color grading beyond lifting dark clips;
- vertical videos and shorts, kept for later in
  [SebastianoTomasi/VideoEditing#1](https://github.com/SebastianoTomasi/VideoEditing/issues/1);
- exporting a timeline to a video editor such as DaVinci Resolve or Premiere,
  apart from the Shotcut project of the footage of an outing;
- blurring parts of the screen.

## Success criteria

The product works when, checked from outside:

1. no word cut in half and no repeated sentence reaches an edit without having
   been reported;
2. waits and pauses in the edit follow the pace rule of the
   [edit-video feature](../features/edit-video/product/edit-a-video.md#cuts-and-pace);
3. from asking for an edit to having it, the user's own work (reading the
   proposal, listening to the reported points, approving) stays under 10
   minutes;
4. rendering and checking an 18-minute recording take under 3 minutes on the
   author's PC;
5. nothing about the videos, and not the reference photo, is in git.
